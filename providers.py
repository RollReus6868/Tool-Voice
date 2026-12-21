from __future__ import annotations

import base64
import os
import shutil
import tempfile
import time
import wave
from pathlib import Path
from typing import Callable

import requests

import omni
import speech
import timings
from media import change_tempo, merge_audio_files, probe_duration, to_wav, wav_to_mp3
from omni import CancelledError, ProviderError   # defined in omni.py; re-exported for the rest of the app
from quality import quiet_edges
from utils import split_text

LogFn = Callable[[str], None] | None
CancelFn = Callable[[], bool] | None

# ---------------------------------------------------------------- catalogues
PROVIDERS = ["Inworld", "OmniVoice", "VoxCPM2"]
FREE_PROVIDERS = {"OmniVoice", "VoxCPM2"}   # run on this computer: no API key, no per-character fee
LICENSE_NOTE = {
    "OmniVoice": "Trọng số model OmniVoice theo giấy phép CC-BY-NC: chỉ dùng phi thương mại.",
    "VoxCPM2": "VoxCPM2 theo giấy phép Apache-2.0: được dùng cho mục đích thương mại.",
}

MODELS = {
    # first entry = default (fast and cheapest per character)
    "Inworld": ["inworld-tts-2-flash", "inworld-tts-2", "inworld-tts-1.5-max", "inworld-tts-1.5-mini"],
    # a HuggingFace repo id, or the folder of a checkpoint on this computer (the box is editable)
    "OmniVoice": [omni.DEFAULT_MODEL],
    "VoxCPM2": [omni.VOX_MODEL],
}

SPEED_RANGE = {"Inworld": (0.5, 1.5), "OmniVoice": (0.5, 1.5), "VoxCPM2": (0.5, 1.5)}

# Inworld "Delivery" (the Playground slider). inworld-tts-2 reads deliveryMode;
# older/flash models read temperature instead (each model ignores the other field).
DELIVERY = [("STABLE", "🧊 Ổn định", 0.7), ("BALANCED", "⚖ Cân bằng", 1.0), ("CREATIVE", "🎨 Sáng tạo", 1.3)]
DELIVERY_TEMPERATURE = {code: temp for code, _label, temp in DELIVERY}
INSTRUCTION_MODELS = {"inworld-tts-2"}   # models that accept a speaking-style instruction

LANGUAGES = {
    # label, API value (Inworld = BCP-47 / empty = auto; OmniVoice = its language id / empty = auto)
    "Inworld": [
        ("Tự động nhận diện", ""), ("Tiếng Việt", "vi-VN"), ("English (US)", "en-US"),
        ("English (UK)", "en-GB"), ("中文 (Chinese)", "zh-CN"), ("日本語 (Japanese)", "ja-JP"),
        ("한국어 (Korean)", "ko-KR"), ("Español", "es-ES"), ("Français", "fr-FR"),
        ("Deutsch", "de-DE"), ("Português", "pt-BR"), ("Русский", "ru-RU"),
    ],
    "OmniVoice": omni.languages(),
    "VoxCPM2": omni.VOX_LANGS,
}

_LEGACY_INWORLD = {"AUTO": "", "EN_US": "en-US", "VI_VN": "vi-VN", "ES_ES": "es-ES",
                   "ZH_CN": "zh-CN", "JA_JP": "ja-JP", "KO_KR": "ko-KR"}


def normalize_language(provider: str, value: str | None) -> str:
    value = (value or "").strip()
    if provider == "Inworld":
        return _LEGACY_INWORLD.get(value.upper(), value) if value else ""
    return value


def language_label(provider: str, value: str | None) -> str:
    value = normalize_language(provider, value)
    for label, code in LANGUAGES.get(provider, []):
        if code == value:
            return label
    return value or "Tự động"


# ---------------------------------------------------------------- errors
class _Retryable(Exception):
    pass


