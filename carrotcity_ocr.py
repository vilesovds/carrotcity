#!/usr/bin/env python3
"""OCR для «Морковска»: читаем надписи на экране, не надеясь на координаты.

Зачем: кнопки и плитки не всегда на одних и тех же местах, а `uiautomator`
на экранах игры часто отдаёт пустое/устаревшее дерево. Тогда единственный
источник правды — текст, прочитанный с картинки.

Движок: системный `tesseract` (5.5) + локальные `rus/eng` traineddata в
`refs/tessdata` (скачаны из tessdata_fast, sudo не нужен — подхватываются
через `TESSDATA_PREFIX`).

    from carrotcity_ocr import ocr_lines, find_lines
    lines = ocr_lines(img, psm=7)                       # все строки с bbox
    hit = find_lines(img, r"поймать", psm=6)[0]         # первая подходящая
    print(hit.text, hit.cx, hit.cy)
"""

from __future__ import annotations

import io
import os
import re
import subprocess
from dataclasses import dataclass

from PIL import Image, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
TESSDATA = os.path.join(HERE, "refs", "tessdata")
LANGS = "rus+eng"


@dataclass
class OcrLine:
    text: str
    conf: float
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def cx(self) -> int:
        return (self.x1 + self.x2) // 2

    @property
    def cy(self) -> int:
        return (self.y1 + self.y2) // 2

    @property
    def h(self) -> int:
        return self.y2 - self.y1

    def __repr__(self) -> str:  # компактно, чтобы не засорять контекст
        return f"OcrLine({self.text!r} conf={self.conf:.0f} c=({self.cx},{self.cy}) h={self.h})"


def _env() -> dict:
    env = dict(os.environ)
    if os.path.isdir(TESSDATA):
        env["TESSDATA_PREFIX"] = TESSDATA
    return env


def available() -> bool:
    """Есть ли tesseract и русская модель."""
    try:
        out = subprocess.run(["tesseract", "--list-langs"], capture_output=True,
                             text=True, env=_env(), timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "rus" in out


def _prep(img: Image.Image, upscale: int = 2, invert: bool = False,
          threshold: int | None = None) -> Image.Image:
    g = ImageOps.autocontrast(img.convert("L"))
    if upscale != 1:
        g = g.resize((g.width * upscale, g.height * upscale), Image.LANCZOS)
    if threshold is not None:
        # белый текст на цветной кнопке: бинаризация заметно улучшает цифры
        g = g.point(lambda p, t=threshold: 255 if p > t else 0)
    if invert:
        g = ImageOps.invert(g)
    return g


def _tsv(img: Image.Image, psm: int, lang: str) -> list[OcrLine]:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    try:
        out = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", lang, "--psm", str(psm), "tsv"],
            input=buf.getvalue(), capture_output=True, env=_env(), timeout=120,
        ).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return []

    words: dict[tuple, list] = {}
    for row in out.splitlines()[1:]:
        parts = row.split("\t")
        if len(parts) < 12:
            continue
        try:
            left, top, width, height = (int(parts[6]), int(parts[7]), int(parts[8]), int(parts[9]))
            conf = float(parts[10])
        except ValueError:
            continue
        text = parts[11].strip()
        if not text or conf < 0:
            continue
        key = (parts[1], parts[2], parts[3], parts[4])   # page, block, par, line
        words.setdefault(key, []).append((left, top, width, height, conf, text))

    lines = []
    for key in sorted(words, key=lambda k: (int(k[1]), int(k[3]))):
        ws = sorted(words[key], key=lambda w: w[0])
        text = " ".join(w[5] for w in ws)
        conf = sum(w[4] for w in ws) / len(ws)
        x1 = min(w[0] for w in ws)
        y1 = min(w[1] for w in ws)
        x2 = max(w[0] + w[2] for w in ws)
        y2 = max(w[1] + w[3] for w in ws)
        lines.append(OcrLine(text, conf, x1, y1, x2, y2))
    return lines


def ocr_lines(
    img: Image.Image,
    psm: int = 6,
    lang: str = LANGS,
    upscale: int = 2,
    invert: bool = False,
    threshold: int | None = None,
) -> list[OcrLine]:
    """Строки текста с координатами (координаты возвращаются в пикселях img).

    threshold (0…255) включает бинаризацию — нужна для белого текста на
    жёлтой кнопке, иначе цифры («7») читаются как буквы.
    """
    lines = _tsv(_prep(img, upscale=upscale, invert=invert, threshold=threshold), psm, lang)
    if upscale != 1:
        for ln in lines:                      # обратно в исходный масштаб
            ln.x1 //= upscale
            ln.x2 //= upscale
            ln.y1 //= upscale
            ln.y2 //= upscale
    return lines


def ocr_best(
    img: Image.Image,
    psm: int = 6,
    lang: str = LANGS,
    upscale: int = 2,
) -> list[OcrLine]:
    """Строки из лучшей полярности (белый текст по цветному — тоже читается)."""
    normal = ocr_lines(img, psm=psm, lang=lang, upscale=upscale)
    inverted = ocr_lines(img, psm=psm, lang=lang, upscale=upscale, invert=True)
    score = lambda ls: sum(ln.conf for ln in ls if ln.text.strip())
    return inverted if score(inverted) > score(normal) else normal


def ocr_text(img: Image.Image, psm: int = 6, **kw) -> str:
    return "\n".join(ln.text for ln in ocr_best(img, psm=psm, **kw) if ln.text.strip())


def find_lines(
    img: Image.Image,
    pattern: str,
    psm: int = 6,
    lang: str = LANGS,
    upscale: int = 2,
) -> list[OcrLine]:
    rx = re.compile(pattern, re.I)
    return [ln for ln in ocr_best(img, psm=psm, lang=lang, upscale=upscale) if rx.search(ln.text)]


def find_line(img: Image.Image, pattern: str, **kw) -> OcrLine | None:
    hits = find_lines(img, pattern, **kw)
    return max(hits, key=lambda ln: ln.conf) if hits else None


if __name__ == "__main__":  # быстрая проверка: python3 carrotcity_ocr.py shot.png
    import sys

    path = sys.argv[1] if len(sys.argv) > 1 else None
    if not path:
        print("usage: carrotcity_ocr.py <image.png> [psm]")
        raise SystemExit(2)
    if not available():
        print("OCR недоступен: нет tesseract или refs/tessdata/rus.traineddata")
        raise SystemExit(1)
    psm = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    for line in ocr_best(Image.open(path)):
        if line.text.strip():
            print(f"{line.conf:5.0f} c=({line.cx:4d},{line.cy:4d}) h={line.h:3d} {line.text[:60]!r}")
