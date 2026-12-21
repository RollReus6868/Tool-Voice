from __future__ import annotations

import os
import random
import shutil
import tempfile
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QThread, pyqtSignal

import omni
import quality
import speech
import timings
from media import make_video, merge_audio_files, probe_duration, to_wav
from providers import FREE_PROVIDERS, CancelledError, build_provider


class FuncWorker(QThread):
    """Runs fn(log, cancelled, progress) in a background thread."""

    log = pyqtSignal(str)
    progress = pyqtSignal(int)          # 0..100
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self):
        try:
            result = self._fn(self.log.emit, self.is_cancelled, lambda v: self.progress.emit(int(v)))
            self.done.emit(result)
        except CancelledError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.log.emit("   " + traceback.format_exc(limit=2).strip().splitlines()[-1])
            self.failed.emit(str(exc))


def hear(audio: str, log, cancelled) -> list[str]:
    """What Whisper hears in a finished file (needs the engine of OmniVoice / VoxCPM2)."""
    with tempfile.TemporaryDirectory(prefix="tts_hear_") as td:
        wav = str(Path(td) / "a.wav")
        to_wav(audio, wav, rate=16000)
        res = omni.ENGINE.request({"cmd": "transcribe", "audio": wav, "asr_only": True}, log=log, cancel=cancelled)
    return str(res.get("text") or "").split()


def longest_pause(text: str, options: dict | None) -> float:
    o = options or {}
    marks = [float(v or 0) for k, v in o.items() if k.startswith("pause_") and k != "pause_enabled"] \
        if o.get("pause_enabled") else []
    return max([p.pause for p in speech.plan(text)] + marks + [0.0])


def check_file(audio: str, *, provider, text: str, speed: float, options: dict | None, config: dict, words, log,
               cancelled) -> dict:
    """Signal checks, plus "did it say the text" when Whisper has heard (or may hear) the file. Never raises
    except for Dừng."""
    rep = quality.analyze(audio, text=text, longest_pause=longest_pause(text, options), speed=float(speed or 1.0))
    try:
        heard = [w[0] for w in words] if words and getattr(provider, "timings_engine", "") == "whisper" else None
        if heard is None and config.get("check_words") and omni.is_installed():
            log("   🔎 Whisper nghe lại để so với văn bản…")
            heard = hear(audio, log, cancelled)
        if heard is not None:
            prepared = getattr(provider, "prepared", None)
            rep["warnings"] = (speech.compare([text, prepared.spoken if prepared else text], heard)
                               + rep["warnings"])[:5]
    except CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - the voice file is fine, only the check failed
        log(f"⚠ Không nghe lại được để so với văn bản: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}")
    return rep