def _friendly_http(status: int, body: str) -> str:
    body = (body or "").strip().replace("\n", " ")[:400]
    if status in (401, 403):
        return f"API key sai, hết hạn hoặc không có quyền (HTTP {status}). {body}"
    if status == 404:
        return f"Không tìm thấy tài nguyên (HTTP 404) — kiểm tra Base URL / Voice ID. {body}"
    if status == 402:
        return f"Tài khoản hết số dư/quota (HTTP 402). {body}"
    if status == 413:
        return "Dữ liệu gửi lên quá lớn (HTTP 413) — dùng file mẫu nhỏ hơn."
    if status == 429:
        return f"Gửi quá nhiều yêu cầu (HTTP 429) — giảm số luồng hoặc thử lại sau. {body}"
    return f"HTTP {status}: {body}"


class BaseProvider:
    name = "Base"
    max_chars = 1500

    def __init__(self, api_key: str, base_url: str, log: LogFn = None, cancel: CancelFn = None) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").rstrip("/")
        self.log = log or (lambda _msg: None)
        self.cancel = cancel or (lambda: False)
        self.session = requests.Session()
        self.chars_used = 0          # characters billed by the provider (reported or counted)
        # 3.3: word timings for CapCut Draft Studio (see timings.py)
        self.want_timings = False    # ask for / compute them
        self.word_timings: list | None = None   # [[word, start, end]] of the last synthesize()
        self.timings_engine = ""
        self.lexicon_entries: list = []         # 3.4: pronunciation dictionary (speech.py)
        self.prepared = speech.Prepared("", "")
        self._chunk_words: list | None = None   # set by synth_chunk when the API returned timings

    def _check_cancel(self):
        if self.cancel():
            raise CancelledError("Đã dừng theo yêu cầu.")

    def _check_payload(self, data: dict) -> None:
        """Provider specific in-body error check. Raise _Retryable or ProviderError."""

    def _request(self, method: str, url: str, *, retries: int = 4, json_body: bool = True, **kwargs):
        last = ""
        for attempt in range(1, retries + 1):
            self._check_cancel()
            try:
                resp = self.session.request(method, url, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last = f"Lỗi mạng: {exc.__class__.__name__}"
                if attempt >= retries:
                    raise ProviderError(last + " — kiểm tra kết nối Internet.") from exc
                self._sleep(attempt, last)
                continue

            if resp.status_code in (408, 429, 500, 502, 503, 504):
                last = _friendly_http(resp.status_code, resp.text)
                if attempt >= retries:
                    raise ProviderError(last)
                self._sleep(attempt, f"Máy chủ bận (HTTP {resp.status_code})")
                continue
            if resp.status_code >= 400:
                raise ProviderError(_friendly_http(resp.status_code, resp.text))
            if not json_body:
                return resp
            try:
                data = resp.json()
            except ValueError as exc:
                raise ProviderError(f"Phản hồi không phải JSON: {resp.text[:200]}") from exc
            try:
                self._check_payload(data)
            except _Retryable as exc:
                last = str(exc)
                if attempt >= retries:
                    raise ProviderError(last)
                self._sleep(attempt, last)
                continue
            return data
        raise ProviderError(last or "Yêu cầu thất bại.")

    def _sleep(self, attempt: int, reason: str):
        wait = min(2 ** attempt, 20)
        self.log(f"⏳ {reason}. Thử lại sau {wait}s (lần {attempt + 1})…")
        for _ in range(wait * 10):
            self._check_cancel()
            time.sleep(0.1)

    # --- API surface -----------------------------------------------------
    def clone_voice(self, sample_path: str, display_name: str, language: str = "",
                    denoise: bool = False) -> str:
        raise NotImplementedError

    def synth_chunk(self, text: str, voice_id: str, *, model: str, speed: float, language: str,
                    options: dict | None = None) -> bytes:
        raise NotImplementedError

    def list_voices(self) -> list[dict]:
        raise NotImplementedError

    def synthesize(self, text: str, voice_id: str, output_path: str, *, model: str = "", speed: float = 1.0,
                   language: str = "", options: dict | None = None) -> str:
        """Read `text` into the MP3 `output_path`: dictionary -> [pause]/speed tags -> requests -> one file."""
        lexicon = speech.lexicon_for(self.lexicon_entries, language, voice_id)
        self.prepared = prepared = speech.prepare(text, lexicon)
        if prepared.changes:
            self.log(f"   📖 Từ điển phát âm: đổi cách đọc {len(prepared.changes)} chỗ")
        if lexicon.skipped_in(text):
            self.log("⚠ Từ điển có mục dành riêng cho một ngôn ngữ, nhưng giọng này để “Tự động nhận diện” nên mục đó "
                     "không được dùng. Đặt mục đó là “Mọi ngôn ngữ”, hoặc chọn ngôn ngữ khi tạo giọng.")
        self.word_timings = None
        words = self._read(prepared.spoken, voice_id, output_path, model=model, speed=speed, language=language,
                           options=options or {})
        if words:
            self.word_timings = speech.restore_words(words, prepared)
        return output_path

    def _pieces(self, text: str, options: dict) -> list[speech.Piece]:
        return speech.plan(text)

    def _read(self, text, voice_id, output_path, *, model, speed, language, options) -> list | None:
        """Returns the word timings when the provider gives them."""
        pieces = self._pieces(text, options)
        if not any(p.text for p in pieces):
            raise ProviderError("Nội dung văn bản trống.")
        if len(pieces) > 1 or pieces[0].pause or pieces[0].speed != 1.0:
            return self._read_pieces(pieces, voice_id, output_path, model=model, speed=speed, language=language,
                                     options=options)
        chunks = split_text(pieces[0].text, self.max_chars)
        words: list | None = [] if self.want_timings else None
        offset = 0.0
        with tempfile.TemporaryDirectory(prefix="tts_parts_") as td:
            parts: list[str] = []
            for index, chunk in enumerate(chunks, 1):
                self._check_cancel()
                if len(chunks) > 1:
                    self.log(f"   ↳ {self.name}: đoạn {index}/{len(chunks)} ({len(chunk)} ký tự)")
                part = str(Path(td) / f"part_{index:04d}.mp3")
                self._chunk_mp3(chunk, voice_id, part, model=model, speed=speed, language=language, options=options)
                parts.append(part)
                if words is not None:
                    if not self._chunk_words:
                        words = None             # one chunk without timings: none for the file
                    else:
                        words += timings.shift(self._chunk_words, offset)
                        if len(chunks) > 1:
                            offset += probe_duration(part) or 0.0
            tmp_out = f"{output_path}.part.mp3"      # keeps an .mp3 name: ffmpeg picks the format by it
            try:
                merge_audio_files(parts, tmp_out)
                os.replace(tmp_out, output_path)
            finally:
                Path(tmp_out).unlink(missing_ok=True)
        return words

    def _chunk_mp3(self, chunk: str, voice_id: str, path: str, **kw) -> None:
        self._chunk_words = None
        audio = self.synth_chunk(chunk, voice_id, **kw)
        if not audio:
            raise ProviderError("API trả về audio rỗng.")
        Path(path).write_bytes(audio)

    # -- several pieces with silence between them: joined as WAV, encoded once
    piece_pad = 0.0                 # silence at both ends of the file

    def _piece_wav(self, chunk: str, voice_id: str, wav: str, **kw) -> None:
        """One request -> WAV (and self._chunk_words when the provider gives timings)."""
        mp3 = wav[:-4] + ".mp3"
        self._chunk_mp3(chunk, voice_id, mp3, **kw)
        to_wav(mp3, wav, rate=44100)

    def _read_pieces(self, pieces, voice_id, output_path, *, model, speed, language, options) -> list | None:
        """The silence heard between two pieces is the chosen one: what the voice already leaves at the
        edges is counted in, and cut when it is longer than wanted."""
        segs = []
        for p in pieces:
            chunks = split_text(p.text, self.max_chars) or [""]
            # pause None = the same passage goes on in the next request
            segs += [(c, p.pause if i == len(chunks) - 1 else None, p.speed) for i, c in enumerate(chunks)]
        paused = any(p for _c, p, _s in segs)
        if paused and len(segs) > 1:
            self.log(f"   ⏸ {self.name}: {len(segs)} cụm, có khoảng nghỉ")
        words: list | None = [] if self.want_timings else None
        with tempfile.TemporaryDirectory(prefix="tts_pause_") as td:
            joined, out, first = str(Path(td) / "all.wav"), None, None
            owed = self.piece_pad                    # silence still to write before the next piece
            exact = False                            # True: `owed` is a chosen pause, count natural silence in
            written = 0                              # frames in the file so far
            try:
                for index, (chunk, pause, mult) in enumerate(segs, 1):
                    if not chunk:                    # a [pause] at the very start
                        owed += pause or 0.0
                        continue
                    self._check_cancel()
                    if len(segs) > 1:
                        self.log(f"   ↳ {self.name}: {'cụm' if paused else 'đoạn'} {index}/{len(segs)} — {chunk[:40]}"
                                 + (f" ⏸ {pause:g}s" if pause else ""))
                    wav = str(Path(td) / f"p{index:04d}.wav")
                    self._chunk_words = None
                    self._piece_wav(chunk, voice_id, wav, model=model, speed=float(speed or 1.0) * mult,
                                    language=language, options=options)
                    with wave.open(wav, "rb") as src:
                        params, frames = src.getparams(), src.readframes(src.getnframes())
                    Path(wav).unlink(missing_ok=True)
                    if out is None:
                        first = params
                        out = wave.open(joined, "wb")
                        out.setparams(params)
                    elif params[:3] != first[:3]:
                        raise ProviderError("Các đoạn audio khác định dạng — không ghép được.")
                    size = first.nchannels * first.sampwidth
                    lead, tail = quiet_edges(frames, params) if exact or pause else (0.0, 0.0)
                    skip = 0.0
                    if exact and lead > max(owed, 0.03):         # more natural silence than wanted
                        skip = lead - max(owed, 0.03)
                        frames = frames[int(skip * first.framerate) * size:]
                    gap = _silence(first, owed - (lead - skip) if exact else owed)
                    written += len(gap) // size
                    out.writeframes(gap)
                    if words is not None:
                        words = words + [[w, max(0.0, s), max(0.0, e)] for w, s, e in
                                         timings.shift(self._chunk_words, written / first.framerate - skip)] \
                            if self._chunk_words else None
                    owed, exact = 0.0, False
                    if pause:
                        cut = max(0.0, tail - max(pause - 0.03, 0.03))
                        if cut:
                            frames = frames[:len(frames) - int(cut * first.framerate) * size]
                        owed, exact = max(0.0, pause - (tail - cut)), True
                    written += len(frames) // size
                    out.writeframes(frames)
                out.writeframes(_silence(first, owed + self.piece_pad))
            finally:
                if out is not None:
                    out.close()
            mp3 = str(Path(td) / "all.mp3")
            wav_to_mp3(joined, mp3)
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(mp3, output_path)
        return words or None


# ---------------------------------------------------------------- Inworld
class InworldProvider(BaseProvider):
    name = "Inworld"
    max_chars = 1800  # API limit: 2,000 UTF-16 code units per request

    def __init__(self, api_key: str, base_url: str = "https://api.inworld.ai", log: LogFn = None,
                 cancel: CancelFn = None) -> None:
        super().__init__(api_key, base_url or "https://api.inworld.ai", log, cancel)
        key = self.api_key
        if key.lower().startswith("basic "):
            key = key[6:].strip()
        self.api_key = key

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Basic {self.api_key}", "Content-Type": "application/json"}

    def clone_voice(self, sample_path, display_name, language="", denoise=False) -> str:
        self.log("📤 Đang mã hóa và gửi mẫu giọng lên Inworld…")
        audio_b64 = base64.b64encode(Path(sample_path).read_bytes()).decode("ascii")
        payload: dict = {
            "displayName": display_name.strip(),
            "voiceSamples": [{"audioData": audio_b64}],
        }
        lang = normalize_language("Inworld", language)
        if lang:
            payload["languageCode"] = lang
        if denoise:
            payload["audioProcessingConfig"] = {"removeBackgroundNoise": True}
        data = self._request("POST", f"{self.base_url}/voices/v1/voices:clone",
                             headers=self.headers, json=payload, timeout=300, retries=3)
        voice_id = (data.get("voice") or {}).get("voiceId")
        if not voice_id:
            raise ProviderError(f"Inworld không trả voiceId: {str(data)[:300]}")
        return voice_id

    # models that answered 400 to timestampType (shared: a batch builds one provider per row)
    _ts_refused: set[str] = set()

    OPTION_FIELDS = ("deliveryMode", "temperature", "enhanceGeneration", "instruction")

    @staticmethod
    def apply_options(payload: dict, model: str, options: dict | None) -> dict:
        """Delivery / quality / instruction, sent only when they differ from the API defaults."""
        o = options or {}
        delivery = (o.get("delivery") or "BALANCED").upper()
        if delivery in DELIVERY_TEMPERATURE and delivery != "BALANCED":
            if model == "inworld-tts-2":
                payload["deliveryMode"] = delivery
            else:
                payload["temperature"] = DELIVERY_TEMPERATURE[delivery]
        if o.get("enhance"):
            payload["enhanceGeneration"] = True
        instruction = (o.get("instruction") or "").strip()
        if instruction and model in INSTRUCTION_MODELS:
            payload["instruction"] = instruction[:500]
        return payload

    def synth_chunk(self, text, voice_id, *, model, speed, language, options=None) -> bytes:
        model = model or MODELS["Inworld"][0]
        payload: dict = {
            "text": text,
            "voiceId": voice_id,
            "modelId": model,
            "audioConfig": {"audioEncoding": "MP3", "sampleRateHertz": 44100},
        }
        self.apply_options(payload, model, options)
        lo, hi = SPEED_RANGE["Inworld"]
        speed = max(lo, min(hi, float(speed or 1.0)))
        if abs(speed - 1.0) > 1e-3:
            payload["audioConfig"]["speakingRate"] = round(speed, 2)
        lang = normalize_language("Inworld", language)
        if lang:
            payload["language"] = lang
        if self.want_timings and model not in self._ts_refused:
            payload["timestampType"] = "WORD"     # exact word timings for CapCut Draft Studio
        extras = [k for k in self.OPTION_FIELDS if k in payload]
        url = f"{self.base_url}/tts/v1/voice"
        try:
            data = self._request("POST", url, headers=self.headers, json=payload, timeout=180)
        except ProviderError as exc:
            # A model that does not accept one of the style options (or word timings) answers 400:
            # read the text plainly instead of failing the whole job.
            if not str(exc).startswith("HTTP 400") or not (extras or "timestampType" in payload):
                raise
            data = None
            if extras:
                for k in extras:
                    payload.pop(k, None)
                self.log(f"⚠ {model} không nhận tùy chọn {', '.join(extras)} — đọc lại với thiết lập mặc định.")
                try:
                    data = self._request("POST", url, headers=self.headers, json=payload, timeout=180)
                except ProviderError as exc2:
                    if not str(exc2).startswith("HTTP 400") or "timestampType" not in payload:
                        raise
            if data is None:
                payload.pop("timestampType", None)
                self._ts_refused.add(model)
                self.log(f"⚠ {model} không trả mốc thời gian từng từ — đọc bình thường "
                         "(CapCut Draft Studio sẽ tự ước lượng).")
                data = self._request("POST", url, headers=self.headers, json=payload, timeout=180)
        audio = data.get("audioContent") or (data.get("result") or {}).get("audioContent")
        if not audio:
            raise ProviderError(f"Inworld không trả audioContent: {str(data)[:300]}")
        if self.want_timings:
            self._chunk_words = timings.inworld_words(data) or None
            if self._chunk_words:
                self.timings_engine = "inworld"
        used = (data.get("usage") or {}).get("processedCharactersCount")
        self.chars_used += int(used) if isinstance(used, (int, float)) and used > 0 else len(text)
        return base64.b64decode(audio)

    def list_voices(self) -> list[dict]:
        out: list[dict] = []
        token = ""
        for _page in range(20):  # safety bound: 20 pages x 2000 voices
            params = {"pageSize": 2000}
            if token:
                params["pageToken"] = token
            data = self._request("GET", f"{self.base_url}/voices/v1/voices",
                                 headers=self.headers, params=params, timeout=60, retries=2)
            for v in data.get("voices") or []:
                src = (v.get("source") or "").upper()
                mine = bool(v.get("owned")) or src in ("IVC", "PVC", "TVD")
                tags = [str(t) for t in (v.get("tags") or []) if t]
                out.append({
                    "voice_id": v.get("voiceId", ""),
                    "name": v.get("displayName") or v.get("voiceId", ""),
                    "kind": "Của tôi" if mine or (src and src != "SYSTEM") else "Hệ thống",
                    "language": v.get("languageCode")
                    or _LEGACY_INWORLD.get(v.get("langCode", ""), v.get("langCode", "")),
                    "gender": {"male": "Nam", "female": "Nữ", "neutral": "Trung tính"}.get(
                        (v.get("gender") or "").lower(), ""),
                    "description": (v.get("description") or "").strip(),
                    "tags": tags,
                    "source": src,
                })
            token = data.get("nextPageToken") or ""
            if not token:
                break
        return out


# ---------------------------------------------------------------- the two models on this computer
class LocalProvider(BaseProvider):
    """What OmniVoice and VoxCPM2 share: the engine process (omni.py), pauses at punctuation, samples,
    word timings by Whisper."""

    default_model = ""

    def __init__(self, config: dict | None = None, log: LogFn = None, cancel: CancelFn = None) -> None:
        super().__init__("", "", log, cancel)
        self.config = config or {}
        self.session.close()             # no HTTP here
        self.last_ref_text = ""
        self._checked_samples: set[str] = set()

    def _ask(self, req: dict, model: str = "") -> dict:
        req["model"] = (model or "").strip() or self.default_model
        return omni.ENGINE.request(req, log=self.log, cancel=self.cancel)

    def _pieces(self, text, options):
        if float(options.get("duration") or 0) > 0:      # one request of a fixed length: nothing may be cut
            if speech.has_marks(text):
                self.log("⚠ Đang ép Thời lượng nên các thẻ [pause] / [slow] / [fast] không được áp dụng.")
                text = speech.drop_marks(text)
            return [speech.Piece(text.strip())]
        if options.get("pause_enabled"):
            return speech.plan(text, lambda run, last: omni.split_pauses(run, options, last))
        return speech.plan(text)

    def _read(self, text, voice_id, output_path, *, model, speed, language, options) -> list | None:
        self._warn_cut_sample(voice_id)
        pieces = self._pieces(text, options)
        if not any(p.text for p in pieces):
            raise ProviderError("Nội dung văn bản trống.")
        want, self.want_timings = self.want_timings, False    # Whisper listens to the finished file instead
        try:
            self._read_pieces(pieces, voice_id, output_path, model=model, speed=speed, language=language,
                              options=options)
        finally:
            self.want_timings = want
        return self._align(output_path, text, model) if want else None

    def _prepare_sample(self, sample_path, voice_id: str, ref_text: str) -> str:
        """Sample -> voices/<id>.wav, ending in a pause. Returns the transcript that still fits ('' = unknown)."""
        wav = omni.voice_wav(voice_id)
        self.log("🎚 Đang chuẩn bị file mẫu (WAV 24 kHz)…")
        to_wav(sample_path, str(wav))
        if omni.speech_at_end(wav):
            cut = omni.trim_to_last_pause(wav)
            if cut:
                self.log(f"✂ File mẫu dừng giữa lúc đang nói → app cắt về chỗ nghỉ ở giây {cut:g} "
                         "(nếu không, giọng sẽ đọc thêm tiếng cuối mẫu ở đầu mỗi câu)."
                         + (" Lời thoại mẫu bạn nhập không còn khớp nên app chép lại." if ref_text.strip() else ""))
                ref_text = ""
            else:
                self.log("⚠ File mẫu dừng giữa lúc đang nói và không có chỗ nghỉ để cắt — giọng có thể đọc thêm "
                         "tiếng cuối mẫu ở đầu mỗi câu. Nên chọn mẫu kết thúc bằng một khoảng lặng.")
        return ref_text.strip()

    def transcribe(self, sample_path: str, model: str = "") -> str:
        with tempfile.TemporaryDirectory(prefix="tts_omni_") as td:
            wav = str(Path(td) / "ref.wav")
            to_wav(sample_path, wav)
            return self._ask({"cmd": "transcribe", "audio": wav, **self._asr}, model).get("text", "")

    _asr: dict = {}                  # extra fields of a Whisper request

    def _align(self, audio_path: str, text: str, model: str) -> list | None:
        """Word timings by Whisper. Never fails the row: without them CapCut Draft Studio estimates."""
        try:
            self._check_cancel()
            self.log(f"   ⏱ {self.name}: Whisper dò mốc thời gian từng từ (cho CapCut Draft Studio)…")
            with tempfile.TemporaryDirectory(prefix="tts_align_") as td:
                wav = str(Path(td) / "a.wav")
                to_wav(audio_path, wav, rate=16000)
                res = self._ask({"cmd": "align", "audio": wav, "text": text, **self._asr}, model)
            words = []
            for item in res.get("words") or []:
                try:
                    w, s, e = item[0], float(item[1]), float(item[2])
                except (IndexError, TypeError, ValueError):
                    continue
                if str(w).strip():
                    words.append([str(w).strip(), round(s, 3), round(max(s, e), 3)])
            if words:
                self.timings_engine = "whisper"
                return words
        except CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.log(f"⚠ Không dò được mốc thời gian từng từ ({exc}) — CapCut Draft Studio sẽ tự ước lượng.")
        return None

    def _warn_cut_sample(self, voice_id: str) -> None:
        """Voices cloned before 3.2 may come from a sample cut mid-speech: say so once per run."""
        if voice_id in self._checked_samples:
            return
        self._checked_samples.add(voice_id)
        wav = omni.voice_wav(voice_id)
        try:
            cut = wav.is_file() and omni.speech_at_end(wav)
        except (OSError, ValueError, EOFError):
            return
        if cut:
            self.log("⚠ File mẫu của giọng này dừng giữa lúc đang nói, nên model có thể đọc thêm tiếng cuối mẫu ở đầu "
                     f"mỗi câu/cụm. Cách sửa: trang Clone › {self.name} › chọn lại file mẫu (có thể dùng chính "
                     f"{wav}), để trống lời thoại mẫu rồi tạo giọng mới — app sẽ tự cắt về chỗ nghỉ.")


class OmniVoiceProvider(LocalProvider):
    """A library voice is a saved voice-clone prompt, so the same voice comes back for every row of a batch."""

    name = "OmniVoice"
    default_model = omni.DEFAULT_MODEL
    max_chars = 500   # short requests = steady progress and a quick stop

    def clone_voice(self, sample_path, display_name, language="", denoise=False, ref_text: str = "",
                    model: str = "") -> str:
        """Encode the sample once into a reusable prompt. Empty ref_text = Whisper writes it."""
        voice_id = omni.new_voice_id()
        try:
            ref_text = self._prepare_sample(sample_path, voice_id, ref_text)
            if not ref_text:
                self.log("📝 Chưa có lời thoại của mẫu — OmniVoice tự chép lại bằng Whisper "
                         "(lần đầu phải tải model Whisper ~1,6 GB)…")
            res = self._ask({"cmd": "prompt", "audio": str(omni.voice_wav(voice_id)), "ref_text": ref_text or None,
                             "preprocess": bool(self.config.get("ov_preprocess_prompt", True)),
                             "out": str(omni.voice_prompt(voice_id))}, model)
        except BaseException:
            omni.delete_voice(voice_id)
            raise
        self.last_ref_text = res.get("ref_text") or ref_text
        return voice_id

    def design(self, text: str, instruct: str, output_wav: str, *, language: str = "", model: str = "",
               options: dict | None = None) -> str:
        """Voice Design / Auto Voice: no reference, the engine invents a voice matching `instruct`."""
        self._ask(omni.tts_request(text, output_wav, language=language, instruct=instruct, options=options), model)
        return output_wav

    def _read_pieces(self, pieces, voice_id, output_path, *, model, speed, language, options):
        """Between chosen pauses the engine pads nothing; the user's "Đệm lặng" goes once at each end."""
        self.max_chars = 10 ** 9 if float(options.get("duration") or 0) > 0 else type(self).max_chars
        self.piece_pad = 0.0
        if len(pieces) > 1:
            self.piece_pad = max(0.0, float(options.get("pad_duration", omni.GEN_DEFAULTS["pad_duration"]) or 0))
            options = {**options, "pad_duration": 0.0}
        return super()._read_pieces(pieces, voice_id, output_path, model=model, speed=speed, language=language,
                                    options=options)

    def _piece_wav(self, text, voice_id, wav, *, model, speed, language, options=None) -> None:
        prompt = omni.voice_prompt(voice_id)
        if not prompt.is_file():
            raise ProviderError("Không tìm thấy dữ liệu của giọng OmniVoice này trên máy (đã bị xoá hoặc được tạo ở "
                                "máy khác) — hãy clone/thiết kế lại giọng.")
        lo, hi = SPEED_RANGE["OmniVoice"]
        self._ask(omni.tts_request(text, wav, language=language, prompt=str(prompt),
                                   speed=max(lo, min(hi, float(speed or 1.0))), options=options), model)
        self.chars_used += len(text)


class VoxCPMProvider(LocalProvider):
    """A library voice = its sample (voices/<id>.wav) + transcript (optional) + style instruction (optional);
    the last two travel in `options`, like OmniVoice's instruct."""

    name = "VoxCPM2"
    default_model = omni.VOX_MODEL
    max_chars = 400
    _asr = {"asr_only": True}        # never load OmniVoice just to hear a sample

    def clone_voice(self, sample_path, display_name, language="", denoise=False, ref_text: str = "",
                    model: str = "") -> str:
        voice_id = omni.new_voice_id("vx_")
        try:
            self.last_ref_text = self._prepare_sample(sample_path, voice_id, ref_text)
        except BaseException:
            omni.delete_voice(voice_id)
            raise
        return voice_id

    def design(self, text: str, instruct: str, output_wav: str, *, language: str = "", model: str = "",
               options: dict | None = None) -> str:
        """A new voice from a description in words ("young woman, warm and slow")."""
        self._ask(omni.vox_request(text, output_wav, instruct=instruct, options=options), model)
        return output_wav

    def _piece_wav(self, text, voice_id, wav, *, model, speed, language, options=None) -> None:
        sample = omni.voice_wav(voice_id)
        if not sample.is_file():
            raise ProviderError("Không tìm thấy file mẫu của giọng VoxCPM2 này trên máy (đã bị xoá hoặc được tạo ở "
                                "máy khác) — hãy clone/thiết kế lại giọng.")
        o = options or {}
        req = omni.vox_request(text, wav, audio=str(sample), ref_text=o.get("ref_text", ""),
                               instruct=o.get("instruct", ""), options=o)
        req["language"] = language or None               # only used to write numbers out
        self._ask(req, model)
        self.chars_used += len(text)
        lo, hi = SPEED_RANGE["VoxCPM2"]
        speed = max(lo, min(hi, float(speed or 1.0)))
        if abs(speed - 1.0) > 1e-3:                      # the model has no speed control
            change_tempo(wav, speed)


def _silence(params, seconds: float) -> bytes:
    """`seconds` of digital silence in the WAV format `params` (signed PCM; 8-bit WAV is unsigned)."""
    n = int(round(params.framerate * max(0.0, seconds))) * params.nchannels
    return (b"\x80" if params.sampwidth == 1 else b"\0" * params.sampwidth) * n


# ---------------------------------------------------------------- factory
def build_provider(provider_name: str, secrets: dict, config: dict, log: LogFn = None,
                   cancel: CancelFn = None) -> BaseProvider:
    if provider_name == "OmniVoice":
        p: BaseProvider = OmniVoiceProvider(config, log=log, cancel=cancel)
    elif provider_name == "VoxCPM2":
        p = VoxCPMProvider(config, log=log, cancel=cancel)
    elif provider_name != "Inworld":
        raise ProviderError(f"Nhà cung cấp “{provider_name}” không còn được hỗ trợ.")
    else:
        key = (secrets.get("inworld_api_key") or "").strip()
        if not key:
            raise ProviderError("Chưa nhập Inworld API key (mục ⚙ Cài đặt).")
        p = InworldProvider(key, config.get("inworld_base_url", ""), log=log, cancel=cancel)
    p.want_timings = bool(config.get("word_timings", True))
    p.lexicon_entries = config.get("_lexicon") or []       # a snapshot the caller puts in (storage.load_pronunciation)
    return p
