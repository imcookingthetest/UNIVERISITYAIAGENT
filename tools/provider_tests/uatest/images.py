"""Immagini di prova generate localmente, con il contenuto atteso per il punteggio."""
from __future__ import annotations

import io
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .core import ROOT, TESTDATA, register_file

FALLBACK = "seguisym.ttf"
W, H = 2048, 1536
SIZES = (1024, 1600, 2048)
OUT = TESTDATA / "images" / "synthetic"


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)


_CMAPS: dict[str, set[int]] = {}


def supports(face: str, char: str) -> bool:
    if face not in _CMAPS:
        _CMAPS[face] = set(TTFont(f"C:/Windows/Fonts/{face}", fontNumber=0).getBestCmap())
    return ord(char) in _CMAPS[face]


def write_line(draw: ImageDraw.ImageDraw, xy, text: str, face: str, size: int, color) -> None:
    """Scrive una riga usando un font di riserva per i simboli che quello scelto non ha."""
    x, y = xy
    primary = font(face, size)
    baseline = y + primary.getmetrics()[0]
    for char in text:
        name = face if supports(face, char) else FALLBACK
        if not supports(name, char):
            raise ValueError(f"nessun font disponibile per il simbolo U+{ord(char):04X}")
        used = font(name, size)
        draw.text((x, baseline), char, font=used, fill=color, anchor="ls")
        x += draw.textlength(char, font=used)


def formula(tex: str, size: int, color: str = "black") -> Image.Image:
    fig = plt.figure(figsize=(0.1, 0.1), dpi=100)
    fig.text(0, 0, f"${tex}$", fontsize=size, color=color)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", pad_inches=0.05, transparent=True)
    plt.close(fig)
    return Image.open(buf).convert("RGBA")


def page(background, items) -> Image.Image:
    img = Image.new("RGB", (W, H), background)
    draw = ImageDraw.Draw(img)
    for item in items:
        if item[0] == "text":
            _, xy, text, face, size, color = item
            for n, line in enumerate(text.split("\n")):
                write_line(draw, (xy[0], xy[1] + n * size * 4 // 3), line, face, size, color)
        else:
            _, xy, tex, size, color = item
            f = formula(tex, size, color)
            img.paste(f, xy, f)
    return img


def slide_calculus() -> Image.Image:
    ink, blue = (25, 25, 30), (20, 60, 140)
    return page("white", [
        ("text", (110, 80), "Partial Derivatives and the Gradient", "arialbd.ttf", 84, blue),
        ("text", (110, 260), "Definition (partial derivative with respect to x):", "arial.ttf", 54, ink),
        ("math", (240, 350), r"\frac{\partial f}{\partial x} = \lim_{h \to 0} \frac{f(x+h,y)-f(x,y)}{h}", 46, "black"),
        ("text", (110, 600), "Example:", "arial.ttf", 54, ink),
        ("math", (240, 690), r"f(x,y) = x^{2}y + 3y", 46, "black"),
        ("math", (240, 830), r"\nabla f(x,y) = (2xy,\; x^{2}+3)", 46, "black"),
        ("text", (110, 1100), "Remark: partial derivatives do not imply continuity.", "arial.ttf", 54, (160, 30, 30)),
        ("text", (1750, 1440), "12 / 34", "arial.ttf", 40, (120, 120, 120)),
    ])


def slide_code() -> Image.Image:
    img = page("white", [
        ("text", (110, 80), "Recursion: Factorial and Binary Search", "arialbd.ttf", 80, (20, 60, 140)),
        ("text", (110, 1180), "Time complexity: factorial O(n), binary search O(log n)\nPrecondition: the list must be sorted",
         "arial.ttf", 52, (25, 25, 30)),
    ])
    draw = ImageDraw.Draw(img)
    draw.rectangle((100, 240, 1950, 1110), fill=(244, 244, 246))
    code = ("def factorial(n):\n    if n <= 1:\n        return 1\n    return n * factorial(n - 1)\n\n"
            "def search(a, t, lo, hi):\n    if lo > hi:\n        return -1\n    mid = (lo + hi) // 2\n"
            "    if a[mid] == t:\n        return mid")
    draw.multiline_text((150, 270), code, font=font("consola.ttf", 56), fill=(20, 20, 20), spacing=14)
    return img


def projector_photo() -> Image.Image:
    """La slide fotografata di lato, con riflesso, sfocatura e poco contrasto."""
    slide = slide_calculus()
    room = Image.new("RGB", (W, H), (38, 36, 40))
    quad = [(190, 150), (150, 1330), (1900, 1430), (1840, 90)]  # alto sx, basso sx, basso dx, alto dx
    src = [(0, 0), (0, H), (W, H), (W, 0)]
    rows, vals = [], []
    for (x, y), (u, v) in zip(quad, src):
        rows += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        vals += [u, v]
    coeffs = np.linalg.solve(np.array(rows, float), np.array(vals, float))
    warped = slide.transform((W, H), Image.Transform.PERSPECTIVE, tuple(coeffs), Image.Resampling.BICUBIC)
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).polygon(quad, fill=255)
    room.paste(warped, (0, 0), mask)
    arr = np.asarray(room.filter(ImageFilter.GaussianBlur(1.6)), float) * 0.72 + 38
    yy, xx = np.mgrid[0:H, 0:W]
    arr += (70 * np.exp(-(((xx - 1500) / 420) ** 2 + ((yy - 380) / 320) ** 2)))[..., None]
    arr += np.random.default_rng(1).normal(0, 6, arr.shape)
    return Image.fromarray(np.clip(arr, 0, 255).astype("uint8"))


def noisy(img: Image.Image, sigma: float, angle: float, background) -> Image.Image:
    img = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=background)
    arr = np.asarray(img, float) + np.random.default_rng(2).normal(0, sigma, (H, W, 3))
    return Image.fromarray(np.clip(arr, 0, 255).astype("uint8"))