def produce_outputs(
    *, provider, text: str, voice: dict, model: str, speed: float, out_dir: str, name: str,
    fmt: str, video: dict, log, cancelled, progress=None, keep_mp3_dir: str | None = None,
    options: dict | None = None, config: dict | None = None, source: str = "",
) -> dict:
    """Synthesize one text and write MP3 / MP4 according to fmt (mp3|mp4|both).
    Returns {"mp3": path|None, "mp4": path|None, "audio": path_of_mp3_used, "chars": billed_chars,
    "timings": words with timings, "seconds": length, "warnings": [...], "level": dBFS|None}.
    `config` turns on even loudness and the checks; `source` = fingerprint kept inside the files."""
    config = config or {}
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    want_mp3 = fmt in ("mp3", "both")
    want_mp4 = fmt in ("mp4", "both")
    final_mp3 = str(Path(out_dir) / f"{name}.mp3")
    final_mp4 = str(Path(out_dir) / f"{name}.mp4")

    tmp_dir = None
    if want_mp3:
        audio_path = final_mp3
    else:
        base = keep_mp3_dir or tempfile.mkdtemp(prefix="tts_audio_")
        tmp_dir = None if keep_mp3_dir else base
        audio_path = str(Path(base) / f"{name}.mp3")
    try:
        if progress:
            progress(5)
        try:
            provider.synthesize(text, voice["provider_voice_id"], audio_path, model=model, speed=speed,
                                language=voice.get("language", ""), options=options)
        except BaseException as exc:
            # chunks already synthesized were billed even if a later one failed
            exc.chars_billed = getattr(provider, "chars_used", 0)
            raise
        n_timed = 0
        words = getattr(provider, "word_timings", None)
        if progress:
            progress(50 if want_mp4 else 85)
        target = quality.loudness_target(config.get("loudness"))
        if target is not None and quality.level(audio_path, target) is None:
            log("⚠ Không cân được âm lượng cho file này — giữ âm lượng gốc.")
        tags = {timings.SOURCE_TAG: source}
        if words:
            tags[timings.TAG] = timings.payload(words, getattr(provider, "timings_engine", "") or "tts")
        if any(tags.values()) and timings.tag(audio_path, tags):
            n_timed = len(words or [])
        elif words:
            log("⚠ Không ghi được mốc thời gian từng từ vào MP3 — CapCut Draft Studio sẽ tự ước lượng.")
        report = {"warnings": [], "level": None}
        if config.get("check_audio"):
            report = check_file(audio_path, provider=provider, text=text, speed=speed, options=options,
                                config=config, words=words, log=log, cancelled=cancelled)
        seconds = report.get("seconds") or probe_duration(audio_path)
        if progress:
            progress(60 if want_mp4 else 100)
        result = {"mp3": final_mp3 if want_mp3 else None, "mp4": None, "audio": audio_path,
                  "chars": int(getattr(provider, "chars_used", 0) or 0), "timings": n_timed,
                  "seconds": seconds, "warnings": report["warnings"], "level": report["level"]}
        if want_mp4:
            if cancelled():
                raise CancelledError("Đã dừng theo yêu cầu.")
            make_video(
                audio_path, final_mp4, image_path=video.get("image", ""), size=video.get("size", (1280, 720)),
                bg_color=video.get("color", "#000000"),
                progress=(lambda f: progress(60 + int(f * 40))) if progress else None,
                should_cancel=cancelled, comment=f"{timings.SOURCE_TAG}={source}" if source else "",
            )
            result["mp4"] = final_mp4
        return result
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)


