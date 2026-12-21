"""After a voice file is made (3.4): even loudness, and a check that says which files are worth listening to again.
The checks only read the file; they are hints, never an error. No Qt, no numpy (ffmpeg does the heavy work)."""
from __future__ import annotations

import math
import os
import re
import tempfile
import wave
from array import array
from operator import mul
from pathlib import Path

import speech
from media import _run, find_ffmpeg

# target loudness: value saved in config -> (LUFS, text)
LOUDNESS = [("off", None, "Giữ nguyên"), ("-14", -14.0, "−14 LUFS (YouTube)"), ("-16", -16.0, "−16 LUFS (podcast)"),
            ("-19", -19.0, "−19 LUFS (sách nói)")]
PEAK_CEILING = -1.5         # dBFS after the gain
MAX_GAIN = 20.0             # a nearly silent file stays quiet instead of becoming loud noise
MAX_LIMIT = 9.0             # never push peaks more than this far into the limiter


def loudness_target(value) -> float | None:
    return next((lufs for key, lufs, _t in LOUDNESS if key == str(value)), None)


# ---------------------------------------------------------------- loudness
def measure(path: str) -> tuple[float, float] | None:
    """(integrated LUFS, peak dBFS), or None for silence / unreadable audio."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    proc = _run([ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                 "ebur128=peak=sample:framelog=quiet", "-f", "null", "-"], timeout=900)
    tail = proc.stderr[proc.stderr.rfind("Summary:"):]
    i = re.search(r"I:\s*(-?\d+(?:\.\d+)?) LUFS", tail)
    p = re.search(r"Peak:\s*(-?\d+(?:\.\d+)?) dBFS", tail)
    if proc.returncode != 0 or not i or not p or float(i.group(1)) <= -69:      # -70 = nothing above the gate
        return None
    return float(i.group(1)), float(p.group(1))


def level(path: str, target: float) -> float | None:
    """Bring an MP3 to `target` LUFS in place: ONE gain for the whole file (the voice keeps its dynamics, the
    length does not change) plus a limiter for the few peaks above the ceiling. Two passes: measure, apply.
    Returns the gain in dB, 0.0 when it was already right, None when it could not be measured/written."""
    src = Path(path)
    found = measure(path)
    if not found:
        return None
    lufs, peak = found
    gain = min(target - lufs, PEAK_CEILING + MAX_LIMIT - peak, MAX_GAIN)
    if abs(gain) < 0.3:
        return 0.0
    params = mp3_params(path) or (44100, 1)
    chain = f"volume={gain:.2f}dB"
    if peak + gain > PEAK_CEILING:
        chain += f",alimiter=limit={10 ** (PEAK_CEILING / 20):.4f}:attack=5:release=60:level=false"
    tmp = src.with_name(f".{src.stem}.level-tmp{src.suffix}")
    try:
        proc = _run([find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn", "-af", chain,
                     "-ar", str(params[0]), "-c:a", "libmp3lame", "-b:a", "160k" if params[0] < 32000 else "192k",
                     str(tmp)])
        if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            return None
        os.replace(tmp, src)
        return round(gain, 1)
    except OSError:
        return None
    finally:
        tmp.unlink(missing_ok=True)


_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def mp3_params(path: str) -> tuple[int, int] | None:
    """(sample rate, channels) from the first MP3 frame header; None when it is not an MP3."""
    try:
        with open(path, "rb") as f:
            head = f.read(10)
            skip = 0
            if head[:3] == b"ID3" and len(head) == 10:
                skip = 10 + ((head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9])
            f.seek(skip)
            buf = f.read(8192)
    except OSError:
        return None
    for i in range(len(buf) - 3):
        if buf[i] == 0xFF and buf[i + 1] & 0xE0 == 0xE0:
            ver, layer = (buf[i + 1] >> 3) & 3, (buf[i + 1] >> 1) & 3
            rate, bitrate = (buf[i + 2] >> 2) & 3, buf[i + 2] >> 4
            if ver != 1 and layer == 1 and rate != 3 and bitrate not in (0, 15):
                return _RATES[ver][rate], (1 if buf[i + 3] >> 6 == 3 else 2)
    return None


# ---------------------------------------------------------------- silence at the edges of a WAV piece
def quiet_edges(frames: bytes, params) -> tuple[float, float]:
    """Seconds of (near) silence at the start and the end of 16-bit PCM: more than 45 dB below its peak."""
    if params.sampwidth != 2 or not frames:
        return 0.0, 0.0
    a = array("h", frames)
    limit = max(max(a), -min(a), 1) * 0.0056
    hop = max(1, params.framerate // 100) * params.nchannels
    n = len(a)

    def loud(i: int) -> bool:
        part = a[i:i + hop]
        return max(part) > limit or min(part) < -limit

    lead = 0
    while lead < n and not loud(lead):
        lead += hop
    if lead >= n:
        return n / params.nchannels / params.framerate, 0.0
    tail = n
    while tail - hop >= 0 and not loud(tail - hop):
        tail -= hop
    per_sec = params.framerate * params.nchannels
    return lead / per_sec, (n - tail) / per_sec


# ---------------------------------------------------------------- checks
def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{seconds % 60:04.1f}"


def analyze(path: str, *, text: str = "", longest_pause: float = 0.0, speed: float = 1.0) -> dict:
    """{"warnings": [...], "level": median dBFS of the speech or None, "seconds": length}. Never raises."""
    try:
        return _analyze(path, text, longest_pause, speed)
    except Exception as exc:  # noqa: BLE001 - a check must never fail a finished file
        return {"warnings": [f"không kiểm tra được ({type(exc).__name__})"], "level": None, "seconds": None}


def _analyze(path: str, text: str, longest_pause: float, speed: float) -> dict:
    with tempfile.TemporaryDirectory(prefix="tts_check_") as td:
        wav = str(Path(td) / "a.wav")
        proc = _run([find_ffmpeg() or "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vn",
                     "-ac", "1", "-t", "7200", "-c:a", "pcm_s16le", wav], timeout=900)
        if proc.returncode != 0:
            return {"warnings": ["file âm thanh không đọc được"], "level": None, "seconds": None}
        with wave.open(wav, "rb") as w:
            rate, total = w.getframerate(), w.getnframes()
            hop = max(1, rate // 10)
            power, clipped = [], []
            while True:
                part = array("h", w.readframes(hop))
                if not part:
                    break
                thin = part[::4]                          # loudness needs a quarter of the samples only
                power.append(sum(map(mul, thin, thin)) / len(thin) / 32768 ** 2)
                clipped.append(max(part) >= 32760 and part.count(max(part)) >= 4
                               or min(part) <= -32760 and part.count(min(part)) >= 4)
    seconds = total / rate if rate else 0.0
    if not power:
        return {"warnings": ["file âm thanh rỗng"], "level": None, "seconds": seconds}
    floor = max(1e-5, max(power) * 1e-4)                  # -50 dBFS, or 40 dB below the loudest tenth of a second
    active = [i for i, v in enumerate(power) if v > floor]
    out: list[str] = []
    if max(power) <= 1e-5:
        return {"warnings": ["gần như không có tiếng"], "level": None, "seconds": seconds}
    first, last = active[0], active[-1]
    limit = max(1.5, longest_pause + 0.8)
    gap = 0
    for i in range(first, last + 1):
        gap = 0 if power[i] > floor else gap + 1
        if gap and (i == last or power[i + 1] > floor) and gap / 10 >= limit:
            out.append(f"im lặng {gap / 10:.1f}s ở {_clock((i + 1 - gap) / 10)}")
    for name, quiet in (("đầu", first / 10), ("cuối", (len(power) - 1 - last) / 10)):
        if quiet >= max(2.0, limit):
            out.append(f"im lặng {quiet:.1f}s ở {name} file")
    bad = [i for i, c in enumerate(clipped) if c]
    if len(bad) >= 2:
        out.append(f"vỡ tiếng ở {_clock(bad[0] / 10)}" + (f" (+{len(bad) - 1} chỗ)" if len(bad) > 2 else ""))
    # far too short / long for its text: words were skipped or invented
    letters = sum(ch.isalnum() for ch in speech.strip_tags(text))
    if letters >= 25 and not speech.NO_SPACE.search(text):
        per_sec = letters / max(0.1, len(active) / 10) / max(0.3, speed)
        if per_sec > 32:
            out.append("quá ngắn so với văn bản — có thể thiếu chữ")
        elif per_sec < 4.5:
            out.append("quá dài so với văn bản — có thể đọc thừa")
    mid = sorted(power[i] for i in active)[len(active) // 2]
    return {"warnings": out[:4], "level": round(10 * math.log10(mid), 1), "seconds": round(seconds, 2)}


def outliers(levels: dict, limit: float = 6.0) -> dict:
    """{key: warning} for files clearly louder / quieter than the others of the same run (needs 4+ files)."""
    known = {k: v for k, v in levels.items() if v is not None}
    if len(known) < 4:
        return {}
    mid = sorted(known.values())[len(known) // 2]
    return {k: f"{'to' if v > mid else 'nhỏ'} hơn các file khác ~{abs(v - mid):.0f} dB"
            for k, v in known.items() if abs(v - mid) >= limit}