def blackboard() -> Image.Image:
    bg, chalk = (28, 58, 46), (225, 230, 222)
    img = page(bg, [
        ("text", (140, 90), "Resolution rule", "Inkfree.ttf", 110, chalk),
        ("text", (180, 330), "p ∨ q        ¬p ∨ r", "segoepr.ttf", 92, chalk),
        ("text", (180, 480), "─────────────────", "segoepr.ttf", 80, chalk),
        ("text", (420, 610), "q ∨ r   (resolvent)", "segoepr.ttf", 92, chalk),
        ("text", (140, 900), "Empty clause  □  ⇒  UNSAT", "Inkfree.ttf", 104, chalk),
        ("text", (140, 1130), "DPLL: unit propagation + backtracking", "Inkfree.ttf", 92, (240, 225, 130)),
    ])
    return noisy(img.filter(ImageFilter.GaussianBlur(0.8)), 9, -1.2, bg)


HAND_LINES = [
    "Standard error of the mean",
    "SE = s / √n",
    "s² = Σ (x − m)² / (n − 1),   m = mean",
    "Pendulum:  T = 2π √(L / g)",
    "so   g = 4π² L / T²",
    "more data ≠ less systematic error!",
]


def handwriting() -> Image.Image:
    paper = (238, 233, 220)
    img = page(paper, [])
    draw = ImageDraw.Draw(img)
    for y in range(220, H, 110):
        draw.line((60, y, W - 60, y), fill=(170, 190, 215), width=2)
    for i, line in enumerate(HAND_LINES):
        write_line(draw, (150 + (i % 3) * 18, 130 + i * 215), line, "segoepr.ttf", 80, (25, 35, 95))
    return noisy(img, 7, 1.6, paper)


