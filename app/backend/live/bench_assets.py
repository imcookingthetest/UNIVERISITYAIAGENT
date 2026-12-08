"""Materiali SINTETICI per i test reali dei provider (nessuna voce o immagine reale).

- testdata/bench/incline_lecture.wav: lezione inventata in inglese letta da una voce di Windows (System.Speech, locale)
- testdata/bench/incline_slide.png: lavagna sintetica con testo, formula e diagramma (piano inclinato)
- testdata/bench/bench.json: testo sorgente, termini, fatti chiave e contenuti attesi nell'immagine

Uso: .venv\\Scripts\\python.exe app\\backend\\live\\bench_assets.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools" / "provider_tests"))

from PIL import Image, ImageDraw  # noqa: E402

from uatest.audio import tts  # noqa: E402
from uatest.images import font, formula, write_line  # noqa: E402

OUT = ROOT / "testdata" / "bench"

LECTURE = (
    "Good afternoon. Today we look at a block sliding down an inclined plane with friction. "
    "Take a block of mass m on a plane inclined at an angle theta. Three forces act on the block: "
    "the weight m g pointing straight down, the normal force N perpendicular to the surface, "
    "and the kinetic friction force pointing up the slope, against the motion. "
    "We choose the x axis along the slope and the y axis perpendicular to it. "
    "Along y there is no acceleration, so the normal force equals m g cosine theta. "
    "The friction force is mu times N, that is mu m g cosine theta, where mu is the coefficient of kinetic friction. "
    "Along x, Newton's second law gives m a equals m g sine theta minus mu m g cosine theta. "
    "The mass cancels, so the acceleration is a equals g times, open bracket, sine theta minus mu cosine theta, close bracket. "
    "Notice that the acceleration does not depend on the mass of the block. "
    "Let us put in numbers. With theta equal to thirty degrees, mu equal to zero point three, "
    "and g equal to nine point eight one metres per second squared, "
    "sine theta is zero point five and cosine theta is about zero point eight six six. "
    "So the acceleration is about two point three six metres per second squared. "
    "The block slides only if the tangent of theta is larger than the coefficient of static friction. "
    "If the tangent of theta is smaller, static friction holds the block at rest. "
    "Next time we will add a pulley and a second mass."
)

TERMS = ["inclined plane", "friction", "normal force", "kinetic friction", "Newton's second law", "acceleration",
         "coefficient of static friction", "tangent", "pulley"]
# Ogni fatto: alternative accettate (basta una). Servono a verificare formule e numeri negli appunti.
KEY_FACTS = [
    ["N = mg\\cos\\theta", "N = m g \\cos\\theta", "mg\\cos\\theta", "mg cos", "m g \\cos"],
    ["\\mu mg\\cos\\theta", "\\mu m g \\cos\\theta", "\\mu N", "mu N", "μN", "μ N"],
    ["\\sin\\theta - \\mu\\cos\\theta", "\\sin\\theta-\\mu\\cos\\theta", "sin θ − μ cos θ", "sinθ - μcosθ",
     "\\sin(\\theta) - \\mu \\cos(\\theta)"],
    ["2.36", "2.4"],
    ["does not depend on the mass", "independent of the mass", "independent of mass", "mass cancels",
     "mass m cancels", "does not depend on m"],
    ["\\tan\\theta", "tan θ", "tangent"],
    ["0.866", "0.87"],
]

SLIDE_EXPECTED = [
    ["inclined plane"],
    ["mg", "m g"],
    ["N"],
    ["\\theta", "θ"],
    ["\\sin\\theta - \\mu\\cos\\theta", "\\sin\\theta-\\mu\\cos\\theta", "sin θ − μ cos θ", "\\sin(\\theta) - \\mu\\cos(\\theta)"],
    ["30^\\circ", "30°", "30 degrees", "30^{\\circ}"],
    ["0.30", "0.3"],
    ["2.36"],
    ["friction"],
    ["\\tan\\theta > \\mu_s", "\\tan\\theta>\\mu_s", "tan θ > μs", "\\tan \\theta > \\mu_s", "\\tan\\theta > \\mu_{s}"],
]


def arrow(d: ImageDraw.ImageDraw, p0, p1, color, width=7):
    d.line([p0, p1], fill=color, width=width)
    ang = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
    for s in (+1, -1):
        a = ang + math.pi - s * 0.4
        d.line([p1, (p1[0] + 34 * math.cos(a), p1[1] + 34 * math.sin(a))], fill=color, width=width)


def slide() -> Image.Image:
    W, H = 2048, 1536
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    ink, blue, red, green = (25, 25, 30), (20, 60, 140), (170, 30, 30), (20, 120, 60)
    write_line(d, (90, 60), "Block on an Inclined Plane (with friction)", "arialbd.ttf", 76, blue)

    # Diagramma: piano inclinato di 30°, blocco, forze mg, N, f
    th = math.radians(30)
    x0, y0, base = 120, 1300, 1050
    top = (x0 + base, y0 - base * math.tan(th))
    d.polygon([(x0, y0), (x0 + base, y0), top], outline=ink, width=6)
    d.arc([x0 - 140, y0 - 140, x0 + 140, y0 + 140], -30, 0, fill=ink, width=5)
    write_line(d, (x0 + 160, y0 - 80), "θ = 30°", "arial.ttf", 46, ink)
    u = (math.cos(th), -math.sin(th))          # lungo il piano (verso l'alto)
    n = (math.sin(th), math.cos(th))           # normale uscente dal piano (verso l'alto a sinistra -> segno)
    n = (-n[0], -n[1])
    c = (x0 + 620 * u[0], y0 + 620 * u[1])
    side = 150
    corners = [c, (c[0] + side * u[0], c[1] + side * u[1]),
               (c[0] + side * u[0] + side * n[0], c[1] + side * u[1] + side * n[1]),
               (c[0] + side * n[0], c[1] + side * n[1])]
    d.polygon(corners, fill=(220, 228, 245), outline=ink, width=5)
    cm = (c[0] + side / 2 * (u[0] + n[0]), c[1] + side / 2 * (u[1] + n[1]))
    arrow(d, cm, (cm[0], cm[1] + 330), red)
    write_line(d, (cm[0] + 20, cm[1] + 280), "mg", "arialbd.ttf", 50, red)
    arrow(d, cm, (cm[0] + 300 * n[0], cm[1] + 300 * n[1]), green)
    write_line(d, (cm[0] + 300 * n[0] - 70, cm[1] + 300 * n[1] - 60), "N", "arialbd.ttf", 50, green)
    arrow(d, cm, (cm[0] + 280 * u[0], cm[1] + 280 * u[1]), blue)
    write_line(d, (cm[0] + 280 * u[0] + 10, cm[1] + 280 * u[1] - 70), "f (friction)", "arialbd.ttf", 44, blue)

    # Testo e formule a destra
    rx = 1260
    write_line(d, (rx, 240), "Forces on the block:", "arial.ttf", 46, ink)
    for i, (tex, y) in enumerate([(r"N = mg\cos\theta", 320), (r"f = \mu_k N = \mu_k mg\cos\theta", 420)]):
        f = formula(tex, 34)
        img.paste(f, (rx + 20, y), f)
    write_line(d, (rx, 560), "Newton's 2nd law along the slope:", "arial.ttf", 46, ink)
    f = formula(r"a = g\,(\sin\theta - \mu_k\cos\theta)", 38)
    img.paste(f, (rx + 20, 640), f)
    write_line(d, (rx, 800), "Example: θ = 30°, μk = 0.30, g = 9.81 m/s²", "arial.ttf", 40, ink)
    f = formula(r"a \approx 2.36\ \mathrm{m/s^2}", 36)
    img.paste(f, (rx + 20, 880), f)
    write_line(d, (rx, 1040), "The block slides only if:", "arial.ttf", 46, ink)
    f = formula(r"\tan\theta > \mu_s", 38)
    img.paste(f, (rx + 20, 1120), f)
    write_line(d, (rx, 1300), "Note: a does not depend on m.", "arial.ttf", 44, red)
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    a = 9.81 * (math.sin(math.radians(30)) - 0.3 * math.cos(math.radians(30)))
    assert abs(a - 2.36) < 0.01, a
    slide().save(OUT / "incline_slide.png")
    tts(LECTURE, OUT / "incline_lecture.wav", "Microsoft David Desktop")
    (OUT / "bench.json").write_text(json.dumps({
        "origin": "synthetic", "note": "Contenuti inventati. Voce sintetica di Windows (System.Speech), nessuna voce reale.",
        "lecture": {"course": "Experimental Physics", "language": "en", "text": LECTURE, "terms": TERMS,
                    "key_facts": KEY_FACTS},
        "slide": {"file": "incline_slide.png", "expected": SLIDE_EXPECTED},
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    print("ok", a)


if __name__ == "__main__":
    main()
