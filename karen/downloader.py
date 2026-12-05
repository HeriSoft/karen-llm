"""Resumable HTTP downloads + Hugging Face repo listing."""
import time
import threading
from pathlib import Path

import requests

from .version import __version__

HEADERS = {"User-Agent": f"KarenLLM/{__version__}"}


class DownloadCancelled(Exception):
    pass


def list_repo_files(repo: str) -> dict[str, int]:
    """Return {filename: size} for .gguf files in a Hugging Face model repo."""
    r = requests.get(f"https://huggingface.co/api/models/{repo}/tree/main", headers=HEADERS, timeout=15)
    r.raise_for_status()
    return {f["path"]: int(f.get("size") or 0) for f in r.json()
            if f.get("type") == "file" and f["path"].endswith(".gguf")}


def hf_url(repo: str, filename: str) -> str:
    return f"https://huggingface.co/{repo}/resolve/main/{filename}?download=true"


def download_file(url: str, dest: Path, progress=None, cancel: threading.Event | None = None,
                  expected_size: int = 0) -> Path:
    """Download url -> dest with resume support (.part file).

    progress(done_bytes, total_bytes, speed_bytes_per_s) is called periodically.
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and (not expected_size or dest.stat().st_size == expected_size):
        if progress:
            progress(dest.stat().st_size, dest.stat().st_size, 0)
        return dest

    part = dest.with_name(dest.name + ".part")
    done = part.stat().st_size if part.exists() else 0
    headers = dict(HEADERS)
    if done:
        headers["Range"] = f"bytes={done}-"

    with requests.get(url, headers=headers, stream=True, timeout=(15, 60), allow_redirects=True) as r:
        if r.status_code == 416:  # already complete
            part.replace(dest)
            return dest
        r.raise_for_status()
        if done and r.status_code != 206:  # server ignored Range -> restart
            done = 0
        total = int(r.headers.get("Content-Length") or 0) + done
        if expected_size and not total:
            total = expected_size

        mode = "ab" if done else "wb"
        last_t, last_done, speed = time.time(), done, 0.0
        with open(part, mode) as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled()
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                now = time.time()
                if now - last_t >= 0.5:
                    inst = (done - last_done) / (now - last_t)
                    speed = inst if speed == 0 else speed * 0.7 + inst * 0.3
                    last_t, last_done = now, done
                    if progress:
                        progress(done, total, speed)
    if progress:
        progress(done, total or done, 0)
    part.replace(dest)
    return dest