class BatchWorker(QThread):
    log = pyqtSignal(str)
    row_status = pyqtSignal(int, str, str)   # task index, state, detail
    progress = pyqtSignal(int, int)          # done, total
    usage = pyqtSignal(str, str, int)        # provider, model, billed characters
    row_note = pyqtSignal(int, list)         # task index, what to listen for
    finished_summary = pyqtSignal(dict)

    def __init__(self, *, tasks, voice, model, speed, out_dir, fmt, video, threads, skip_existing,
                 merge_all, merge_name, secrets, config, options=None, force=False, parent=None):
        """A task may carry its own "voice", "model", "speed" and "options" (columns of the Excel file);
        the arguments are the defaults. force = read again even when nothing changed."""
        super().__init__(parent)
        self.tasks = tasks
        self.voice = voice
        self.model = model
        self.speed = speed
        self.out_dir = out_dir
        self.fmt = fmt
        self.video = video
        self.threads = max(1, int(threads))
        self.skip_existing = skip_existing
        self.merge_all = merge_all
        self.merge_name = merge_name
        self.secrets = secrets
        self.config = config
        self.options = options or {}
        self.force = force
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def _targets(self, name: str) -> list[Path]:
        return [Path(self.out_dir) / f"{name}{ext}" for ext in
                {"mp3": (".mp3",), "mp4": (".mp4",), "both": (".mp3", ".mp4")}[self.fmt]]

    def _target_exists(self, name: str) -> bool:
        return all(p.exists() and p.stat().st_size > 0 for p in self._targets(name))

    def _source(self, task: dict, voice: dict, model: str, speed: float, options: dict) -> str:
        lexicon = speech.lexicon_for(self.config.get("_lexicon"), voice.get("language", ""), voice["provider_voice_id"])
        extra = str(options.get("instruct") or options.get("instruction") or "")
        return timings.fingerprint(speech.prepare(task["text"], lexicon).spoken, provider=voice["provider"],
                                   voice_id=voice["provider_voice_id"], model=model, speed=speed, extra=extra)

    def _changed(self, name: str, source: str) -> bool:
        """The files were made by this app from another text / voice. Files of older versions carry no
        fingerprint: they count as unchanged, like before."""
        return any(old not in (None, "", source) for old in
                   (timings.read_source(str(p)) for p in self._targets(name)))

    def _one(self, idx: int, task: dict, keep_dir: str | None) -> tuple[str, str | None]:
        if self._cancel.is_set():
            self.row_status.emit(idx, "stopped", "Đã dừng")
            return "stopped", None
        name = task["filename"]
        voice, model = task.get("voice") or self.voice, task.get("model") or self.model
        speed = float(task.get("speed") or self.speed)
        options = task["options"] if task.get("options") is not None else self.options
        source = self._source(task, voice, model, speed, options)
        redo = False
        if self.skip_existing and not self.force and self._target_exists(name):
            redo = bool(self.config.get("redo_changed", True)) and self._changed(name, source)
        if self.skip_existing and not self.force and not redo and self._target_exists(name):
            self.row_status.emit(idx, "skipped", "(đã có file)")
            mp3 = Path(self.out_dir) / f"{name}.mp3"
            if not mp3.exists() and keep_dir:
                mp3 = Path(keep_dir) / f"{name}.mp3"
            return "skipped", (str(mp3) if mp3.exists() else None)
        self.row_status.emit(idx, "running", "Nội dung đã đổi → đọc lại…" if redo else "Đang tạo giọng…")
        try:
            seed = int(options.get("seed") or 0)
            if voice["provider"] in FREE_PROVIDERS and (seed <= 0 or self.force):
                # a known seed even for "random": the log says how to get this very reading again
                seed = random.randrange(1, 2 ** 31)
                options = {**options, "seed": seed}
            provider = build_provider(voice["provider"], self.secrets, self.config,
                                      log=self.log.emit, cancel=self._cancel.is_set)
            res = produce_outputs(
                provider=provider, text=task["text"], voice=voice, model=model, speed=speed,
                out_dir=self.out_dir, name=name, fmt=self.fmt, video=self.video, log=self.log.emit,
                cancelled=self._cancel.is_set, keep_mp3_dir=keep_dir, options=options, config=self.config,
                source=source,
            )
            if res.get("chars"):
                self.usage.emit(voice["provider"], model, int(res["chars"]))
            dur = res["seconds"]
            with self._lock:
                self.levels[idx] = res["level"]
                self.notes[idx] = list(res["warnings"])
            detail = " + ".join(Path(p).name for p in (res["mp3"], res["mp4"]) if p)
            if dur:
                detail += f"  ({dur:.1f}s)"
            if res.get("timings"):
                detail += "  ⏱"
            self.row_status.emit(idx, "ok", detail)
            self.log.emit(f"✅ Dòng {task['row_no']} → {detail}" + (f"  🎲 {seed}" if seed > 0 else ""))
            if res["warnings"]:
                self.row_note.emit(idx, list(res["warnings"]))
                self.log.emit(f"⚠ Dòng {task['row_no']} nên nghe lại: " + "; ".join(res["warnings"]))
            return "ok", res["audio"]
        except CancelledError as exc:
            self._emit_partial(exc, voice, model)
            self.row_status.emit(idx, "stopped", "Đã dừng")
            return "stopped", None
        except Exception as exc:  # noqa: BLE001
            self._emit_partial(exc, voice, model)
            if self._cancel.is_set():
                self.row_status.emit(idx, "stopped", "Đã dừng")
                return "stopped", None
            self.row_status.emit(idx, "error", str(exc))
            self.log.emit(f"❌ Dòng {task['row_no']} lỗi: {exc}")
            return "error", None

    def _emit_partial(self, exc, voice, model):
        n = int(getattr(exc, "chars_billed", 0) or 0)
        if n:
            self.usage.emit(voice["provider"], model, n)

    def run(self):
        total = len(self.tasks)
        counts = {"ok": 0, "error": 0, "skipped": 0, "stopped": 0}
        audio_by_idx: dict[int, str] = {}
        keep_dir = tempfile.mkdtemp(prefix="tts_batch_") if (self.merge_all and self.fmt == "mp4") else None
        merged: list[str] = []
        self._lock = threading.Lock()
        self.levels: dict[int, float | None] = {}
        self.notes: dict[int, list] = {}
        # rows of one provider together: two local models would otherwise push each other out of memory every row
        provider_of = lambda i: (self.tasks[i].get("voice") or self.voice)["provider"]  # noqa: E731
        rank = {p: k for k, p in enumerate(dict.fromkeys(provider_of(i) for i in range(total)))}
        order = sorted(range(total), key=lambda i: rank[provider_of(i)])
        try:
            done = 0
            self.progress.emit(0, total)
            with ThreadPoolExecutor(max_workers=self.threads) as pool:
                futures = {pool.submit(self._one, i, self.tasks[i], keep_dir): i for i in order}
                for fut in as_completed(futures):
                    i = futures[fut]
                    state, audio = fut.result()
                    counts[state] = counts.get(state, 0) + 1
                    if audio:
                        audio_by_idx[i] = audio
                    done += 1
                    self.progress.emit(done, total)

            if quality.loudness_target(self.config.get("loudness")) is None:
                for i, text in quality.outliers(self.levels).items():
                    self.notes[i] = self.notes.get(i, []) + [text]
                    self.row_note.emit(i, self.notes[i])
                    self.log.emit(f"⚠ Dòng {self.tasks[i]['row_no']}: {text}")
            if self.merge_all and not self._cancel.is_set():
                ordered = [audio_by_idx[i] for i in sorted(audio_by_idx) if os.path.exists(audio_by_idx[i])]
                if len(ordered) < total:
                    self.log.emit(f"⚠ Gộp file: chỉ có {len(ordered)}/{total} đoạn audio sẵn sàng.")
                if ordered:
                    self.log.emit(f"🔗 Đang gộp {len(ordered)} đoạn thành 1 file…")
                    merged_mp3 = str(Path(self.out_dir) / f"{self.merge_name}.mp3")
                    tmp_merge = None
                    if self.fmt == "mp4":
                        tmp_merge = str(Path(keep_dir) / "__merged.mp3")
                        merge_audio_files(ordered, tmp_merge)
                    else:
                        merge_audio_files(ordered, merged_mp3)
                        merged.append(merged_mp3)
                    if self.fmt in ("mp4", "both"):
                        self.log.emit("🎬 Đang dựng video gộp…")
                        merged_mp4 = str(Path(self.out_dir) / f"{self.merge_name}.mp4")
                        make_video(tmp_merge or merged_mp3, merged_mp4, image_path=self.video.get("image", ""),
                                   size=self.video.get("size", (1280, 720)),
                                   bg_color=self.video.get("color", "#000000"), should_cancel=self._cancel.is_set)
                        merged.append(merged_mp4)
                    self.log.emit("✅ Đã gộp: " + ", ".join(Path(m).name for m in merged))
        except Exception as exc:  # noqa: BLE001
            self.log.emit(f"❌ Lỗi batch: {exc}")
            counts["fatal"] = str(exc)
        finally:
            if keep_dir:
                shutil.rmtree(keep_dir, ignore_errors=True)
        counts["merged"] = merged
        counts["notes"] = sum(1 for v in self.notes.values() if v)
        counts["cancelled"] = self._cancel.is_set()
        self.finished_summary.emit(counts)
