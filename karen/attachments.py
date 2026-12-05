"""Turn any file into something the model can read (text, or an image data-URL)."""
import base64
import csv
import io
import mimetypes
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
MAX_TEXT_CHARS = 120_000


def _read_pdf(p: Path) -> str:
    from pypdf import PdfReader
    r = PdfReader(str(p))
    return "\n\n".join(f"--- Trang {i + 1} ---\n{(pg.extract_text() or '').strip()}" for i, pg in enumerate(r.pages))


def _read_docx(p: Path) -> str:
    import docx
    d = docx.Document(str(p))
    parts = [para.text for para in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text for c in row.cells))
    return "\n".join(parts)


def _read_xlsx(p: Path) -> str:
    import openpyxl
    wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        out.append(f"### Sheet: {ws.title}")
        for row in ws.iter_rows(values_only=True):
            if any(v is not None for v in row):
                out.append(",".join("" if v is None else str(v) for v in row))
    return "\n".join(out)


def _read_pptx(p: Path) -> str:
    from pptx import Presentation
    prs = Presentation(str(p))
    out = []
    for i, slide in enumerate(prs.slides, 1):
        out.append(f"--- Slide {i} ---")
        for sh in slide.shapes:
            if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip():
                out.append(sh.text_frame.text)
    return "\n".join(out)


def _decode_text(b: bytes) -> str | None:
    if b"\x00" in b[:4096]:
        return None
    for enc in ("utf-8-sig", "utf-16", "cp1258", "cp1252", "latin-1"):
        try:
            s = b.decode(enc)
            if enc == "utf-16" and not (b[:2] in (b"\xff\xfe", b"\xfe\xff")):
                continue
            return s
        except Exception:
            continue
    return None


def image_to_data_url(p: Path, max_side: int = 1536) -> str:
    from PIL import Image
    img = Image.open(p)
    img.load()
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def load_attachment(path: str) -> dict:
    """Returns {'kind': 'image'|'text', 'name', 'size', 'data'|'text', 'note'}."""
    p = Path(path)
    size = p.stat().st_size
    ext = p.suffix.lower()
    info = {"name": p.name, "size": size, "path": str(p)}

    if ext in IMAGE_EXTS:
        return {**info, "kind": "image", "data": image_to_data_url(p)}

    text, note = None, ""
    try:
        if ext == ".pdf":
            text = _read_pdf(p)
        elif ext == ".docx":
            text = _read_docx(p)
        elif ext in (".xlsx", ".xlsm"):
            text = _read_xlsx(p)
        elif ext == ".pptx":
            text = _read_pptx(p)
        elif ext == ".csv":
            raw = _decode_text(p.read_bytes()) or ""
            text = "\n".join(",".join(r) for r in csv.reader(io.StringIO(raw)))
        else:
            text = _decode_text(p.read_bytes())
    except Exception as e:
        note = f"(không đọc được nội dung: {e})"

    if text is None:
        mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        text = f"[Tệp nhị phân: {p.name}, loại {mime}, {size} bytes — không thể trích xuất văn bản] {note}"
    elif len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + f"\n\n...[đã cắt bớt, tổng {len(text)} ký tự]"
    return {**info, "kind": "text", "text": text}
