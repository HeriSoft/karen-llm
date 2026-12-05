"""Karen LLM — chat with local GGUF models on your own PC."""
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

sys.path.insert(0, str(Path(__file__).resolve().parent))
from karen import config as cfg  # noqa: E402
from karen.attachments import IMAGE_EXTS, load_attachment  # noqa: E402
from karen.downloader import DownloadCancelled, download_file, hf_url, list_repo_files  # noqa: E402
from karen.engine import LlamaServer, find_server, install_engine, installed_version, pick_variant  # noqa: E402
from karen.monitor import SystemMonitor  # noqa: E402
from karen import updater  # noqa: E402
from karen.version import __version__  # noqa: E402

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:
    HAS_DND = False

C = dict(
    bg="#0c0e15", side="#11141e", card="#181c29", card2="#20253a", border="#2a3047",
    accent="#7c5cff", accent_h="#6846f0", pink="#ff5ca8", cyan="#3ad1ff",
    text="#e8eaf3", muted="#8a90a8", dim="#5d6380",
    user="#4d3bc4", bot="#171b28", code="#0a0c13", ok="#2fd28f", warn="#f6b44c", err="#ff5f6d",
)
FONT = "Segoe UI"
MONO = "Cascadia Mono" if sys.platform == "win32" else "Consolas"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")


# ============================================================================ widgets
class Card(ctk.CTkFrame):
    def __init__(self, master, title, icon=""):
        super().__init__(master, fg_color=C["card"], corner_radius=14, border_width=1, border_color=C["border"])
        ctk.CTkLabel(self, text=f"{icon}  {title}" if icon else title, font=(FONT, 13, "bold"),
                     text_color=C["text"], anchor="w").pack(fill="x", padx=14, pady=(12, 6))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=14, pady=(0, 12))


class Meter(ctk.CTkFrame):
    """Small resource gauge: title, value text and a bar."""

    def __init__(self, master, title, color):
        super().__init__(master, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(8, 2))
        ctk.CTkLabel(top, text=title, font=(FONT, 11, "bold"), text_color=C["muted"]).pack(side="left")
        self.pct = ctk.CTkLabel(top, text="--", font=(FONT, 12, "bold"), text_color=color)
        self.pct.pack(side="right")
        self.bar = ctk.CTkProgressBar(self, height=6, progress_color=color, fg_color=C["card2"], corner_radius=3)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=12, pady=2)
        self.sub = ctk.CTkLabel(self, text="", font=(FONT, 10), text_color=C["muted"], anchor="w")
        self.sub.pack(fill="x", padx=12, pady=(0, 6))

    def set(self, frac, pct_text, sub=""):
        self.bar.set(max(0.0, min(1.0, frac)))
        self.pct.configure(text=pct_text)
        self.sub.configure(text=sub)


TILE_W, TILE_H, TILE_GAP = 210, 52, 6
EXT_COLORS = {"pdf": "#e5484d", "doc": "#3b82f6", "docx": "#3b82f6", "xls": "#22a06b", "xlsx": "#22a06b",
              "csv": "#22a06b", "ppt": "#f97316", "pptx": "#f97316", "txt": "#64748b", "md": "#64748b",
              "json": "#eab308"}


def _short_name(name, limit=24):
    if len(name) <= limit:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext) > 6:
        return name[:limit - 1] + "…"
    keep = limit - len(ext) - 2
    return stem[:keep] + "…." + ext


def _thumb(path, size):
    try:
        from PIL import Image, ImageOps
        im = Image.open(path)
        im.load()
        im = ImageOps.fit(im.convert("RGB"), (size * 2, size * 2))
        return ctk.CTkImage(light_image=im, dark_image=im, size=(size, size))
    except Exception:
        return None


class AttachTile(ctk.CTkFrame):
    """Fixed-size card for one attachment: thumbnail / file badge, name, size, optional remove button."""

    def __init__(self, master, att, bg, on_remove=None):
        super().__init__(master, width=TILE_W, height=TILE_H, fg_color=bg, corner_radius=10,
                         border_width=1, border_color=C["border"])
        self.grid_propagate(False)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure((0, 1), weight=1)
        side = TILE_H - 14
        img = _thumb(att.get("path", ""), side) if att["kind"] == "image" else None
        if img is not None:
            self._img = img
            icon = ctk.CTkLabel(self, text="", image=img, width=side, height=side)
        else:
            ext = Path(att["name"]).suffix.lstrip(".").lower()
            label = (ext[:4] or "file").upper() if att["kind"] != "image" else "IMG"
            icon = ctk.CTkLabel(self, text=label, width=side, height=side, corner_radius=8,
                                font=(FONT, 9, "bold"), text_color="#ffffff",
                                fg_color=EXT_COLORS.get(ext, C["accent"]))
        icon.grid(row=0, column=0, rowspan=2, padx=(7, 8), pady=7)
        ctk.CTkLabel(self, text=_short_name(att["name"], 19 if on_remove else 24), font=(FONT, 11), text_color=C["text"],
                     anchor="sw", height=18).grid(row=0, column=1, sticky="sew")
        ctk.CTkLabel(self, text=cfg.human_size(att["size"]), font=(FONT, 9), text_color=C["muted"],
                     anchor="nw", height=16).grid(row=1, column=1, sticky="new")
        if on_remove:
            ctk.CTkButton(self, text="✕", width=22, height=22, corner_radius=11, font=(FONT, 10),
                          fg_color="transparent", hover_color=C["err"], text_color=C["muted"],
                          command=on_remove).grid(row=0, column=2, rowspan=2, padx=(2, 6))


