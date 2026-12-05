"""Self-update from GitHub Releases.

check_latest() asks GitHub for the newest release; apply_update() downloads its source zip and copies
the app files over the current install, leaving user data (models, engine, config, venv, logs) alone.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import requests

from .config import APP_DIR
from .version import GITHUB_REPO, __version__

HEADERS = {"User-Agent": f"KarenLLM/{__version__}", "Accept": "application/vnd.github+json"}
# top-level names that belong to the user, never touched by an update
PRESERVE = {"Models", "engine", "logs", "temp", ".venv", "venv", "config.json", ".git", "__pycache__"}
# True when running as a compiled KLLM.exe rather than from .py source
IS_FROZEN = bool(getattr(sys, "frozen", False) or getattr(sys, "__compiled__", False))
EXE_ASSET = "KLLM.exe"


def parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums[:4]) or (0,)


def is_newer(latest: str, current: str = __version__) -> bool:
    a, b = parse_version(latest), parse_version(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def check_latest(timeout: float = 10) -> dict | None:
    """Return info about the latest GitHub release, or None if there is none / no network."""
    r = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest", headers=HEADERS,
                     timeout=timeout)
    if r.status_code == 404:
        return None
    if r.status_code in (403, 429):  # API rate limit (60/h per IP without a token) → use the web redirect
        return _check_latest_web(timeout)
    r.raise_for_status()
    rel = r.json()
    assets = rel.get("assets") or []
    is_exe = False
    url = rel.get("zipball_url")
    if IS_FROZEN:  # a compiled build updates itself from the uploaded KLLM.exe asset
        exe = next((a for a in assets if a.get("name", "").lower() == EXE_ASSET.lower()), None) \
            or next((a for a in assets if a.get("name", "").lower().endswith(".exe")), None)
        if exe:
            url, is_exe = exe["browser_download_url"], True
    else:
        for a in assets:  # prefer an uploaded source zip if the release has one
            if a.get("name", "").lower().endswith(".zip"):
                url = a["browser_download_url"]
                break
    tag = rel.get("tag_name", "")
    return {"tag": tag, "version": tag.lstrip("vV"), "name": rel.get("name") or tag,
            "notes": (rel.get("body") or "").strip(), "zip_url": url, "is_exe": is_exe,
            "html_url": rel.get("html_url")}


def _check_latest_web(timeout: float) -> dict | None:
    """github.com/<repo>/releases/latest redirects to .../releases/tag/<tag>; not rate limited."""
    r = requests.get(f"https://github.com/{GITHUB_REPO}/releases/latest", headers={"User-Agent": HEADERS["User-Agent"]},
                     allow_redirects=False, timeout=timeout)
    m = re.search(r"/releases/tag/([^/?#]+)", r.headers.get("Location", ""))
    if not m:
        return None
    tag = m.group(1)
    if IS_FROZEN:  # assets live at a predictable URL, so we can update without the API
        return {"tag": tag, "version": tag.lstrip("vV"), "name": tag, "notes": "", "is_exe": True,
                "zip_url": f"https://github.com/{GITHUB_REPO}/releases/download/{tag}/{EXE_ASSET}",
                "html_url": f"https://github.com/{GITHUB_REPO}/releases/tag/{tag}"}
    return {"tag": tag, "version": tag.lstrip("vV"), "name": tag, "notes": "", "is_exe": False,
            "zip_url": f"https://github.com/{GITHUB_REPO}/archive/refs/tags/{tag}.zip",
            "html_url": f"https://github.com/{GITHUB_REPO}/releases/tag/{tag}"}


def _download(url: str, dest: Path, progress=None) -> None:
    with requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, stream=True, timeout=30) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(256 * 1024):
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)


def apply_update(info: dict, progress=None, log=None) -> None:
    """Install the latest release. For a compiled build this swaps KLLM.exe; from source it copies
    the new files over APP_DIR. Raises on failure (nothing half-applied)."""
    log = log or (lambda s: None)
    if IS_FROZEN or info.get("is_exe"):
        return _apply_exe_update(info, progress, log)
    work = Path(tempfile.mkdtemp(prefix="karen_update_"))
    try:
        zpath = work / "release.zip"
        log("Đang tải bản cập nhật…")
        _download(info["zip_url"], zpath, progress)
        log("Đang giải nén…")
        with zipfile.ZipFile(zpath) as z:
            z.extractall(work / "src")
        src = work / "src"
        entries = [p for p in src.iterdir()]
        if len(entries) == 1 and entries[0].is_dir():  # GitHub zipballs wrap everything in one folder
            src = entries[0]
        if not (src / "app.py").exists():
            raise RuntimeError("Gói cập nhật không hợp lệ (không thấy app.py).")

        old_req = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""
        backup = APP_DIR / "temp" / f"backup_{__version__}_{int(time.time())}"
        log("Đang cài đặt…")
        for item in src.iterdir():
            if item.name in PRESERVE:
                continue
            target = APP_DIR / item.name
            if target.exists():
                backup.mkdir(parents=True, exist_ok=True)
                if target.is_dir():
                    shutil.copytree(target, backup / item.name, dirs_exist_ok=True)
                else:
                    shutil.copy2(target, backup / item.name)
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy2(item, target)

        new_req = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""
        if new_req != old_req:
            log("Đang cài thư viện mới…")
            install_requirements()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _apply_exe_update(info: dict, progress=None, log=None) -> None:
    """Download the new KLLM.exe next to the running one, then hand off to a tiny batch script that
    waits for this process to exit, replaces the exe and relaunches it. Call restart()=False after."""
    log = log or (lambda s: None)
    if not str(info.get("zip_url", "")).lower().endswith(".exe"):
        raise RuntimeError("Bản phát hành chưa có file KLLM.exe để cập nhật.")
    exe = Path(sys.executable).resolve()
    new = exe.with_name(exe.stem + "_new.exe")
    log("Đang tải bản cập nhật…")
    _download(info["zip_url"], new, progress)
    if new.stat().st_size < 1_000_000:  # a real build is tens of MB; guard against an error page
        new.unlink(missing_ok=True)
        raise RuntimeError("Tải bản cập nhật không thành công (file quá nhỏ).")
    log("Đang cài đặt…")
    bat = exe.with_name("_kllm_update.bat")
    bat.write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        ":wait\r\n"
        f'tasklist /fi "imagename eq {exe.name}" | find /i "{exe.name}" >nul '
        "&& (ping -n 2 127.0.0.1 >nul & goto wait)\r\n"
        f'move /y "{new.name}" "{exe.name}" >nul\r\n'
        f'start "" "{exe.name}"\r\n'
        'del "%~f0"\r\n',
        encoding="utf-8")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(exe.parent), creationflags=flags,
                     close_fds=True)


def _console_python() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        return str(exe.with_name("python.exe"))
    return str(exe)


def install_requirements() -> None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run([_console_python(), "-m", "pip", "install", "-q", "-r", str(APP_DIR / "requirements.txt")],
                   cwd=APP_DIR, check=True, creationflags=flags)


def restart() -> None:
    """Start a fresh copy of the app; the caller should then close itself. For a compiled build the
    update batch already relaunches the exe, so this does nothing."""
    if IS_FROZEN:
        return
    subprocess.Popen([sys.executable, str(APP_DIR / "app.py")], cwd=APP_DIR)
