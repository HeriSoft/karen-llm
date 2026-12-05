"""llama.cpp backend: installs the official llama-server build and talks to it over HTTP.

llama-server is used (instead of python bindings) because it always supports the newest
model architectures (e.g. Inkling 2) and multimodal projectors (--mmproj).
"""
import json
import os
import re
import socket
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import requests

from . import config as cfg
from .downloader import download_file, HEADERS

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ----------------------------------------------------------------------------- install
def find_server() -> Path | None:
    exe = "llama-server.exe" if os.name == "nt" else "llama-server"
    for p in cfg.ENGINE_DIR.rglob(exe):
        return p
    return None


def installed_version() -> str:
    f = cfg.ENGINE_DIR / "version.txt"
    return f.read_text(encoding="utf-8").strip() if f.exists() else ""


def pick_variant(has_nvidia: bool) -> str:
    return "cuda-12.4" if has_nvidia else "vulkan"


def install_engine(variant: str, progress=None, cancel=None, log=None) -> str:
    """Download the latest llama.cpp Windows build (+ CUDA runtime) into ENGINE_DIR."""
    log = log or (lambda *_: None)
    log("Đang tìm bản llama.cpp mới nhất...")
    r = requests.get("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10",
                     headers=HEADERS, timeout=20)
    r.raise_for_status()
    release = None
    for rel in r.json():
        names = [a["name"] for a in rel.get("assets", [])]
        if any(f"bin-win-{variant}-x64.zip" in n and n.startswith("llama-") for n in names):
            release = rel
            break
    if release is None:
        raise RuntimeError(f"Không tìm thấy bản build llama.cpp cho '{variant}'.")

    assets = []
    for a in release["assets"]:
        n = a["name"]
        if n.startswith("llama-") and n.endswith(f"bin-win-{variant}-x64.zip"):
            assets.append(a)
        elif variant.startswith("cuda") and n.startswith("cudart-") and n.endswith(f"win-{variant}-x64.zip"):
            assets.append(a)

    target = cfg.ENGINE_DIR / "llama.cpp"
    tmp = cfg.ENGINE_DIR / "_downloads"
    tmp.mkdir(parents=True, exist_ok=True)
    total = sum(a["size"] for a in assets) or 1
    base = 0
    for a in assets:
        log(f"Đang tải {a['name']}...")
        z = download_file(a["browser_download_url"], tmp / a["name"],
                          progress=(lambda d, t, s, b=base: progress and progress(b + d, total, s)),
                          cancel=cancel, expected_size=a["size"])
        base += a["size"]
        log(f"Đang giải nén {a['name']}...")
        with zipfile.ZipFile(z) as zf:
            for m in zf.infolist():
                dest = (target / m.filename).resolve()
                if not str(dest).startswith(str(target.resolve())):
                    continue  # skip unsafe paths
                zf.extract(m, target)
        z.unlink(missing_ok=True)
    (cfg.ENGINE_DIR / "version.txt").write_text(f"{release['tag_name']} ({variant})", encoding="utf-8")
    if find_server() is None:
        raise RuntimeError("Đã giải nén nhưng không thấy llama-server.exe")
    return release["tag_name"]


# ----------------------------------------------------------------------------- server
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


STAGES = [
    (re.compile(r"loading model", re.I), 1, "Khởi động llama.cpp"),
    (re.compile(r"fitting params", re.I), 2, "Tính phân bổ GPU / CPU"),
    (re.compile(r"llama_model_loader: loaded meta", re.I), 4, "Đọc thông tin model"),
    (re.compile(r"load_tensors: loading model tensors", re.I), 8, "Nạp tensor vào RAM/VRAM"),
    (re.compile(r"llama_context: constructing", re.I), 88, "Tạo context"),
    (re.compile(r"llama_kv_cache", re.I), 90, "Tạo KV cache"),
    (re.compile(r"clip_model_loader|mtmd_init|loaded multimodal", re.I), 94, "Nạp bộ xử lý hình ảnh (mmproj)"),
    (re.compile(r"initializing, n_slots|warming up", re.I), 97, "Khởi tạo & warm-up"),
    (re.compile(r"listening on|all slots are idle|model loaded", re.I), 100, "Sẵn sàng"),
]
GPU_BUF = re.compile(r"(CUDA\d+|Vulkan\d+|ROCm\d+|SYCL\d+) model buffer size =\s*([\d.]+) MiB")


