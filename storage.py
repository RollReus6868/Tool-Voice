from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from app_info import APP_NAME, APP_VERSION

__all__ = ["APP_NAME", "APP_VERSION", "APP_DIR", "CONFIG_PATH", "VOICES_PATH", "LOG_PATH",
           "ConfigStore", "VoiceStore", "SecretStore", "PRONUNCIATION_PATH",
           "load_pronunciation", "save_pronunciation"]

def _data_root() -> Path:
    if os.getenv("APPDATA"):
        return Path(os.environ["APPDATA"])          # Windows (and test override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")


APP_DIR = _data_root() / "TTSCloneStudio"
CONFIG_PATH = APP_DIR / "config.json"
VOICES_PATH = APP_DIR / "voices.json"
LOG_PATH = APP_DIR / "app.log"
PRONUNCIATION_PATH = APP_DIR / "pronunciation.json"

_LOCK = threading.RLock()


def _ensure_dir() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)


def _load_json(path: Path, default: Any) -> Any:
    _ensure_dir()
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        # Keep a copy of a corrupt file instead of silently losing it.
        try:
            path.replace(path.with_suffix(path.suffix + ".broken"))
        except Exception:
            pass
        return default


def _save_json(path: Path, data: Any) -> None:
    _ensure_dir()
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    temp.replace(path)


DEFAULT_OUTPUT = str(Path.home() / "Documents" / "TTS_Output")

DEFAULT_CONFIG = {
    "inworld_base_url": "https://api.inworld.ai",
    "last_output_dir": DEFAULT_OUTPUT,
    "theme": "dark",
    "output_format": "mp3",          # mp3 | mp4 | both
    "video_size": "1920×1080 (Full HD ngang)",
    "video_image": "",
    "video_color": "#101828",
    "batch_threads": 2,
    "batch_skip_existing": True,
    "batch_merge_all": False,
    "window_geometry": "",
    "auto_update": True,
    "skip_version": "",
    "last_update_check": "",
    # 2.2
    "iw_delivery": "BALANCED",       # STABLE | BALANCED | CREATIVE
    "iw_enhance": False,             # enhanceGeneration (denoise)
    "iw_instruction": "",            # speaking-style instruction (inworld-tts-2)
    "inworld_auto_sync": True,       # add the user's own Inworld voices at start-up
    "batch_rows": "",                # row selection, e.g. "1-10, 15"
    "inworld_usage": None,           # see usage.py
    "defaults_rev": 0,
    # 3.0
    "ui_style": "classic",           # classic | youwee
    "ui_theme": "ocean",             # Youwee colour theme, see theme.YOUWEE_THEMES
    "ov_hardware": "auto",           # OmniVoice install: auto | cuda | cpu   (generation settings: ov_*, see omni.py)
    # 3.4
    "loudness": "off",               # off | -14 | -16 | -19  (LUFS, see quality.py)
    "check_audio": True,             # look for silence / clipping / wrong length after each file
    "check_words": False,            # Whisper listens again and compares with the text
    "redo_changed": True,            # "skip existing" still re-reads rows whose text or voice changed
    # 3.3
    "word_timings": True,            # write word timings into the MP3 for CapCut Draft Studio (timings.py)
}

DEFAULTS_REV = 3
REMOVED_PROVIDERS = ("MiniMax",)     # dropped in 3.0


def migrate(data: dict) -> dict:
    """One-time changes to saved settings when the app's defaults change."""
    rev = int(data.get("defaults_rev") or 0)
    changes: dict = {}
    if rev < 2:
        # 2.2: the default Inworld model became inworld-tts-2-flash
        changes["model_Inworld"] = "inworld-tts-2-flash"
    if rev < 3:
        # 3.0: MiniMax was removed
        if data.get("last_provider") in REMOVED_PROVIDERS:
            changes["last_provider"] = "Inworld"
    if rev < DEFAULTS_REV:
        changes["defaults_rev"] = DEFAULTS_REV
    return changes


