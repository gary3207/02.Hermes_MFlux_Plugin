"""mflux: local image generation and editing backend for Hermes' image_generate tool (Apple silicon)."""
from __future__ import annotations

import os
import random
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from agent.image_gen_provider import (
    DEFAULT_ASPECT_RATIO, ImageGenProvider, error_response, normalize_reference_images,
    resolve_aspect_ratio, success_response)

NAME = "mflux"
# aspect -> (width, height) for text-to-image; Ming is square only
SIZES = {"landscape": (1344, 768), "square": (1024, 1024), "portrait": (768, 1344)}
# model id -> how to run it. kind: text | edit. cmd=None means the Ming runner.
# mflux-generate-qwen-edit defaults to the older 2509 weights, so --model is always passed.
MODELS = {
    "z-image-turbo": dict(kind="text", cmd="mflux-generate-z-image", model="z-image-turbo", steps=9,
                          display="Z-Image Turbo", speed="~15s", strengths="Fast, any aspect ratio"),
    "qwen-image-2512": dict(kind="text", cmd="mflux-generate-qwen", model="qwen-image", steps=20,
                            display="Qwen-Image 2512", speed="~65s", strengths="Most detail, long English/Chinese text"),
    "ming-0.2": dict(kind="text", cmd=None, steps=12, display="Ming 0.2 Design", speed="~15s",
                     strengths="Posters and in-image text, square only (needs ming_dir/ming_python)"),
    "qwen-image-edit-2511": dict(kind="edit", cmd="mflux-generate-qwen-edit", model="qwen-image-edit-2511", steps=20,
                                 display="Qwen-Image-Edit 2511", speed="~2.5min", strengths="Best edit quality, Apache-2.0"),
    "fibo2-edit-turbo": dict(kind="edit", cmd="mflux-generate-fibo2-edit", model="fibo2-edit-turbo", steps=8,
                             display="Fibo 2.0 Edit Turbo", speed="~20s", strengths="Fast edit, NON-COMMERCIAL licence"),
}
DEFAULTS = {"model": "z-image-turbo", "edit_model": "qwen-image-edit-2511", "bin_dir": "~/.local/bin",
            "ming_dir": "", "ming_python": "", "timeout_s": 400, "max_edit_pixels": 1048576}


def _load() -> dict:
    """image_gen.mflux settings from config.yaml over DEFAULTS; image_gen.model (the picker's choice) fills 'model'."""
    try:
        from hermes_cli.config import load_config
        section = load_config().get("image_gen") or {}
    except Exception:
        section = {}
    own = dict(section.get("mflux") or {})
    own.setdefault("model", section.get("model"))
    return {**DEFAULTS, **{k: v for k, v in own.items() if v not in (None, "")}}


def _pick(cfg: dict, key: str, kind: str) -> str:
    value = cfg.get(key)
    return value if value in MODELS and MODELS[value]["kind"] == kind else DEFAULTS[key]


def _ready(m: dict, cfg: dict) -> bool:
    if m["cmd"] is None:
        return bool(cfg["ming_dir"] and cfg["ming_python"]
                    and Path(cfg["ming_dir"]).expanduser().is_dir() and Path(cfg["ming_python"]).expanduser().is_file())
    return (Path(cfg["bin_dir"]).expanduser() / m["cmd"]).is_file()


