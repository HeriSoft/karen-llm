"""Build a single compiled KLLM.exe with Nuitka (onefile, MSVC).

    .venv\\Scripts\\python build.py

Output: build/KLLM.exe — a standalone executable that needs no Python install. The whole app is
compiled to native code, so the source is not shipped (anti-crack). Models/, engine/, config.json
and logs/ are kept next to KLLM.exe at runtime and are never bundled into it.
"""
import subprocess
import sys
from pathlib import Path

from karen.version import __version__

ROOT = Path(__file__).resolve().parent


def main() -> int:
    args = [
        sys.executable, "-m", "nuitka", "app.py",
        "--onefile", "--standalone",
        "--enable-plugin=tk-inter",
        "--include-package=customtkinter,tkinterdnd2,docx,pptx,openpyxl,pypdf,PIL,pynvml,requests,charset_normalizer",
        "--include-package-data=customtkinter",
        "--include-package-data=tkinterdnd2",
        "--windows-console-mode=disable",
        "--msvc=latest",
        "--assume-yes-for-downloads",
        f"--product-name=Karen LLM",
        f"--product-version={__version__}",
        f"--file-version={__version__}",
        "--file-description=Karen LLM - Local AI Chat",
        "--copyright=HeriSoft",
        "--company-name=HeriSoft",
        "--output-filename=KLLM.exe",
        "--output-dir=build",
        "--remove-output",
    ]
    icon = ROOT / "icon.ico"
    if icon.exists():
        args.append(f"--windows-icon-from-ico={icon}")
        args.append("--include-data-files=icon.ico=icon.ico")  # so the window title bar icon works too
    print("Building KLLM.exe", __version__, "…")
    rc = subprocess.run(args, cwd=ROOT).returncode
    out = ROOT / "build" / "KLLM.exe"
    if rc == 0 and out.exists():
        print("\nDone:", out, f"({out.stat().st_size / 1e6:.1f} MB)")
    else:
        print("\nBuild failed (rc=%s)" % rc)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
