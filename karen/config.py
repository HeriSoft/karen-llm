"""Paths, defaults and persistent settings for Karen LLM."""
import json
import sys
from pathlib import Path

# In a compiled build (Nuitka/PyInstaller onefile) __file__ and sys.executable point inside a temp
# extraction dir, so anchor user data (Models, engine, config, logs) next to the real KLLM.exe.
IS_FROZEN = bool(getattr(sys, "frozen", False) or "__compiled__" in globals())


def exe_path() -> Path:
    """Absolute path of the running KLLM.exe (frozen) — Nuitka onefile exposes it via the
    NUITKA_ONEFILE_BINARY env var; fall back to argv[0]/executable."""
    import os
    return Path(os.environ.get("NUITKA_ONEFILE_BINARY") or sys.argv[0] or sys.executable).resolve()


if IS_FROZEN:
    APP_DIR = exe_path().parent
else:
    APP_DIR = Path(__file__).resolve().parent.parent
MODELS_DIR = APP_DIR / "Models"
ENGINE_DIR = APP_DIR / "engine"
CONFIG_FILE = APP_DIR / "config.json"

DEFAULT_REPO = "Abiray/Inkling-2-Mini-Unbound-Uncensored-v3.1-GSQ-RCO-GGUF"

# Fallback file list (used when the Hugging Face API cannot be reached).
DEFAULT_REPO_FILES = {
    "Inkling-2-Mini-Unbound-Uncensored-v3.1-GSQ-RCO-IQ3_S.gguf": 11_640_000_000,
    "Inkling-2-Mini-Unbound-Uncensored-v3.1-GSQ-RCO-IQ3_XXS.gguf": 10_870_000_000,
    "Inkling-2-Mini-Unbound-Uncensored-v3.1-GSQ-RCO-Q2_K_XL.gguf": 10_070_000_000,
    "Inkling-2-Mini-Unbound-Uncensored-v3.1-GSQ-RCO-IQ2_S.gguf": 9_280_000_000,
    "mmproj-Inkling-2-Mini-BF16.gguf": 642_000_000,
}

DEFAULTS = {
    "last_model": "",
    "ctx_size": 8192,
    "temperature": 0.7,
    "max_tokens": 0,  # 0 = unlimited
    "gpu_auto": True,
    "gpu_layers": 99,
    "use_vision": True,
    "system_prompt": "Bạn là Karen, một trợ lý AI thân thiện, thông minh, chạy hoàn toàn trên máy tính cá nhân. "
                     "Hãy trả lời bằng ngôn ngữ của người dùng.",
    "download_quant": "",
    "download_mmproj": True,
    "auto_update": True,
}


def load() -> dict:
    data = dict(DEFAULTS)
    try:
        data.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return data


def save(data: dict) -> None:
    try:
        CONFIG_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def ensure_dirs() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    ENGINE_DIR.mkdir(parents=True, exist_ok=True)


def is_aux_gguf(name: str) -> bool:
    """mmproj / speculative-draft files are not chat models."""
    n = name.lower()
    return "mmproj" in n or "dspark" in n or "draft" in n


def scan_models() -> list[Path]:
    if not MODELS_DIR.exists():
        return []
    out = [p for p in MODELS_DIR.rglob("*.gguf") if not is_aux_gguf(p.name)]
    # multi-part files: keep only the first shard
    out = [p for p in out if "-of-" not in p.stem or "-00001-of-" in p.stem]
    return sorted(out, key=lambda p: p.name.lower())


def find_mmproj(model: Path) -> Path | None:
    cands = sorted(model.parent.glob("*mmproj*.gguf"))
    return cands[0] if cands else None


def human_size(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B", "KB") else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