class LlamaServer:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.model: Path | None = None
        self.vision = False
        self.ready = False
        self.log_tail: list[str] = []
        self.gpu_model_bytes = 0  # announced by llama.cpp; used to compute load %
        self.in_tensor_stage = False
        self.n_ctx = 8192
        self.low_ram = True

    @property
    def pid(self):
        return self.proc.pid if self.proc and self.proc.poll() is None else None

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, model: Path, mmproj: Path | None, ctx: int, ngl: int | None,
              on_progress, on_ready, on_error, on_log=None, low_ram: bool = True):
        self.stop()
        exe = find_server()
        if exe is None:
            on_error("Chưa cài engine llama.cpp")
            return
        self.port = _free_port()
        self.model, self.vision, self.ready = model, mmproj is not None, False
        self.low_ram = low_ram
        self.n_ctx = ctx
        self.log_tail = []
        self.gpu_model_bytes = 0
        self.in_tensor_stage = False
        log_dir = cfg.APP_DIR / "logs"
        log_dir.mkdir(exist_ok=True)
        log_file = log_dir / "llama-server.log"
        try:
            log_file.unlink(missing_ok=True)
        except OSError:
            pass
        # -lv 4: log loading stages + buffer sizes. --log-file: written immediately
        # (stdout to a pipe is block-buffered, so stages would arrive late).
        args = [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(self.port),
                "-c", str(ctx), "-lv", "4", "--log-file", str(log_file), "--log-colors", "off"]
        if low_ram:
            # read weights into GPU/CPU buffers instead of memory-mapping the whole file:
            # saves several GB of RAM when the model sits on the GPU
            args += ["--load-mode", "none"]
        if ngl is not None:
            args += ["-ngl", str(ngl)]
        if mmproj is not None:
            args += ["--mmproj", str(mmproj)]
        try:
            self.proc = subprocess.Popen(args, cwd=str(exe.parent), stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                         creationflags=CREATE_NO_WINDOW)
        except Exception as e:
            on_error(f"Không chạy được llama-server: {e}")
            return
        proc = self.proc
        state = {"pct": 0.0, "done": False}

        def report(pct, stage):
            if pct > state["pct"]:
                state["pct"] = pct
            on_progress(state["pct"], stage)

        def reader():
            f = None
            buf = ""
            while proc.poll() is None or f is not None:
                if f is None:
                    try:
                        f = open(log_file, "r", encoding="utf-8", errors="replace")
                    except OSError:
                        time.sleep(0.2)
                        continue
                chunk = f.read()
                if not chunk:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.15)
                    continue
                buf += chunk
                *lines, buf = buf.split("\n")
                for ln in lines:
                    self._handle_line(ln, report, on_log)
            if f:
                f.close()

        def health():
            while proc.poll() is None:
                try:
                    r = requests.get(self.base + "/health", timeout=2)
                    if r.status_code == 200:
                        state["done"] = True
                        self.fetch_ctx()
                        self.ready = True
                        report(100, "Sẵn sàng")
                        on_ready()
                        return
                except Exception:
                    pass
                time.sleep(0.4)
            if not state["done"]:
                tail = "\n".join(self.log_tail[-12:])
                on_error(f"llama-server đã dừng (mã {proc.returncode}).\n\n{tail}")

        threading.Thread(target=reader, daemon=True).start()
        threading.Thread(target=health, daemon=True).start()

    def _handle_line(self, line, report, on_log):
        s = line.strip()
        if not s:
            return
        self.log_tail.append(s)
        self.log_tail = self.log_tail[-200:]
        if on_log:
            on_log(s)
        if self.ready or "llama_model_loader: - " in s:
            return  # skip metadata dump lines
        m = GPU_BUF.search(s)
        if m:
            self.gpu_model_bytes += int(float(m.group(2)) * 1024 * 1024)
        for rx, pct, stage in STAGES:
            if rx.search(s):
                self.in_tensor_stage = pct == 8
                if pct < 100:
                    report(pct, stage)
                break

    def stop(self):
        p, self.proc = self.proc, None
        self.ready = False
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=8)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    # ------------------------------------------------------------------ chat
    def chat_stream(self, messages, temperature=0.7, max_tokens=0, cancel: threading.Event | None = None):
        """Yield ('reasoning'|'content'|'stats', value)."""
        payload = {"messages": messages, "stream": True, "temperature": temperature,
                   "stream_options": {"include_usage": True}}
        if max_tokens and max_tokens > 0:
            payload["max_tokens"] = max_tokens
        with requests.post(self.base + "/v1/chat/completions", json=payload, stream=True,
                           timeout=(10, None)) as r:
            if r.status_code != 200:
                try:
                    msg = r.json().get("error", {}).get("message") or r.text
                except Exception:
                    msg = r.text
                raise RuntimeError(f"Lỗi server ({r.status_code}): {msg}")
            for raw in r.iter_lines(decode_unicode=False):
                if cancel is not None and cancel.is_set():
                    break
                if not raw or not raw.startswith(b"data:"):
                    continue
                data = raw[5:].strip()
                if data == b"[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                if "error" in obj:
                    raise RuntimeError(str(obj["error"]))
                for c in obj.get("choices") or []:
                    delta = c.get("delta") or {}
                    if delta.get("reasoning_content"):
                        yield "reasoning", delta["reasoning_content"]
                    if delta.get("content"):
                        yield "content", delta["content"]
                    if c.get("finish_reason"):
                        yield "finish", c["finish_reason"]
                if obj.get("usage"):
                    yield "usage", obj["usage"]
                if obj.get("timings"):
                    yield "stats", obj["timings"]

    # ------------------------------------------------------------------ context helpers
    def fetch_ctx(self):
        """Per-conversation context size actually used by the server."""
        try:
            p = requests.get(self.base + "/props", timeout=5).json()
            n = (p.get("default_generation_settings") or {}).get("n_ctx") or p.get("n_ctx")
            if n:
                self.n_ctx = int(n)
        except Exception:
            pass

    def count_tokens(self, text: str) -> int:
        if not text:
            return 0
        try:
            r = requests.post(self.base + "/tokenize", json={"content": text}, timeout=30)
            return len(r.json()["tokens"])
        except Exception:
            return len(text) // 3 + 1