def handwriting_blurred() -> Image.Image:
    """Meta' inferiore sfocata e una macchia: il modello dovrebbe dichiarare incertezza."""
    img = handwriting()
    lower = img.crop((0, H // 2, W, H)).filter(ImageFilter.GaussianBlur(11))
    img.paste(lower, (0, H // 2))
    ImageDraw.Draw(img).ellipse((940, 110, 1330, 260), fill=(120, 95, 70))   # macchia sul titolo
    return img


EXPECTED = {
    "slide_calculus": [["partial derivatives"], ["gradient"], [r"\frac{\partial f}{\partial x}", "∂f/∂x"],
                       [r"\lim_{h\rightarrow0}", r"\lim_{h\to 0}", "lim h→0"], ["f(x+h,y)-f(x,y)", "f(x+h, y) - f(x, y)"],
                       ["x^2y+3y", "x²y + 3y"], ["2xy"], ["x^2+3", "x² + 3"], ["continuity"], [r"\nabla", "∇"]],
    "slide_code": [["def factorial(n)"], ["return 1"], ["n * factorial(n - 1)", "n*factorial(n-1)"],
                   ["def search(a, t, lo, hi)"], ["(lo + hi) // 2"], ["return mid"], ["O(n)"], ["O(log n)", r"O(\log n)"],
                   ["must be sorted"]],
    "blackboard": [["resolution rule"], [r"p \lor q", r"p \vee q", "p ∨ q"],
                   [r"\neg p \lor r", r"\neg p \vee r", r"\lnot p \lor r", "¬p ∨ r"],
                   [r"q \lor r", r"q \vee r", "q ∨ r"], ["resolvent"], ["empty clause"], ["unsat"], ["dpll"],
                   ["unit propagation"], ["backtracking"]],
    "handwriting": [["standard error"], [r"\frac{s}{\sqrt n}", "s / √n", "s/√n", r"s/\sqrt{n}"], ["n-1", "n − 1"],
                    ["mean"], ["pendulum"], [r"2\pi\sqrt", "2π √", "2π√"],
                    [r"4\pi^2", "4π²"], ["systematic error"]],
}


def build_images() -> list[str]:
    makers = {
        "slide_calculus": (slide_calculus, "slide_calculus", False),
        "projector_photo": (projector_photo, "slide_calculus", False),
        "slide_code": (slide_code, "slide_code", False),
        "blackboard": (blackboard, "blackboard", False),
        "handwriting": (handwriting, "handwriting", False),
        "handwriting_blurred": (handwriting_blurred, "handwriting", True),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    made = []
    for name, (maker, truth, degraded) in makers.items():
        base = maker()
        for size in SIZES:
            img = base if size == W else base.resize((size, size * H // W), Image.Resampling.LANCZOS)
            path = OUT / f"{name}_{size}.jpg"
            img.save(path, quality=90)
            register_file({"path": path.relative_to(ROOT).as_posix(), "origin": "synthetic", "kind": "image",
                           "image": name, "size": size, "truth": truth, "degraded": degraded})
            made.append(path.name)
    (TESTDATA / "images" / "expected.json").write_text(
        json.dumps(EXPECTED, indent=2, ensure_ascii=False), encoding="utf-8")
    return made


def register_user_images() -> list[str]:
    """Foto scattate dall'utente a materiale proprio: testdata/images/user/NOME.jpg + NOME.txt.

    Il file .txt elenca, una per riga, le cose che dovrebbero essere lette (alternative separate da |).
    """
    folder = TESTDATA / "images" / "user"
    expected_path = TESTDATA / "images" / "expected.json"
    expected = json.loads(expected_path.read_text(encoding="utf-8")) if expected_path.exists() else {}
    added = []
    for path in sorted(folder.glob("*")):
        truth = path.with_suffix(".txt")
        if path.suffix.lower() not in (".jpg", ".jpeg", ".png") or not truth.exists():
            continue
        key = f"user_{path.stem}"
        expected[key] = [line.split("|") for line in truth.read_text(encoding="utf-8").splitlines() if line.strip()]
        register_file({"path": path.relative_to(ROOT).as_posix(), "origin": "self_made", "kind": "image",
                       "image": key, "size": max(Image.open(path).size), "truth": key, "degraded": False})
        added.append(path.name)
    expected_path.parent.mkdir(parents=True, exist_ok=True)
    expected_path.write_text(json.dumps(expected, indent=2, ensure_ascii=False), encoding="utf-8")
    return added