def _edit_size(src: str, cap: int) -> Optional[tuple]:
    """Source size scaled down to at most `cap` pixels, multiples of 16; None = let mflux use the source size.
    EXIF orientation is honoured because mflux rotates the source itself, so a wrong shape would stretch the result."""
    try:
        from PIL import Image
        with Image.open(src) as im:
            w, h = im.size
            if im.getexif().get(274, 1) in (5, 6, 7, 8):  # stored rotated by 90 degrees
                w, h = h, w
    except Exception:
        return None
    k = min(1.0, (cap / (w * h)) ** 0.5)
    return max(16, int(w * k) // 16 * 16), max(16, int(h * k) // 16 * 16)


def _out_dir() -> Path:
    path = Path(os.environ.get("HERMES_HOME") or "~/.hermes").expanduser() / "cache" / "generated" / "images"
    path.mkdir(parents=True, exist_ok=True)
    return path


class MFluxProvider(ImageGenProvider):
    @property
    def name(self) -> str:
        return NAME

    @property
    def display_name(self) -> str:
        return "MFlux (local)"

    def is_available(self) -> bool:
        cfg = _load()
        return any(_ready(m, cfg) for m in MODELS.values())

    def list_models(self) -> list:
        return [{"id": k, "display": m["display"], "speed": m["speed"], "strengths": m["strengths"], "price": "free (local)"}
                for k, m in MODELS.items() if m["kind"] == "text"]

    def default_model(self) -> Optional[str]:
        return DEFAULTS["model"]

    def get_setup_schema(self) -> dict:
        return {"name": "MFlux (local)", "badge": "free", "tag": "Local text-to-image and editing on Apple silicon", "env_vars": []}

    def capabilities(self) -> dict:
        return {"modalities": ["text", "image"], "max_reference_images": 1}

    def generate(self, prompt: str, aspect_ratio: str = DEFAULT_ASPECT_RATIO, *, image_url: Optional[str] = None,
                 reference_image_urls: Optional[list] = None, **kwargs: Any) -> dict:
        prompt = (prompt or "").strip()
        aspect = resolve_aspect_ratio(aspect_ratio)
        cfg = _load()
        src = (image_url or "").strip() or (normalize_reference_images(reference_image_urls) or [""])[0]
        mid = _pick(cfg, "edit_model", "edit") if src else _pick(cfg, "model", "text")
        m = MODELS[mid]

        def fail(msg: str, kind: str = "provider_error") -> dict:
            return error_response(error=msg, error_type=kind, provider=NAME, model=mid, prompt=prompt, aspect_ratio=aspect)

        if not prompt:
            return fail("Prompt is required and must be a non-empty string", "invalid_argument")
        if src.startswith("file://"):
            src = src[len("file://"):]
        if src and not os.path.isfile(src):
            return fail(f"image_url must be a local file path that exists, got: {src[:120]}", "invalid_argument")
        if not _ready(m, cfg):
            return fail(f"{mid} is not set up (bin_dir={cfg['bin_dir']}, or ming_dir/ming_python for Ming)", "missing_dependency")

        seed = random.randrange(2 ** 31)
        out = _out_dir() / f"mflux_{mid}_{int(time.time())}_{seed}.png"
        tmp = None
        if m["cmd"] is None:  # Ming writes image_00.png into a directory; square 1024 only
            aspect, size, cwd = "square", (1024, 1024), str(Path(cfg["ming_dir"]).expanduser())
            tmp = tempfile.mkdtemp(prefix="ming_")
            cmd = [str(Path(cfg["ming_python"]).expanduser()), "-m", "ming_mlx.generate", "--model", cwd,
                   "--resolution", "1024", "--steps", str(m["steps"]), "--seed", str(seed),
                   f"--prompt={prompt}", "--output-dir", tmp]
        else:
            size = _edit_size(src, int(cfg["max_edit_pixels"])) if src else SIZES[aspect]
            if src and size:  # report the shape the edit really has
                aspect = "landscape" if size[0] > size[1] else "portrait" if size[0] < size[1] else "square"
            cwd = None
            cmd = [str(Path(cfg["bin_dir"]).expanduser() / m["cmd"]), "--model", m["model"], f"--prompt={prompt}",
                   "--steps", str(m["steps"]), "--seed", str(seed), "--output", str(out)]
            if size:
                cmd += ["--width", str(size[0]), "--height", str(size[1])]
            if src:
                cmd += ["--image-paths", src]
        started = time.time()
        # Hermes' own PYTHONPATH/VIRTUAL_ENV (python 3.14) would shadow mflux's python 3.12 packages.
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
        try:
            run = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=int(cfg["timeout_s"]))
            if tmp and run.returncode == 0 and (Path(tmp) / "image_00.png").is_file():
                shutil.move(str(Path(tmp) / "image_00.png"), out)
        except subprocess.TimeoutExpired:
            return fail(f"{mid} timed out after {cfg['timeout_s']}s", "timeout")
        except OSError as exc:
            return fail(f"cannot run {cmd[0]}: {exc}", "missing_dependency")
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
        if run.returncode != 0 or not out.is_file():
            return fail(f"{mid} failed (exit {run.returncode}): {(run.stderr or run.stdout)[-600:]}")
        extra = {"seconds": round(time.time() - started, 1), "seed": seed}
        if size:
            extra["size"] = f"{size[0]}x{size[1]}"
        return success_response(image=str(out), model=mid, prompt=prompt, aspect_ratio=aspect, provider=NAME,
                                modality="image" if src else "text", extra=extra)


def register(ctx) -> None:
    ctx.register_image_gen_provider(MFluxProvider())
