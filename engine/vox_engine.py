"""VoxCPM2 (OpenBMB, Apache-2.0 code and weights) inside the engine process; see omni_server.py for the protocol.

    {"cmd": "vox_load", "model": m}
    {"cmd": "vox_tts", "model": m, "text": str, "out": wav, "audio": sample wav|null, "ref_text": str|null,
     "instruct": str|null, "num_step": int, "guidance_scale": float, "normalize_text": bool, "seed": int?}

sample + transcript = the model continues the sample (closest copy); sample alone, or with a style instruction,
= it only borrows the voice; no sample = a new voice made from the description in `instruct`.
"""
from __future__ import annotations

import contextlib
import json
import os

from omni_server import STATE, device_label, free_gpu, pick_device, say

DEFAULT_MODEL = "openbmb/VoxCPM2"


@contextlib.contextmanager
def _half_size_weights(torch, dtype):
    """The package builds the network in 32-bit before casting it to 16-bit, which needs twice the RAM for a
    moment. Store the big matrices in 16-bit from the start; buffers (rotary tables) keep full precision."""
    if dtype is None:
        yield
        return

    def shrink(module, name, param):
        if (param is not None and isinstance(module, (torch.nn.Linear, torch.nn.Embedding))
                and param.dtype == torch.float32 and param.numel() > 100_000):
            return torch.nn.Parameter(param.detach().to(dtype), requires_grad=False)
        return None

    handle = torch.nn.modules.module.register_module_parameter_registration_hook(shrink)
    try:
        yield
    finally:
        handle.remove()


def _dtype_for(torch, folder: str, device: str):
    try:
        with open(os.path.join(folder, "config.json"), encoding="utf-8") as f:
            wanted = str(json.load(f).get("dtype", "bfloat16"))
    except (OSError, ValueError):
        return None
    if device != "cuda":
        return None
    return {"bfloat16": torch.bfloat16, "bf16": torch.bfloat16, "float16": torch.float16,
            "fp16": torch.float16}.get(wanted)


def ensure(name: str | None):
    name = name or DEFAULT_MODEL
    vox = STATE.get("vox")
    if vox is not None and STATE.get("vox_name") == name:
        return vox
    import torch
    from huggingface_hub import snapshot_download
    from voxcpm import VoxCPM
    import voxcpm.model.voxcpm2 as vox2

    vox2.tqdm = lambda it, *a, **k: it               # one bar per sentence would flood the app's log
    STATE["vox"] = vox = None
    if STATE.get("model") is not None:
        say("♻ Tạm nhả model OmniVoice khỏi bộ nhớ để nhường chỗ cho VoxCPM2…")
        STATE["model"] = None
        STATE["prompts"].clear()
    free_gpu()
    device = pick_device(torch)
    if device not in ("cuda", "mps"):
        device = "cpu"
    say(f"🧠 Đang nạp model {name} lên {device_label(torch, device)} — lần đầu phải tải model về máy (khoảng 5 GB), "
        "các lần sau chỉ mất ít giây…")
    folder = name if os.path.isdir(name) else snapshot_download(repo_id=name)
    with _half_size_weights(torch, _dtype_for(torch, folder, device)):
        vox = VoxCPM.from_pretrained(folder, load_denoiser=False, optimize=False, device=device)
    STATE.update(vox=vox, vox_name=name, device=device_label(torch, device))
    say(f"✅ Model VoxCPM2 đã sẵn sàng trên {STATE['device']}.")
    return vox


def _spoken(text: str, instruct: str | None) -> str:
    text = " ".join(text.split())
    if text.startswith("("):                         # "(…)" at the start is an instruction for the model, not text
        text = "… " + text if instruct is None else text
    if instruct:
        style = " ".join(instruct.replace("(", " ").replace(")", " ").split())
        return f"({style}){text}"
    return text


def tts(req: dict) -> dict:
    import numpy as np
    import soundfile as sf

    vox = ensure(req.get("model"))
    text = req["text"]
    if req.get("normalize_text"):
        from omnivoice.utils.text import normalize_text

        try:
            text = normalize_text(text, req.get("language") or None)
        except ImportError:
            say("⚠ Chuẩn hoá số cho tiếng Anh/Trung cần gói WeTextProcessing (chưa cài) — đọc nguyên văn.")
    if req.get("seed"):
        import torch

        torch.manual_seed(int(req["seed"]))
    instruct = (req.get("instruct") or "").strip() or None
    audio, ref_text = req.get("audio") or None, (req.get("ref_text") or "").strip() or None
    follow = bool(audio and ref_text and not instruct)
    wav = vox.generate(text=_spoken(text, instruct), reference_wav_path=audio,
                       prompt_wav_path=audio if follow else None, prompt_text=ref_text if follow else None,
                       cfg_value=float(req.get("guidance_scale") or 2.0),
                       inference_timesteps=int(req.get("num_step") or 10))
    wav = np.nan_to_num(np.asarray(wav, dtype=np.float32).reshape(-1))
    if not wav.size:
        raise RuntimeError("VoxCPM2 không tạo ra âm thanh cho đoạn này — thử lại hoặc đổi câu chữ.")
    rate = int(vox.tts_model.sample_rate)
    loud = np.flatnonzero(np.abs(wav) > max(1e-4, float(np.abs(wav).max()) * 0.005))
    if loud.size:                                    # the model may leave a long silent tail
        wav = wav[:min(wav.size, int(loud[-1]) + int(rate * 0.25))]
    sf.write(req["out"], np.clip(wav, -1.0, 1.0), rate, subtype="PCM_16")
    return {"seconds": round(wav.size / float(rate), 3)}