class TileFlow(ctk.CTkFrame):
    """Wraps fixed-size tiles into rows that fit the available width, so they never push siblings."""

    def __init__(self, master):
        super().__init__(master, fg_color="transparent", height=1, corner_radius=0)
        self.grid_propagate(False)
        self.tiles = []
        self._cols = 0
        self.bind("<Configure>", lambda e: self._layout())

    def set_tiles(self, tiles):
        for w in self.tiles:
            w.destroy()
        self.tiles = tiles
        self._cols = 0
        self._layout()

    def _layout(self):
        if not self.tiles:
            self.configure(height=1)
            return
        sc = self._get_widget_scaling()
        w = self.winfo_width()
        cols = max(1, int((w + TILE_GAP * sc) // ((TILE_W + TILE_GAP) * sc))) if w > 1 else 3
        cols = min(cols, len(self.tiles))
        if cols == self._cols:
            return
        self._cols = cols
        for i, t in enumerate(self.tiles):
            t.grid(row=i // cols, column=i % cols, padx=(0, TILE_GAP), pady=(0, TILE_GAP), sticky="w")
        rows = -(-len(self.tiles) // cols)
        self.configure(height=rows * (TILE_H + TILE_GAP))


class Bubble(ctk.CTkFrame):
    """One chat message. Uses tk.Text so text is selectable and wraps nicely."""

    def __init__(self, master, role, wheel, attachments=None):
        self.role = role
        is_user = role == "user"
        self.bg = C["user"] if is_user else C["bot"]
        super().__init__(master, fg_color=self.bg, corner_radius=16,
                         border_width=0 if is_user else 1, border_color=C["border"])
        self.wheel = wheel
        self._raw = ""
        self._think = ""
        self._pending = False

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(10, 0))
        ctk.CTkLabel(head, text="Bạn" if is_user else "✦ Karen", font=(FONT, 12, "bold"),
                     text_color="#ffffff" if is_user else C["pink"]).pack(side="left")
        if not is_user:
            ctk.CTkButton(head, text="⧉ Sao chép", width=70, height=22, font=(FONT, 10),
                          fg_color="transparent", hover_color=C["card2"], text_color=C["muted"],
                          command=self.copy).pack(side="right")

        if attachments:
            flow = TileFlow(self)
            flow.pack(fill="x", padx=(14, 8), pady=(8, 0))
            tile_bg = "#3b2ea0" if is_user else C["card2"]
            flow.set_tiles([AttachTile(flow, a, tile_bg) for a in attachments])

        # thinking section (hidden until reasoning arrives)
        self.think_wrap = ctk.CTkFrame(self, fg_color="transparent")
        self.think_btn = ctk.CTkButton(self.think_wrap, text="💭 Đang suy nghĩ…", height=24, anchor="w",
                                       font=(FONT, 11), fg_color=C["card2"], hover_color=C["border"],
                                       text_color=C["muted"], command=self.toggle_think)
        self.think_btn.pack(fill="x")
        self.think_text = self._make_text(self.think_wrap, fg=C["muted"], size=10, bg=C["card2"])
        self.think_open = True

        self.text = self._make_text(self, fg=C["text"], size=11, bg=self.bg)
        self.text.pack(fill="x", padx=6, pady=(4, 6))
        self.stats = ctk.CTkLabel(self, text="", font=(FONT, 10), text_color=C["dim"], anchor="w")
        if not is_user:
            self.stats.pack(fill="x", padx=14, pady=(0, 8))

    # -- text helpers
    def _make_text(self, master, fg, size, bg):
        t = tk.Text(master, wrap="word", bd=0, highlightthickness=0, bg=bg, fg=fg, font=(FONT, size),
                    padx=10, pady=4, height=1, width=10, insertwidth=0, cursor="xterm",
                    selectbackground="#5a49d6", selectforeground="#ffffff", spacing1=2, spacing3=2)
        t.tag_configure("code", font=(MONO, 10), background=C["code"], foreground="#c9d1ff",
                        lmargin1=14, lmargin2=14, rmargin=8, spacing1=0, spacing3=0)
        t.tag_configure("icode", font=(MONO, 10), background=C["code"], foreground="#ffb3d9")
        t.tag_configure("bold", font=(FONT, size, "bold"))
        t.tag_configure("h", font=(FONT, size + 3, "bold"), foreground="#ffffff", spacing1=6)
        t.tag_configure("lang", font=(MONO, 9), foreground=C["dim"], background=C["code"], lmargin1=14)
        t.bind("<Key>", lambda e: None if (e.state & 0x4) else "break")
        t.bind("<MouseWheel>", self._wheel)
        t._lastw = 0
        t.bind("<Configure>", lambda e, w=t: self._on_resize(w, e))
        return t

    def _wheel(self, e):
        self.wheel(e)
        return "break"

    def _on_resize(self, t, e):
        if abs(e.width - t._lastw) > 2:
            t._lastw = e.width
            self.fit(t)

    @staticmethod
    def fit(t):
        try:
            if t.winfo_width() < 60:  # not laid out yet; <Configure> will call us again
                return
            n = t.count("1.0", "end", "displaylines")
            n = n[0] if isinstance(n, tuple) else n
            t.configure(height=max(1, int(n or 1)))
        except Exception:
            pass

    def _schedule_fit(self):
        if not self._pending:
            self._pending = True
            self.after(60, self._do_fit)

    def _do_fit(self):
        self._pending = False
        self.fit(self.text)
        if self.think_wrap.winfo_ismapped():
            self.fit(self.think_text)

    # -- content
    def set_text(self, s):
        self._raw = s
        self.text.delete("1.0", "end")
        self.text.insert("1.0", s)
        self._schedule_fit()

    def append(self, kind, s):
        if kind == "reasoning":
            if not self.think_wrap.winfo_ismapped():
                self.think_wrap.pack(fill="x", padx=12, pady=(6, 0), before=self.text)
                self.think_text.pack(fill="x", pady=(2, 0))
            self._think += s
            self.think_text.insert("end", s)
            self.think_text.see("end")
        else:
            self._raw += s
            self.text.insert("end", s)
        self._schedule_fit()

    def toggle_think(self):
        self.think_open = not self.think_open
        if self.think_open:
            self.think_text.pack(fill="x", pady=(2, 0))
            self.fit(self.think_text)
        else:
            self.think_text.pack_forget()
        self._update_think_label()

    def _update_think_label(self):
        arrow = "▾" if self.think_open else "▸"
        self.think_btn.configure(text=f"{arrow} 💭 Quá trình suy nghĩ ({len(self._think)} ký tự)")

    def finalize(self, stats_text=""):
        if self._think:
            self.think_open = True
            self.toggle_think()  # collapse
        self.render_markdown(self._raw)
        if stats_text:
            self.stats.configure(text=stats_text)

    def render_markdown(self, s):
        t = self.text
        t.delete("1.0", "end")
        parts = re.split(r"```([^\n`]*)\n?(.*?)(?:```|$)", s, flags=re.S)
        # parts: text, lang, code, text, lang, code, ...
        for i in range(0, len(parts), 3):
            self._insert_inline(t, parts[i])
            if i + 2 < len(parts):
                lang, code = parts[i + 1].strip(), parts[i + 2].rstrip("\n")
                if not t.get("end-2c", "end-1c") in ("\n", ""):
                    t.insert("end", "\n")
                if lang:
                    t.insert("end", f" {lang}\n", "lang")
                t.insert("end", code + "\n", "code")
        self.fit(t)

    @staticmethod
    def _insert_inline(t, s):
        for line in s.splitlines(keepends=True):
            m = re.match(r"^(#{1,6})\s+(.*)", line)
            if m:
                t.insert("end", m.group(2).rstrip("\n") + ("\n" if line.endswith("\n") else ""), "h")
                continue
            for tok in re.split(r"(\*\*[^*\n]+\*\*|`[^`\n]+`)", line):
                if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
                    t.insert("end", tok[2:-2], "bold")
                elif tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
                    t.insert("end", tok[1:-1], "icode")
                else:
                    t.insert("end", tok)

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(self._raw)


# ============================================================================ app
BaseTk = ctk.CTk


class KarenApp(BaseTk):
    def __init__(self):
        super().__init__()
        if HAS_DND:
            try:
                self.TkdndVersion = TkinterDnD._require(self)
            except Exception:
                pass
        cfg.ensure_dirs()
        self.conf = cfg.load()
        self.title(f"Karen LLM {__version__} — Local AI Chat")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1440, sw - 60), min(900, sh - 110)
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - 30)}")
        self.minsize(1000, 640)
        self.configure(fg_color=C["bg"])
        for base in (Path(__file__).resolve().parent, cfg.APP_DIR):  # source dir, bundled, or next to exe
            icon = base / "icon.ico"
            if icon.exists():
                try:
                    self.iconbitmap(str(icon))
                except Exception:
                    pass
                break

        self.q: queue.Queue = queue.Queue()
        self.server = LlamaServer()
        self.monitor = SystemMonitor()
        self.models: dict[str, Path] = {}
        self.history: list[dict] = []
        self.pending: list[dict] = []
        self.gen_cancel = threading.Event()
        self.dl_cancel = threading.Event()
        self.eng_cancel = threading.Event()
        self.generating = False
        self.loading = False
        self.load_started = 0.0
        self.baseline = {}
        self.model_size = 0
        self.repo_files = dict(cfg.DEFAULT_REPO_FILES)

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_main()

        self.refresh_models()
        self.update_engine_status()
        self._fill_quants()
        self.after(30, self._poll_queue)
        threading.Thread(target=self._monitor_loop, daemon=True).start()
        threading.Thread(target=self._fetch_repo_files, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._welcome()
        self.updating = False
        if self.conf.get("auto_update", True):
            self.after(4000, lambda: self.check_update(silent=True))

    # ------------------------------------------------------------------ thread → UI
    def ui(self, fn, *a, **kw):
        self.q.put((fn, a, kw))

    def _poll_queue(self):
        try:
            for _ in range(500):
                fn, a, kw = self.q.get_nowait()
                try:
                    fn(*a, **kw)
                except Exception as e:  # keep UI alive
                    print("UI error:", e)
        except queue.Empty:
            pass
        self.after(30, self._poll_queue)

    # ------------------------------------------------------------------ sidebar
    def _build_sidebar(self):
        side = ctk.CTkFrame(self, fg_color=C["side"], corner_radius=0, width=340)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        side.grid_rowconfigure(1, weight=1)
        side.grid_columnconfigure(0, weight=1)

        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=18, pady=(18, 8))
        ctk.CTkLabel(brand, text="✦", font=(FONT, 30, "bold"), text_color=C["pink"]).pack(side="left")
        tb = ctk.CTkFrame(brand, fg_color="transparent")
        tb.pack(side="left", padx=10)
        ctk.CTkLabel(tb, text="Karen LLM", font=(FONT, 22, "bold"), text_color=C["text"]).pack(anchor="w")
        ctk.CTkLabel(tb, text="Trợ lý AI chạy 100% trên máy bạn", font=(FONT, 11),
                     text_color=C["muted"]).pack(anchor="w")

        sc = ctk.CTkScrollableFrame(side, fg_color="transparent", scrollbar_button_color=C["card2"])
        sc.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 10))

        # ---- version / update bar (pinned at the bottom of the sidebar)
        ub = ctk.CTkFrame(side, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        ub.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 14))
        ub.grid_columnconfigure(0, weight=1)
        self.upd_lbl = ctk.CTkLabel(ub, text=f"Phiên bản {__version__}", font=(FONT, 11),
                                    text_color=C["muted"], anchor="w")
        self.upd_lbl.grid(row=0, column=0, sticky="ew", padx=(12, 4), pady=8)
        self.upd_btn = ctk.CTkButton(ub, text="⟳ Kiểm tra cập nhật", height=28, width=130, font=(FONT, 11),
                                     fg_color=C["card2"], hover_color=C["border"],
                                     command=lambda: self.check_update(silent=False))
        self.upd_btn.grid(row=0, column=1, padx=(4, 8), pady=8)
        self.upd_bar = ctk.CTkProgressBar(ub, height=6, progress_color=C["ok"], fg_color=C["card2"])
        self.upd_bar.set(0)
        self.auto_upd_var = ctk.BooleanVar(value=self.conf.get("auto_update", True))
        ctk.CTkCheckBox(ub, text="Tự kiểm tra cập nhật khi mở", variable=self.auto_upd_var, font=(FONT, 10),
                        checkbox_width=16, checkbox_height=16, fg_color=C["accent"], hover_color=C["accent_h"],
                        border_color=C["border"]).grid(row=2, column=0, columnspan=2, sticky="w",
                                                       padx=12, pady=(0, 8))

        # ---- model card
        mc = Card(sc, "Model", "🧠")
        mc.pack(fill="x", padx=8, pady=6)
        row = ctk.CTkFrame(mc.body, fg_color="transparent")
        row.pack(fill="x")
        self.model_var = ctk.StringVar(value="")
        self.model_menu = ctk.CTkOptionMenu(row, variable=self.model_var, values=["(chưa có model)"],
                                            fg_color=C["card2"], button_color=C["accent"],
                                            button_hover_color=C["accent_h"], dropdown_fg_color=C["card"],
                                            font=(FONT, 11), dynamic_resizing=False, width=170,
                                            command=lambda _v: self._on_model_selected())
        self.model_menu.pack(side="left", fill="x", expand=True)
        self._icon_btn(row, "⟳", self.refresh_models).pack(side="left", padx=(6, 0))
        b = self._icon_btn(row, "Mở", self.open_models_folder)
        b.configure(width=40, font=(FONT, 11))
        b.pack(side="left", padx=(4, 0))
        self.model_info = ctk.CTkLabel(mc.body, text="", font=(FONT, 10), text_color=C["muted"],
                                       anchor="w", justify="left", wraplength=280)
        self.model_info.pack(fill="x", pady=(6, 2))
        self.vision_var = ctk.BooleanVar(value=self.conf["use_vision"])
        self.vision_chk = ctk.CTkCheckBox(mc.body, text="Bật đọc ảnh (mmproj)", variable=self.vision_var,
                                          font=(FONT, 11), fg_color=C["accent"], hover_color=C["accent_h"],
                                          border_color=C["border"])
        self.vision_chk.pack(anchor="w", pady=4)
        self.lowram_var = ctk.BooleanVar(value=self.conf.get("low_ram", True))
        ctk.CTkCheckBox(mc.body, text="Tiết kiệm RAM (không dùng mmap)", variable=self.lowram_var,
                        font=(FONT, 11), fg_color=C["accent"], hover_color=C["accent_h"],
                        border_color=C["border"]).pack(anchor="w", pady=(0, 4))

        btns = ctk.CTkFrame(mc.body, fg_color="transparent")
        btns.pack(fill="x", pady=(6, 4))
        self.load_btn = ctk.CTkButton(btns, text="▶  Nạp model", height=36, font=(FONT, 12, "bold"),
                                      fg_color=C["accent"], hover_color=C["accent_h"], command=self.load_model)
        self.load_btn.pack(side="left", fill="x", expand=True)
        self.unload_btn = ctk.CTkButton(btns, text="⏏", width=40, height=36, font=(FONT, 14),
                                        fg_color=C["card2"], hover_color=C["border"], command=self.unload_model)
        self.unload_btn.pack(side="left", padx=(6, 0))

        self.load_bar = ctk.CTkProgressBar(mc.body, height=10, progress_color=C["pink"], fg_color=C["card2"])
        self.load_bar.set(0)
        self.load_bar.pack(fill="x", pady=(8, 2))
        lrow = ctk.CTkFrame(mc.body, fg_color="transparent")
        lrow.pack(fill="x")
        self.load_status = ctk.CTkLabel(lrow, text="● Chưa nạp model", font=(FONT, 11), text_color=C["muted"],
                                        anchor="w")
        self.load_status.pack(side="left")
        self.load_pct = ctk.CTkLabel(lrow, text="0%", font=(FONT, 12, "bold"), text_color=C["pink"])
        self.load_pct.pack(side="right")
        self.load_stage = ctk.CTkLabel(mc.body, text="", font=(FONT, 10), text_color=C["dim"], anchor="w",
                                       wraplength=280, justify="left")
        self.load_stage.pack(fill="x")

        # ---- download card
        dc = Card(sc, "Tải model mặc định", "⬇")
        dc.pack(fill="x", padx=8, pady=6)
        ctk.CTkLabel(dc.body, text="Inkling-2-Mini Unbound v3.1 (GGUF)\nAbiray · Hugging Face",
                     font=(FONT, 10), text_color=C["muted"], justify="left", anchor="w").pack(fill="x")
        self.quant_var = ctk.StringVar(value="")
        self.quant_menu = ctk.CTkOptionMenu(dc.body, variable=self.quant_var, values=[""], font=(FONT, 11),
                                            fg_color=C["card2"], button_color=C["accent"],
                                            button_hover_color=C["accent_h"], dropdown_fg_color=C["card"],
                                            dynamic_resizing=False)
        self.quant_menu.pack(fill="x", pady=(6, 4))
        self.mmproj_dl_var = ctk.BooleanVar(value=self.conf["download_mmproj"])
        ctk.CTkCheckBox(dc.body, text="Kèm mmproj (đọc ảnh, 642 MB)", variable=self.mmproj_dl_var,
                        font=(FONT, 11), fg_color=C["accent"], hover_color=C["accent_h"],
                        border_color=C["border"]).pack(anchor="w", pady=2)
        drow = ctk.CTkFrame(dc.body, fg_color="transparent")
        drow.pack(fill="x", pady=(6, 0))
        self.dl_btn = ctk.CTkButton(drow, text="⬇  Tải về", height=32, font=(FONT, 12, "bold"),
                                    fg_color=C["card2"], hover_color=C["border"], border_width=1,
                                    border_color=C["accent"], command=self.download_model)
        self.dl_btn.pack(side="left", fill="x", expand=True)
        self.dl_cancel_btn = ctk.CTkButton(drow, text="✕", width=36, height=32, fg_color=C["card2"],
                                           hover_color=C["err"], command=lambda: self.dl_cancel.set())
        self.dl_cancel_btn.pack(side="left", padx=(6, 0))
        self.dl_bar = ctk.CTkProgressBar(dc.body, height=8, progress_color=C["cyan"], fg_color=C["card2"])
        self.dl_bar.set(0)
        self.dl_bar.pack(fill="x", pady=(8, 2))
        self.dl_status = ctk.CTkLabel(dc.body, text="", font=(FONT, 10), text_color=C["muted"], anchor="w",
                                      justify="left", wraplength=280)
        self.dl_status.pack(fill="x")

        # ---- engine card
        ec = Card(sc, "Engine llama.cpp", "⚙")
        ec.pack(fill="x", padx=8, pady=6)
        self.eng_status = ctk.CTkLabel(ec.body, text="", font=(FONT, 10), text_color=C["muted"], anchor="w",
                                       justify="left", wraplength=280)
        self.eng_status.pack(fill="x")
        erow = ctk.CTkFrame(ec.body, fg_color="transparent")
        erow.pack(fill="x", pady=(6, 0))
        variants = ["cuda-12.4", "cuda-13.5", "vulkan", "cpu"]
        self.variant_var = ctk.StringVar(value=pick_variant(self.monitor.gpu_ok))
        ctk.CTkOptionMenu(erow, variable=self.variant_var, values=variants, width=110, font=(FONT, 11),
                          fg_color=C["card2"], button_color=C["card2"], button_hover_color=C["border"],
                          dropdown_fg_color=C["card"]).pack(side="left")
        self.eng_btn = ctk.CTkButton(erow, text="Cài / Cập nhật", height=30, font=(FONT, 11),
                                     fg_color=C["card2"], hover_color=C["border"], command=self.install_engine)
        self.eng_btn.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.eng_bar = ctk.CTkProgressBar(ec.body, height=6, progress_color=C["ok"], fg_color=C["card2"])
        self.eng_bar.set(0)
        self.eng_bar.pack(fill="x", pady=(8, 0))

        # ---- settings card
        st = Card(sc, "Cài đặt sinh văn bản", "🎛")
        st.pack(fill="x", padx=8, pady=6)
        self.gpu_auto_var = ctk.BooleanVar(value=self.conf["gpu_auto"])
        ctk.CTkCheckBox(st.body, text="Tự động chia GPU/CPU (khuyên dùng)", variable=self.gpu_auto_var,
                        font=(FONT, 11), fg_color=C["accent"], hover_color=C["accent_h"], border_color=C["border"],
                        command=self._sync_gpu_slider).pack(anchor="w")
        self.ngl_lbl = self._slider_label(st.body, "Số layer trên GPU")
        self.ngl_var = ctk.IntVar(value=self.conf["gpu_layers"])
        self.ngl_slider = ctk.CTkSlider(st.body, from_=0, to=99, number_of_steps=99, variable=self.ngl_var,
                                        button_color=C["accent"], progress_color=C["accent"],
                                        command=lambda v: self._upd_lbl())
        self.ngl_slider.pack(fill="x")

        self.ctx_lbl = self._slider_label(st.body, "Độ dài ngữ cảnh (context)")
        self.ctx_var = ctk.StringVar(value=str(self.conf["ctx_size"]))
        ctk.CTkSegmentedButton(st.body, values=["4096", "8192", "16384", "32768"], variable=self.ctx_var,
                               font=(FONT, 10), selected_color=C["accent"], selected_hover_color=C["accent_h"],
                               unselected_color=C["card2"]).pack(fill="x")

        self.temp_lbl = self._slider_label(st.body, "Nhiệt độ (sáng tạo)")
        self.temp_var = ctk.DoubleVar(value=self.conf["temperature"])
        ctk.CTkSlider(st.body, from_=0, to=2, number_of_steps=40, variable=self.temp_var,
                      button_color=C["pink"], progress_color=C["pink"],
                      command=lambda v: self._upd_lbl()).pack(fill="x")

        self.max_lbl = self._slider_label(st.body, "Số token tối đa / câu trả lời")
        self.max_var = ctk.IntVar(value=self.conf["max_tokens"])
        ctk.CTkSlider(st.body, from_=0, to=8192, number_of_steps=64, variable=self.max_var,
                      button_color=C["cyan"], progress_color=C["cyan"],
                      command=lambda v: self._upd_lbl()).pack(fill="x")

        ctk.CTkLabel(st.body, text="System prompt", font=(FONT, 11), text_color=C["muted"],
                     anchor="w").pack(fill="x", pady=(10, 2))
        self.sys_box = ctk.CTkTextbox(st.body, height=90, font=(FONT, 11), fg_color=C["card2"],
                                      border_color=C["border"], border_width=1, wrap="word")
        self.sys_box.insert("1.0", self.conf["system_prompt"])
        self.sys_box.pack(fill="x")
        self._sync_gpu_slider()
        self._upd_lbl()

    def _icon_btn(self, master, text, cmd):
        return ctk.CTkButton(master, text=text, width=34, height=28, font=(FONT, 13), fg_color=C["card2"],
                             hover_color=C["border"], command=cmd)

    def _slider_label(self, master, title):
        f = ctk.CTkFrame(master, fg_color="transparent")
        f.pack(fill="x", pady=(10, 0))
        ctk.CTkLabel(f, text=title, font=(FONT, 11), text_color=C["muted"]).pack(side="left")
        v = ctk.CTkLabel(f, text="", font=(FONT, 11, "bold"), text_color=C["text"])
        v.pack(side="right")
        return v

    def _upd_lbl(self):
        self.ngl_lbl.configure(text="Auto" if self.gpu_auto_var.get() else str(int(self.ngl_var.get())))
        self.temp_lbl.configure(text=f"{self.temp_var.get():.2f}")
        m = int(self.max_var.get())
        self.max_lbl.configure(text="Không giới hạn" if m == 0 else str(m))
        self.ctx_lbl.configure(text="tokens")

    def _sync_gpu_slider(self):
        self.ngl_slider.configure(state="disabled" if self.gpu_auto_var.get() else "normal")
        self._upd_lbl()

    # ------------------------------------------------------------------ main area
    def _build_main(self):
        main = ctk.CTkFrame(self, fg_color=C["bg"], corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(1, weight=1)

        # header: title + resource monitor
        head = ctk.CTkFrame(main, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 6))
        head.grid_columnconfigure(0, weight=1)
        trow = ctk.CTkFrame(head, fg_color="transparent")
        trow.grid(row=0, column=0, sticky="ew")
        self.title_lbl = ctk.CTkLabel(trow, text="Chưa nạp model", font=(FONT, 18, "bold"),
                                      text_color=C["text"], anchor="w")
        self.title_lbl.pack(side="left")
        self.badge = ctk.CTkLabel(trow, text="  OFFLINE  ", font=(FONT, 10, "bold"), corner_radius=8,
                                  fg_color=C["card2"], text_color=C["muted"])
        self.badge.pack(side="left", padx=10)
        ctk.CTkButton(trow, text="＋ Cuộc trò chuyện mới", height=30, font=(FONT, 11), fg_color=C["card2"],
                      hover_color=C["border"], command=self.new_chat).pack(side="right")
        self.gpu_lbl = ctk.CTkLabel(trow, text=self.monitor.gpu_name, font=(FONT, 11), text_color=C["muted"])
        self.gpu_lbl.pack(side="right", padx=12)

        meters = ctk.CTkFrame(head, fg_color="transparent")
        meters.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        for i in range(5):
            meters.grid_columnconfigure(i, weight=1, uniform="m")
        self.m_cpu = Meter(meters, "CPU", C["cyan"])
        self.m_ram = Meter(meters, "RAM hệ thống", C["accent"])
        self.m_gpu = Meter(meters, "GPU", C["ok"])
        self.m_vram = Meter(meters, "VRAM", C["pink"])
        self.m_model = Meter(meters, "MODEL ĐANG CHIẾM", C["warn"])
        for i, m in enumerate((self.m_cpu, self.m_ram, self.m_gpu, self.m_vram, self.m_model)):
            m.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))

        # chat area
        self.chat = ctk.CTkScrollableFrame(main, fg_color=C["bg"], scrollbar_button_color=C["card2"],
                                           scrollbar_button_hover_color=C["border"])
        self.chat.grid(row=1, column=0, sticky="nsew", padx=12, pady=(6, 0))

        # composer
        comp = ctk.CTkFrame(main, fg_color=C["card"], corner_radius=18, border_width=1, border_color=C["border"])
        comp.grid(row=2, column=0, sticky="ew", padx=20, pady=(8, 16))
        # attachments live in their own full-width strip above the input row, shown only when
        # something is attached, so they never widen the button column or squeeze the textbox
        self.chips = TileFlow(comp)
        self.comp_row = ctk.CTkFrame(comp, fg_color="transparent")
        self.comp_row.pack(fill="x", padx=2, pady=(2, 0))
        self.comp_row.grid_columnconfigure(1, weight=1)
        row = self.comp_row

        left = ctk.CTkFrame(row, fg_color="transparent")
        left.grid(row=0, column=0, sticky="s", padx=(8, 4), pady=10)
        ctk.CTkButton(left, text="🖼", width=40, height=40, font=(FONT, 17), fg_color=C["card2"],
                      hover_color=C["border"], command=self.attach_images).pack(side="left", padx=2)
        ctk.CTkButton(left, text="📎", width=40, height=40, font=(FONT, 17), fg_color=C["card2"],
                      hover_color=C["border"], command=self.attach_files).pack(side="left", padx=2)

        self.input = ctk.CTkTextbox(row, height=70, font=(FONT, 13), fg_color=C["card"], border_width=0,
                                    wrap="word")
        self.input.grid(row=0, column=1, sticky="ew", pady=8)
        self.input.bind("<Return>", self._on_enter)
        self.input.bind("<Control-v>", self._on_paste)

        right = ctk.CTkFrame(row, fg_color="transparent")
        right.grid(row=0, column=2, sticky="s", padx=(4, 8), pady=10)
        self.stop_btn = ctk.CTkButton(right, text="■", width=44, height=44, font=(FONT, 15),
                                      fg_color=C["card2"], hover_color=C["err"], command=self.stop_gen)
        self.send_btn = ctk.CTkButton(right, text="➤", width=52, height=44, font=(FONT, 18, "bold"),
                                      fg_color=C["accent"], hover_color=C["accent_h"], corner_radius=14,
                                      command=self.send)
        self.send_btn.pack(side="left")
        hint = "Enter để gửi · Shift+Enter xuống dòng · Ctrl+V dán ảnh"
        if HAS_DND:
            hint += " · Kéo thả file vào cửa sổ"
        ctk.CTkLabel(comp, text=hint, font=(FONT, 10), text_color=C["dim"], anchor="w").pack(
            fill="x", padx=16, pady=(0, 8))

        if HAS_DND:
            try:
                self.drop_target_register(DND_FILES)
                self.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass

    # ------------------------------------------------------------------ chat helpers
    def _wheel(self, e):
        self.chat._parent_canvas.yview_scroll(int(-e.delta / 40), "units")

    def _add_bubble(self, role, attachments=None) -> Bubble:
        b = Bubble(self.chat, role, self._wheel, attachments)
        if role == "user":
            b.pack(fill="x", padx=(160, 14), pady=6, anchor="e")
        elif role == "assistant":
            b.pack(fill="x", padx=(14, 90), pady=6, anchor="w")
        else:
            b.pack(fill="x", padx=60, pady=6)
        self.after(80, self._scroll_bottom)
        return b

    def _scroll_bottom(self, force=True):
        try:
            cv = self.chat._parent_canvas
            self.chat.update_idletasks()
            cv.configure(scrollregion=cv.bbox("all"))
            if self.chat.winfo_reqheight() <= cv.winfo_height():
                cv.yview_moveto(0)
            elif force or cv.yview()[1] > 0.92:
                cv.yview_moveto(1.0)
        except Exception:
            pass

    def _welcome(self):
        b = self._add_bubble("assistant")
        msg = ("Xin chào! Mình là **Karen** ✦ — trợ lý AI chạy hoàn toàn trên máy bạn, không gửi dữ liệu ra ngoài.\n\n"
               "**Bắt đầu nhanh:**\n"
               "1. Bấm `Cài / Cập nhật` ở thẻ Engine để tải llama.cpp (chỉ một lần).\n"
               "2. Tải model mặc định ở thẻ **Tải model mặc định**, hoặc chép file `.gguf` vào thư mục `Models`.\n"
               "3. Chọn model → **Nạp model** và theo dõi % tiến trình, RAM, VRAM ở phía trên.\n"
               "4. Dùng 🖼 để gửi ảnh, 📎 để gửi bất kỳ file nào (txt, pdf, docx, xlsx, code…).")
        b.set_text(msg)
        b.finalize()

    def _sys_msg(self, text, color=None):
        lbl = ctk.CTkLabel(self.chat, text=text, font=(FONT, 11), text_color=color or C["muted"],
                           wraplength=900, justify="center")
        lbl.pack(pady=4)
        self.after(80, self._scroll_bottom)

    # ------------------------------------------------------------------ models
    def refresh_models(self):
        paths = cfg.scan_models()
        self.models = {}
        for p in paths:
            label = p.name if len(p.name) < 60 else p.name[:57] + "…"
            if label in self.models:
                label = f"{p.parent.name}/{label}"
            self.models[label] = p
        values = list(self.models) or ["(chưa có model)"]
        self.model_menu.configure(values=values)
        last = self.conf.get("last_model")
        sel = next((k for k, v in self.models.items() if str(v) == last), values[0])
        self.model_var.set(sel)
        self._on_model_selected()

    def _on_model_selected(self):
        p = self.models.get(self.model_var.get())
        if not p:
            self.model_info.configure(text=f"Chép file .gguf vào:\n{cfg.MODELS_DIR}")
            self.vision_chk.configure(state="disabled")
            return
        mm = cfg.find_mmproj(p)
        txt = f"Dung lượng: {cfg.human_size(p.stat().st_size)}"
        txt += f"\nVision: {mm.name}" if mm else "\nVision: không có mmproj trong thư mục"
        self.model_info.configure(text=txt)
        self.vision_chk.configure(state="normal" if mm else "disabled")

    def open_models_folder(self):
        cfg.ensure_dirs()
        os.startfile(cfg.MODELS_DIR) if os.name == "nt" else subprocess.Popen(["xdg-open", cfg.MODELS_DIR])

    def load_model(self):
        p = self.models.get(self.model_var.get())
        if not p:
            messagebox.showinfo("Karen LLM", "Chưa có model. Hãy tải model mặc định hoặc chép file .gguf vào thư mục Models.")
            return
        if find_server() is None:
            if messagebox.askyesno("Karen LLM", "Chưa có engine llama.cpp. Tải và cài ngay bây giờ?"):
                self.install_engine(then=self.load_model)
            return
        if self.generating:
            self.stop_gen()
        mm = cfg.find_mmproj(p) if self.vision_var.get() else None
        ngl = None if self.gpu_auto_var.get() else int(self.ngl_var.get())
        ctx = int(self.ctx_var.get())

        self.server.stop()
        time.sleep(0.3)
        snap = self.monitor.snapshot()
        self.baseline = {"vram": snap.get("vram_used", 0), "ram": snap["ram_used"]}
        self.model_size = p.stat().st_size + (mm.stat().st_size if mm else 0)
        self.loading = True
        self.load_started = time.time()
        self.conf["last_model"] = str(p)
        self.load_bar.set(0)
        self.load_pct.configure(text="0%")
        self.load_status.configure(text="● Đang nạp…", text_color=C["warn"])
        self.load_stage.configure(text="Khởi động llama-server")
        self.load_btn.configure(state="disabled")
        self.title_lbl.configure(text=p.stem)
        self.badge.configure(text="  ĐANG NẠP  ", fg_color="#3b3220", text_color=C["warn"])
        self._load_pct_val = 0.0

        self.server.start(
            p, mm, ctx, ngl,
            on_progress=lambda pct, stage: self.ui(self._on_load_progress, pct, stage),
            on_ready=lambda: self.ui(self._on_loaded, p, mm),
            on_error=lambda msg: self.ui(self._on_load_error, msg),
            low_ram=bool(self.lowram_var.get()),
        )

    def _on_load_progress(self, pct, stage):
        if not self.loading:
            return
        self._load_pct_val = max(self._load_pct_val, pct)
        self._show_load_pct(stage)

    def _show_load_pct(self, stage=None):
        v = self._load_pct_val
        self.load_bar.set(v / 100)
        self.load_pct.configure(text=f"{v:.0f}%")
        if stage:
            self.load_stage.configure(text=f"{stage} · {time.time() - self.load_started:.0f}s")

    def _on_loaded(self, p, mm):
        self.loading = False
        self._load_pct_val = 100
        self._show_load_pct("Hoàn tất")
        secs = time.time() - self.load_started
        self.load_status.configure(text="● Sẵn sàng", text_color=C["ok"])
        self.load_stage.configure(text=f"Nạp xong trong {secs:.1f}s" + (" · có vision" if mm else ""))
        self.load_btn.configure(state="normal", text="⟳  Nạp lại")
        self.badge.configure(text="  ONLINE  ", fg_color="#163a2c", text_color=C["ok"])
        self._sys_msg(f"✅ Đã nạp {p.name} trong {secs:.1f}s" + (" (hỗ trợ ảnh)" if mm else ""), C["ok"])
        cfg.save(self._collect_conf())

    def _on_load_error(self, msg):
        self.loading = False
        self.load_status.configure(text="● Lỗi", text_color=C["err"])
        self.load_stage.configure(text="Không nạp được model")
        self.load_btn.configure(state="normal")
        self.badge.configure(text="  LỖI  ", fg_color="#3a1a20", text_color=C["err"])
        messagebox.showerror("Karen LLM", msg[-2500:])

    def unload_model(self):
        self.stop_gen()
        self.server.stop()
        self.loading = False
        self.load_bar.set(0)
        self.load_pct.configure(text="0%")
        self.load_status.configure(text="● Chưa nạp model", text_color=C["muted"])
        self.load_stage.configure(text="Đã giải phóng RAM/VRAM")
        self.load_btn.configure(state="normal", text="▶  Nạp model")
        self.title_lbl.configure(text="Chưa nạp model")
        self.badge.configure(text="  OFFLINE  ", fg_color=C["card2"], text_color=C["muted"])

    # ------------------------------------------------------------------ monitor
    def _monitor_loop(self):
        while True:
            try:
                snap = self.monitor.snapshot(self.server.pid)
                self.ui(self._update_meters, snap)
            except Exception:
                pass
            time.sleep(1.0)

    def _update_meters(self, s):
        gb = cfg.human_size
        self.m_cpu.set(s["cpu"] / 100, f"{s['cpu']:.0f}%", f"{os.cpu_count()} luồng")
        self.m_ram.set(s["ram_used"] / s["ram_total"], f"{s['ram_pct']:.0f}%",
                       f"{gb(s['ram_used'])} / {gb(s['ram_total'])}")
        if s.get("gpu_ok"):
            temp = f" · {s['gpu_temp']}°C" if s.get("gpu_temp") is not None else ""
            self.m_gpu.set(s["gpu_util"] / 100, f"{s['gpu_util']}%", f"Tải xử lý{temp}")
            self.m_vram.set(s["vram_used"] / s["vram_total"], f"{s['vram_used'] / s['vram_total'] * 100:.0f}%",
                            f"{gb(s['vram_used'])} / {gb(s['vram_total'])}")
        else:
            self.m_gpu.set(0, "N/A", "Không có GPU NVIDIA")
            self.m_vram.set(0, "N/A", "")

        if self.server.running():
            rss = s["proc_rss"]
            vram = s["proc_vram"]
            if vram is None and s.get("gpu_ok"):
                vram = max(0, s["vram_used"] - self.baseline.get("vram", s["vram_used"]))
            vram = vram or 0
            total = rss + vram
            frac = total / self.model_size if self.model_size else 0
            self.m_model.set(min(1, frac), gb(total), f"RAM {gb(rss)} · VRAM {gb(vram)}")
            # during tensor loading: % = VRAM filled / VRAM llama.cpp announced (or RAM / file size)
            # loading %: bytes of the model already read from disk (or resident, with mmap)
            if self.loading and self.model_size:
                stage = self.load_stage.cget("text").split(" · ")[0] or "Đang nạp"
                loaded = s["proc_read"] if getattr(self.server, "low_ram", False) else rss
                frac = max(0.0, min(1.0, loaded / self.model_size))
                if self._load_pct_val < 88 and loaded > 50e6:
                    self._load_pct_val = max(self._load_pct_val, 5 + 83 * frac)
                    stage = f"Đọc model: {gb(min(loaded, self.model_size))} / {gb(self.model_size)}"
                self._show_load_pct(stage)
        else:
            self.m_model.set(0, "0 B", "Chưa nạp model")

    # ------------------------------------------------------------------ engine
    def update_engine_status(self):
        exe = find_server()
        if exe:
            self.eng_status.configure(text=f"✅ Đã cài: {installed_version() or exe.parent.name}",
                                      text_color=C["ok"])
        else:
            self.eng_status.configure(text="⚠ Chưa cài. Cần tải llama.cpp (~250–800 MB) một lần.",
                                      text_color=C["warn"])

    def install_engine(self, then=None):
        if getattr(self, "_eng_busy", False):
            return
        if self.server.running():
            if not messagebox.askyesno("Karen LLM", "Cần dừng model đang chạy để cập nhật engine. Tiếp tục?"):
                return
            self.unload_model()
        self._eng_busy = True
        self.eng_btn.configure(state="disabled", text="Đang cài…")
        self.eng_cancel.clear()
        variant = self.variant_var.get()

        def prog(d, t, sp):
            self.ui(self.eng_bar.set, d / t if t else 0)
            self.ui(self.eng_status.configure,
                    text=f"Đang tải {cfg.human_size(d)} / {cfg.human_size(t)} · {cfg.human_size(sp)}/s",
                    text_color=C["muted"])

        def work():
            try:
                tag = install_engine(variant, progress=prog, cancel=self.eng_cancel,
                                     log=lambda m: self.ui(self.eng_status.configure, text=m))
                self.ui(self._sys_msg, f"⚙ Đã cài llama.cpp {tag} ({variant})", C["ok"])
                if then:
                    self.ui(then)
            except Exception as e:
                self.ui(messagebox.showerror, "Karen LLM", f"Cài engine thất bại:\n{e}")
            finally:
                self._eng_busy = False
                self.ui(self.eng_btn.configure, state="normal", text="Cài / Cập nhật")
                self.ui(self.update_engine_status)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ download
    def _fetch_repo_files(self):
        try:
            files = list_repo_files(cfg.DEFAULT_REPO)
            if files:
                self.repo_files = files
                self.ui(self._fill_quants)
        except Exception:
            pass

    def _fill_quants(self):
        vram = self.monitor.vram_total
        labels = {}
        rec = None
        models = {k: v for k, v in self.repo_files.items() if not cfg.is_aux_gguf(k)}
        for name, size in sorted(models.items(), key=lambda kv: -kv[1]):
            q = re.sub(r"\.gguf$", "", name).split("-")[-1]
            # leave ~3 GB for KV cache, mmproj, CUDA buffers and the desktop
            fit = vram and size * 0.92 + 3.0e9 < vram
            lab = f"{q} · {cfg.human_size(size)}" + ("  ✓ vừa VRAM" if fit else "")
            labels[lab] = name
            if fit and rec is None:
                rec = lab
        self.quant_map = labels
        vals = list(labels) or [""]
        self.quant_menu.configure(values=vals)
        saved = next((k for k, v in labels.items() if v == self.conf.get("download_quant")), None)
        self.quant_var.set(saved or rec or (vals[-1] if vals else ""))
        if not self.dl_status.cget("text"):
            self.dl_status.configure(text=f"Lưu vào: Models/{cfg.DEFAULT_REPO.split('/')[-1][:28]}…")

    def download_model(self):
        if getattr(self, "_dl_busy", False):
            return
        name = self.quant_map.get(self.quant_var.get())
        if not name:
            return
        files = [name]
        if self.mmproj_dl_var.get():
            files += [k for k in self.repo_files if "mmproj" in k.lower()][:1]
        dest_dir = cfg.MODELS_DIR / cfg.DEFAULT_REPO.split("/")[-1]
        total = sum(self.repo_files.get(f, 0) for f in files) or 1
        free = __import__("shutil").disk_usage(cfg.MODELS_DIR).free
        if free < total * 1.02:
            messagebox.showerror("Karen LLM", f"Không đủ dung lượng ổ đĩa: cần {cfg.human_size(total)}, "
                                              f"còn {cfg.human_size(free)}.")
            return
        self._dl_busy = True
        self.conf["download_quant"] = name
        self.dl_cancel.clear()
        self.dl_btn.configure(state="disabled", text="Đang tải…")

        def work():
            base = 0
            try:
                for f in files:
                    size = self.repo_files.get(f, 0)

                    def prog(d, t, sp, b=base, fname=f):
                        done = b + d
                        eta = (total - done) / sp if sp > 0 else 0
                        eta_s = f" · còn {int(eta // 60)}p{int(eta % 60):02d}s" if sp > 0 else ""
                        self.ui(self.dl_bar.set, done / total)
                        self.ui(self.dl_status.configure,
                                text=f"{done / total * 100:.1f}% · {cfg.human_size(done)} / {cfg.human_size(total)}"
                                     f"\n{cfg.human_size(sp)}/s{eta_s}\n{fname[:44]}")

                    download_file(hf_url(cfg.DEFAULT_REPO, f), dest_dir / f, progress=prog,
                                  cancel=self.dl_cancel, expected_size=size)
                    base += size
                self.ui(self.dl_status.configure, text="✅ Tải xong! Model đã có trong danh sách.")
                self.ui(self._after_download, dest_dir / name)
            except DownloadCancelled:
                self.ui(self.dl_status.configure, text="⏸ Đã dừng. Bấm Tải về để tiếp tục (hỗ trợ tải tiếp).")
            except Exception as e:
                self.ui(self.dl_status.configure, text=f"❌ Lỗi: {e}")
            finally:
                self._dl_busy = False
                self.ui(self.dl_btn.configure, state="normal", text="⬇  Tải về")

        threading.Thread(target=work, daemon=True).start()

    def _after_download(self, path):
        self.conf["last_model"] = str(path)
        self.refresh_models()
        self._sys_msg(f"⬇ Đã tải {path.name}. Bấm “Nạp model” để bắt đầu.", C["cyan"])

    # ------------------------------------------------------------------ attachments
    def attach_images(self):
        paths = filedialog.askopenfilenames(title="Chọn ảnh", filetypes=[
            ("Ảnh", " ".join(f"*{e}" for e in sorted(IMAGE_EXTS))), ("Tất cả", "*.*")])
        self._add_attachments(paths)

    def attach_files(self):
        paths = filedialog.askopenfilenames(title="Chọn file", filetypes=[
            ("Tất cả file", "*.*"), ("Văn bản / tài liệu", "*.txt *.md *.pdf *.docx *.xlsx *.csv *.json *.pptx"),
            ("Mã nguồn", "*.py *.js *.ts *.cs *.cpp *.c *.h *.java *.html *.css *.go *.rs *.php")])
        self._add_attachments(paths)

    def _on_drop(self, e):
        self._add_attachments(self.tk.splitlist(e.data))

    def _on_paste(self, e):
        try:
            from PIL import ImageGrab
            img = ImageGrab.grabclipboard()
        except Exception:
            img = None
        if img is None:
            return None
        if isinstance(img, list):
            self._add_attachments(img)
            return "break"
        tmp = cfg.APP_DIR / "temp"
        tmp.mkdir(exist_ok=True)
        f = tmp / f"clipboard_{int(time.time())}.png"
        img.save(f)
        self._add_attachments([str(f)])
        return "break"

    def _add_attachments(self, paths):
        for p in paths or []:
            try:
                a = load_attachment(p)
            except Exception as e:
                messagebox.showerror("Karen LLM", f"Không đọc được {p}:\n{e}")
                continue
            self.pending.append(a)
        self._render_chips()

    def _render_chips(self):
        self.chips.set_tiles([AttachTile(self.chips, a, C["card2"], on_remove=lambda i=i: self._remove_chip(i))
                              for i, a in enumerate(self.pending)])
        if self.pending:
            if not self.chips.winfo_manager():
                self.chips.pack(fill="x", padx=(14, 8), pady=(12, 0), before=self.comp_row)
        else:
            self.chips.pack_forget()

    def _remove_chip(self, i):
        if 0 <= i < len(self.pending):
            self.pending.pop(i)
        self._render_chips()

    # ------------------------------------------------------------------ chat
    def _on_enter(self, e):
        if e.state & 0x1:  # shift
            return None
        self.send()
        return "break"

    def new_chat(self):
        self.stop_gen()
        self.history.clear()
        self._last_dropped = 0
        for w in self.chat.winfo_children():
            w.destroy()
        self._sys_msg("— Cuộc trò chuyện mới —")

    def send(self):
        if self.generating:
            return
        text = self.input.get("1.0", "end").strip()
        if not text and not self.pending:
            return
        if not self.server.ready:
            messagebox.showinfo("Karen LLM", "Hãy nạp model trước khi chat (nút ▶ Nạp model).")
            return
        atts = list(self.pending)
        self.pending.clear()
        self._render_chips()
        self.input.delete("1.0", "end")

        images = [a for a in atts if a["kind"] == "image"]
        docs = [a for a in atts if a["kind"] == "text"]
        body = text
        for d in docs:
            body += f"\n\n[Tệp đính kèm: {d['name']}]\n```\n{d['text']}\n```"
        if images and not self.server.vision:
            body += "\n\n(Lưu ý: người dùng gửi kèm ảnh nhưng model hiện không bật chế độ đọc ảnh.)"
            self._sys_msg("⚠ Model chưa bật vision (mmproj) nên không đọc được ảnh. Hãy tải mmproj và bật "
                          "“Bật đọc ảnh” rồi nạp lại.", C["warn"])
        if images and self.server.vision:
            content = [{"type": "text", "text": body or "Hãy mô tả hình ảnh này."}]
            content += [{"type": "image_url", "image_url": {"url": a["data"]}} for a in images]
        else:
            content = body
        self.history.append({"role": "user", "content": content})

        ub = self._add_bubble("user", atts)
        ub.set_text(text or "(gửi tệp đính kèm)")
        self._start_generation()

    def _start_generation(self):
        bubble = self._add_bubble("assistant")
        sys_prompt = self.sys_box.get("1.0", "end").strip()
        self.gen_cancel.clear()
        self.generating = True
        self.send_btn.pack_forget()
        self.stop_btn.pack(side="left")
        temp, max_t = float(self.temp_var.get()), int(self.max_var.get())

        def work():
            t0 = time.time()
            stats, usage, finish, answer, n_chunks = None, None, None, [], 0
            try:
                msgs, reserve = self._fit_context(sys_prompt, max_t)
                for kind, val in self.server.chat_stream(msgs, temp, max_t or reserve, self.gen_cancel):
                    if kind == "stats":
                        stats = val
                        continue
                    if kind == "usage":
                        usage = val
                        continue
                    if kind == "finish":
                        finish = val
                        continue
                    if kind == "content":
                        answer.append(val)
                    n_chunks += 1
                    self.ui(bubble.append, kind, val)
                    if n_chunks % 8 == 0:
                        self.ui(self._scroll_bottom, False)
            except Exception as e:
                if not self.gen_cancel.is_set():
                    self.ui(bubble.append, "content", f"\n\n⚠ {e}")
            dt = time.time() - t0
            if stats:
                info = (f"⚡ {stats.get('predicted_per_second', 0):.1f} token/s · {stats.get('predicted_n', 0)} token "
                        f"· prompt {stats.get('prompt_n', 0)} token · {dt:.1f}s")
            else:
                info = f"{dt:.1f}s"
            if usage and usage.get("total_tokens"):
                info += f" · ngữ cảnh {usage['total_tokens']}/{self.server.n_ctx}"
            if self.gen_cancel.is_set():
                info += " · đã dừng"
            elif finish == "length":
                note = ("\n\n⚠ Câu trả lời bị cắt vì chạm giới hạn độ dài. Hãy gõ “tiếp tục”, tăng “Số token tối đa” "
                        "hoặc tăng độ dài ngữ cảnh (context) rồi nạp lại model.")
                answer.append(note)
                self.ui(bubble.append, "content", note)
            self.ui(self._finish_generation, bubble, "".join(answer), info)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ context window
    def _msg_tokens(self, m) -> int:
        if "_tok" not in m:
            c = m["content"]
            if isinstance(c, list):
                n = sum(self.server.count_tokens(p["text"]) if p.get("type") == "text" else 1024 for p in c)
            else:
                n = self.server.count_tokens(c)
            m["_tok"] = n + 8  # role / template overhead
        return m["_tok"]

    def _fit_context(self, sys_prompt, max_t):
        """Pick the newest messages that fit into the context, leaving room for the answer
        (and the model's thinking). Older messages stay on screen but are not sent."""
        n_ctx = self.server.n_ctx or int(self.ctx_var.get())
        reserve = max_t if max_t > 0 else max(1536, int(n_ctx * 0.35))
        sys_tok = self.server.count_tokens(sys_prompt) + 8 if sys_prompt else 0
        budget = n_ctx - reserve - sys_tok - 64
        hist = list(self.history)
        total = sum(self._msg_tokens(m) for m in hist)
        dropped = 0
        while len(hist) > 1 and (total > budget or hist[0]["role"] != "user"):
            total -= self._msg_tokens(hist.pop(0))
            dropped += 1
        if total > budget:  # the last message alone is too long
            self.ui(self._sys_msg, f"⚠ Tin nhắn/tệp đính kèm dài ~{total} token, vượt ngữ cảnh {n_ctx}. "
                                   "Hãy tăng context (16384/32768) rồi nạp lại model.", C["warn"])
        elif dropped and dropped != getattr(self, "_last_dropped", 0):
            self.ui(self._sys_msg, f"🧹 Ngữ cảnh gần đầy: {dropped} tin nhắn cũ nhất không còn được gửi cho model "
                                   f"(vẫn hiển thị ở đây). Bấm “Cuộc trò chuyện mới” để bắt đầu lại.", C["muted"])
        self._last_dropped = dropped
        msgs = [{"role": "system", "content": sys_prompt}] if sys_prompt else []
        msgs += [{k: v for k, v in m.items() if k != "_tok"} for m in hist]
        # whatever is left of the context is the room for the reply (incl. thinking)
        return msgs, max(256, n_ctx - sys_tok - total - 64)

    def _finish_generation(self, bubble, answer, info):
        self.generating = False
        bubble.finalize(info)
        if answer:
            self.history.append({"role": "assistant", "content": answer})
        self.stop_btn.pack_forget()
        self.send_btn.pack(side="left")
        self.after(80, lambda: self._scroll_bottom(False))

    def stop_gen(self):
        if self.generating:
            self.gen_cancel.set()

    # ------------------------------------------------------------------ lifecycle
    def _collect_conf(self):
        self.conf.update(
            ctx_size=int(self.ctx_var.get()), temperature=round(float(self.temp_var.get()), 2),
            max_tokens=int(self.max_var.get()), gpu_auto=bool(self.gpu_auto_var.get()),
            gpu_layers=int(self.ngl_var.get()), use_vision=bool(self.vision_var.get()),
            low_ram=bool(self.lowram_var.get()),
            system_prompt=self.sys_box.get("1.0", "end").strip(), download_mmproj=bool(self.mmproj_dl_var.get()),
            auto_update=bool(self.auto_upd_var.get()),
        )
        return self.conf

    # ------------------------------------------------------------------ self-update
    def check_update(self, silent=True):
        if self.updating:
            return
        self.upd_btn.configure(state="disabled", text="Đang kiểm tra…")

        def work():
            try:
                info = updater.check_latest()
                err = None
            except Exception as e:
                info, err = None, e
            self.ui(self._on_update_checked, info, err, silent)
        threading.Thread(target=work, daemon=True).start()

    def _on_update_checked(self, info, err, silent):
        self.upd_btn.configure(state="normal", text="⟳ Kiểm tra cập nhật")
        if err is not None:
            if not silent:
                messagebox.showerror("Karen LLM", f"Không kiểm tra được cập nhật:\n{err}")
            return
        if not info or not updater.is_newer(info["version"]):
            self.upd_lbl.configure(text=f"Phiên bản {__version__} · mới nhất", text_color=C["muted"])
            if not silent:
                messagebox.showinfo("Karen LLM", f"Bạn đang dùng bản mới nhất ({__version__}).")
            return
        self.upd_lbl.configure(text=f"Có bản mới {info['version']}", text_color=C["ok"])
        self.upd_btn.configure(text="⬆ Cập nhật", fg_color=C["accent"], hover_color=C["accent_h"],
                               command=lambda: self._ask_update(info))
        self._ask_update(info)

    def _ask_update(self, info):
        notes = info["notes"]
        if len(notes) > 900:
            notes = notes[:900] + "…"
        msg = (f"Đã có Karen LLM {info['version']} (bạn đang dùng {__version__}).\n\n"
               + (f"{notes}\n\n" if notes else "")
               + "Cập nhật ngay? Model, engine và cài đặt của bạn được giữ nguyên; app sẽ tự khởi động lại.")
        if not messagebox.askyesno("Có bản cập nhật", msg):
            return
        if self.generating or self.loading:
            messagebox.showinfo("Karen LLM", "Hãy đợi Karen trả lời / nạp model xong rồi cập nhật.")
            return
        self.updating = True
        self.upd_btn.configure(state="disabled", text="Đang cập nhật…")
        self.upd_bar.grid(row=1, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 8))

        def prog(done, total):
            if total:
                self.ui(self.upd_bar.set, done / total)

        def work():
            try:
                updater.apply_update(info, prog, log=lambda s: self.ui(self.upd_lbl.configure, text=s))
                self.ui(self._finish_update, info, None)
            except Exception as e:
                self.ui(self._finish_update, info, e)
        threading.Thread(target=work, daemon=True).start()

    def _finish_update(self, info, err):
        self.updating = False
        self.upd_bar.grid_forget()
        if err is not None:
            self.upd_btn.configure(state="normal", text="⬆ Thử lại")
            self.upd_lbl.configure(text="Cập nhật thất bại", text_color=C["err"])
            messagebox.showerror("Karen LLM", f"Cập nhật thất bại:\n{err}")
            return
        messagebox.showinfo("Karen LLM", f"Đã cập nhật lên {info['version']}. Karen LLM sẽ khởi động lại.")
        self.on_close(restart=True)

    def on_close(self, restart=False):
        cfg.save(self._collect_conf())
        self.gen_cancel.set()
        self.dl_cancel.set()
        self.eng_cancel.set()
        self.server.stop()
        if restart:
            updater.restart()
        self.destroy()


if HAS_DND:
    class MainApp(KarenApp, TkinterDnD.DnDWrapper):  # adds drag & drop support
        pass
else:
    MainApp = KarenApp


if __name__ == "__main__":
    MainApp().mainloop()
