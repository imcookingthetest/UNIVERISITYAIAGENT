"""PNG statici di grafici e diagrammi per l'esportazione (Fase 3). Disegna con Pillow gli stessi dati degli SVG di
`richnotes.svg_graph` / `svg_diagram` (stesse dimensioni, stessi colori): nessuna rete, nessun browser, nessun modello.
L'SVG resta il formato principale (vettoriale); il PNG serve agli editor e ai programmi che non mostrano gli SVG."""
from __future__ import annotations

import html
import io
import math
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .richnotes import _PALETTE, _fmt, _nice_ticks, graph_bounds

SCALE = 2          # 2x: nitido anche su schermi ad alta densità
_FONTS = ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf")
_BOLD = ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf")


@lru_cache(maxsize=16)
def _font(size: int, bold: bool = False):
    for name in (_BOLD if bold else _FONTS):
        try:
            return ImageFont.truetype(name, size * SCALE)
        except OSError:
            continue
    return ImageFont.load_default(size * SCALE)


def _txt(s) -> str:
    return html.unescape(str(s))


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def png_graph(g: dict) -> bytes:
    W, H, L, R, T, B = 640, 380, 58, 18, 40, 52
    S = SCALE
    x0, x1, y0, y1 = graph_bounds(g)
    px = lambda x: (L + (x - x0) / (x1 - x0) * (W - L - R)) * S
    py = lambda y: (H - B - (y - y0) / (y1 - y0) * (H - T - B)) * S
    im = Image.new("RGB", (W * S, H * S), "white")
    d = ImageDraw.Draw(im)
    f, fb, fs = _font(12), _font(14, True), _font(11)
    for t in _nice_ticks(x0, x1):
        d.line([(px(t), T * S), (px(t), (H - B) * S)], fill="#e5e7eb", width=S)
        d.text((px(t), (H - B + 16) * S), _fmt(t), font=f, fill="#374151", anchor="ms")
    for t in _nice_ticks(y0, y1):
        d.line([(L * S, py(t)), ((W - R) * S, py(t))], fill="#e5e7eb", width=S)
        d.text(((L - 6) * S, py(t) + 4 * S), _fmt(t), font=f, fill="#374151", anchor="rs")
    d.rectangle([L * S, T * S, (W - R) * S, (H - B) * S], outline="#9ca3af", width=S)
    for k, s in enumerate(g["series"]):
        col = _PALETTE[k % len(_PALETTE)]
        if s.get("style") == "scatter":
            for x, y in s["points"]:
                if y is not None:
                    d.ellipse([px(x) - 3 * S, py(y) - 3 * S, px(x) + 3 * S, py(y) + 3 * S], fill=col)
            continue
        run: list[tuple[float, float]] = []
        for x, y in s["points"] + [[0, None]]:        # sentinella: chiude l'ultimo tratto
            if y is None:
                if len(run) > 1:
                    d.line(run, fill=col, width=2 * S, joint="curve")
                run = []
            else:
                run.append((px(x), py(y)))
    if g.get("title"):
        d.text((L * S, 22 * S), _txt(g["title"]), font=fb, fill="#111827", anchor="ls")
    if g.get("x_label"):
        d.text(((L + W - R) / 2 * S, (H - 10) * S), _txt(g["x_label"]), font=f, fill="#374151", anchor="ms")
    if g.get("y_label"):
        label = _txt(g["y_label"])
        box = f.getbbox(label)
        tmp = Image.new("RGBA", (box[2] + 8, box[3] + 8), (255, 255, 255, 0))
        ImageDraw.Draw(tmp).text((4, 4), label, font=f, fill="#374151")
        tmp = tmp.rotate(90, expand=True)
        im.paste(tmp, (int(8 * S), int((T + H - B) / 2 * S - tmp.height / 2)), tmp)
    for k, s in enumerate(g["series"]):
        if s.get("label"):
            col = _PALETTE[k % len(_PALETTE)]
            y = (T + 16 + 16 * k) * S
            d.text(((W - R - 30) * S, y), _txt(s["label"]), font=f, fill=col, anchor="rs")
            d.line([((W - R - 26) * S, y - 4 * S), ((W - R - 6) * S, y - 4 * S)], fill=col, width=2 * S)
    if g.get("basis", "illustrative") == "illustrative":
        d.text(((W - R) * S, 22 * S), "Illustrative – not lecture data", font=fs, fill="#b45309", anchor="rs")
    return _png(im)


def png_diagram(dg: dict) -> bytes:
    lay = dg["layout"]
    S = SCALE
    W, H = lay["width"], lay["height"]
    im = Image.new("RGB", (int(W * S), int(H * S)), "white")
    d = ImageDraw.Draw(im)
    f, fs = _font(12), _font(11)
    for e in lay["edges"]:
        a, b = (e["x1"] * S, e["y1"] * S), (e["x2"] * S, e["y2"] * S)
        d.line([a, b], fill="#4b5563", width=int(1.5 * S))
        ang = math.atan2(b[1] - a[1], b[0] - a[0])
        L2 = 8 * S
        tip = b
        p1 = (tip[0] - L2 * math.cos(ang - 0.45), tip[1] - L2 * math.sin(ang - 0.45))
        p2 = (tip[0] - L2 * math.cos(ang + 0.45), tip[1] - L2 * math.sin(ang + 0.45))
        d.polygon([tip, p1, p2], fill="#4b5563")
        if e.get("label"):
            d.text((e["lx"] * S, e["ly"] * S), _txt(e["label"]), font=fs, fill="#374151", anchor="ms")
    for n in lay["nodes"]:
        d.rounded_rectangle([n["x"] * S, n["y"] * S, (n["x"] + n["w"]) * S, (n["y"] + n["h"]) * S], radius=8 * S, fill="#eff6ff", outline="#2563eb", width=S)
        for k, line in enumerate(n["lines"]):
            d.text(((n["x"] + n["w"] / 2) * S, (n["y"] + 22 + 17 * k) * S), _txt(line), font=f, fill="#111827", anchor="ms")
    return _png(im)