class ConfigStore:
    def load(self) -> dict:
        with _LOCK:
            data = DEFAULT_CONFIG.copy()
            loaded = _load_json(CONFIG_PATH, {})
            if isinstance(loaded, dict):
                data.update(loaded)
            return data

    def save(self, updates: dict) -> dict:
        with _LOCK:
            data = self.load()
            data.update(updates)
            _save_json(CONFIG_PATH, data)
            return data


_VOICES_CACHE: dict = {"key": None, "voices": []}


class VoiceStore:
    def list(self) -> list[dict]:
        """The library. The file is read again only when it changed (this is called on every key press)."""
        with _LOCK:
            try:
                st = VOICES_PATH.stat()
                key = (str(VOICES_PATH), st.st_mtime_ns, st.st_size, st.st_ino)
            except OSError:
                key = None
            if key is None or key != _VOICES_CACHE["key"]:
                voices = _load_json(VOICES_PATH, [])
                _VOICES_CACHE["voices"] = ([v for v in voices if isinstance(v, dict)]
                                           if isinstance(voices, list) else [])
                _VOICES_CACHE["key"] = key
            return [dict(v) for v in _VOICES_CACHE["voices"]]

    def add(self, voice: dict) -> None:
        with _LOCK:
            voices = self.list()
            voices.append(voice)
            _save_json(VOICES_PATH, voices)

    def update(self, uid: str, changes: dict) -> None:
        with _LOCK:
            voices = self.list()
            for v in voices:
                if v.get("uid") == uid:
                    v.update(changes)
            _save_json(VOICES_PATH, voices)

    def remove(self, uid: str) -> None:
        with _LOCK:
            voices = [v for v in self.list() if v.get("uid") != uid]
            _save_json(VOICES_PATH, voices)

    def get(self, uid: str) -> dict | None:
        for voice in self.list():
            if voice.get("uid") == uid:
                return voice
        return None

    def drop_providers(self, providers) -> int:
        """Remove every voice of providers the app no longer supports; the removed
        entries are kept in voices_removed.json. Returns how many were removed."""
        with _LOCK:
            voices = self.list()
            gone = [v for v in voices if v.get("provider") in providers]
            if gone:
                backup = VOICES_PATH.with_name("voices_removed.json")
                old = _load_json(backup, [])
                _save_json(backup, (old if isinstance(old, list) else []) + gone)
                _save_json(VOICES_PATH, [v for v in voices if v.get("provider") not in providers])
            return len(gone)

    def exists(self, provider: str, voice_id: str) -> bool:
        return any(v.get("provider") == provider and v.get("provider_voice_id") == voice_id
                   for v in self.list())


def load_pronunciation() -> list[dict]:
    import speech

    with _LOCK:
        return speech.clean_entries(_load_json(PRONUNCIATION_PATH, []))


def save_pronunciation(entries: list[dict]) -> None:
    import speech

    with _LOCK:
        _save_json(PRONUNCIATION_PATH, speech.clean_entries(entries))


class SecretStore:
    """API keys go to the OS credential store (Windows Credential Manager)
    via keyring. They are never written to config.json."""

    SERVICE = "TTSCloneStudio"
    ENV = {"inworld_api_key": "INWORLD_API_KEY"}

    def __init__(self) -> None:
        self._memory: dict[str, str] = {}

    def get(self, name: str) -> str:
        if name in self._memory:
            return self._memory[name]
        env_value = os.getenv(self.ENV.get(name, name.upper()), "").strip()
        if env_value:
            return env_value
        try:
            import keyring
            return (keyring.get_password(self.SERVICE, name) or "").strip()
        except Exception:
            return ""

    def set(self, name: str, value: str) -> bool:
        value = (value or "").strip()
        self._memory[name] = value
        try:
            import keyring
            if value:
                keyring.set_password(self.SERVICE, name, value)
            else:
                try:
                    keyring.delete_password(self.SERVICE, name)
                except Exception:
                    pass
            return True
        except Exception:
            return False
