"""Importazione di PDF, PPTX e immagini: l'originale resta in locale, il testo viene estratto per il contesto degli appunti."""
from __future__ import annotations

import io
import shutil
import uuid
from pathlib import Path

from PIL import Image

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
MAX_TEXT = 200_000


class UnsupportedFile(ValueError):
    pass


def extract_pdf(path: Path) -> tuple[str, int]:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(path))
    parts = []
    try:
        for i in range(len(pdf)):
            page = pdf[i]
            text = page.get_textpage().get_text_range().strip()
            if text:
                parts.append(f"[page {i + 1}]\n{text}")
        return "\n\n".join(parts)[:MAX_TEXT], len(pdf)
    finally:
        pdf.close()


def extract_pptx(path: Path) -> tuple[str, int]:
    from pptx import Presentation
    prs = Presentation(str(path))
    parts = []
    for i, slide in enumerate(prs.slides, 1):
        lines = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                lines += [p.text.strip() for p in shape.text_frame.paragraphs if p.text.strip()]
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    lines.append(" | ".join(c.text.strip() for c in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            note = slide.notes_slide.notes_text_frame.text.strip()
            if note:
                lines.append(f"(speaker notes) {note}")
        if lines:
            parts.append(f"[slide {i}]\n" + "\n".join(lines))
    return "\n\n".join(parts)[:MAX_TEXT], len(prs.slides)


def prepare_image(data: bytes, max_side: int = 1600) -> bytes:
    """Riduce e normalizza in JPEG per l'invio ai modelli (originale intatto su disco)."""
    img = Image.open(io.BytesIO(data))
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def import_material(db, root: Path, course_id: int, src: str, session_id: str | None = None) -> int:
    """Copia l'originale sotto data/courses/<id>/materials e registra il materiale. Ritorna l'id."""
    p = Path(src)
    if not p.is_file():
        raise FileNotFoundError(src)
    ext = p.suffix.lower()
    kind = "pdf" if ext == ".pdf" else "pptx" if ext == ".pptx" else "image" if ext in IMAGE_EXT else None
    if kind is None:
        raise UnsupportedFile(f"Unsupported file type: {ext or 'unknown'}")
    dest_dir = Path(root) / "courses" / str(course_id) / "materials"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{uuid.uuid4().hex[:8]}_{p.name}"
    shutil.copy2(p, dest)
    text, pages = "", None
    if kind == "pdf":
        text, pages = extract_pdf(dest)
    elif kind == "pptx":
        text, pages = extract_pptx(dest)
    else:
        Image.open(dest).verify()
    return db.execute("INSERT INTO materials(course_id,session_id,kind,name,path,text,pages) VALUES(?,?,?,?,?,?,?)",
                      (course_id, session_id, kind, p.name, str(dest), text, pages))
