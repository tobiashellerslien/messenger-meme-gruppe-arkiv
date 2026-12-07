"""Thumbnails, metadata and OCR for images, GIFs and videos."""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import pytesseract
from PIL import Image, ImageOps

OCR_LANG = os.environ.get("OCR_LANG") or "nor+eng"
THUMB_WIDTH = 480
MIN_CONF = 60

Image.MAX_IMAGE_PIXELS = 100_000_000


# ---------- OCR ----------

WATERMARKS = re.compile(r"made with mematic|imgflip\.com|mematic", re.I)


def _ocr_pass(img: Image.Image, psm: int) -> list[str]:
    """Run tesseract once and return lines made of confident words."""
    data = pytesseract.image_to_data(
        img, lang=OCR_LANG, config=f"--psm {psm}", output_type=pytesseract.Output.DICT
    )
    lines: dict[tuple, list[str]] = {}
    for i, word in enumerate(data["text"]):
        word = word.strip()
        if not word or float(data["conf"][i]) < MIN_CONF:
            continue
        if not any(c.isalnum() for c in word):
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
    out = []
    for words in lines.values():
        line = " ".join(words)
        alnum = sum(c.isalnum() for c in line)
        # Drop noise: needs a real word and mostly letters/digits.
        if not any(sum(c.isalnum() for c in w) >= 3 for w in words):
            continue
        if alnum / len(line.replace(" ", "")) < 0.7:
            continue
        line = WATERMARKS.sub("", line).strip()
        if line:
            out.append(line)
    return out


def _prepare(img: Image.Image) -> Image.Image:
    img = img.convert("L")
    w, h = img.size
    longest = max(w, h)
    if longest < 1200:
        f = 1200 / longest
        img = img.resize((int(w * f), int(h * f)), Image.LANCZOS)
    elif longest > 2400:
        f = 2400 / longest
        img = img.resize((int(w * f), int(h * f)), Image.LANCZOS)
    return img


def ocr_image(img: Image.Image) -> str:
    """Memes mix outlined white text, black captions and busy backgrounds, so run
    several passes: plain grayscale plus masks keeping only very bright or very
    dark pixels, then merge the lines without repeating words."""
    gray = _prepare(img)
    white = gray.point(lambda p: 0 if p > 215 else 255)
    dark = gray.point(lambda p: 0 if p < 50 else 255)
    passes = [(white, 3), (gray, 3), (white, 11), (dark, 3)]
    return merge_texts(["\n".join(_ocr_pass(im, psm)) for im, psm in passes])


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", s.lower()).strip()


def merge_texts(texts: list[str]) -> str:
    """Merge OCR lines; keep a line only if it adds mostly new words."""
    out, seen = [], set()
    for t in texts:
        for line in t.splitlines():
            words = [w for w in _norm(line).split() if len(w) >= 3]
            if not words:
                continue
            new = [w for w in words if w not in seen]
            if len(new) / len(words) >= 0.5:
                out.append(line)
                seen.update(words)
    return "\n".join(out)


# ---------- Per kind processing ----------

def _save_thumb(img: Image.Image, dest: Path) -> None:
    img = img.convert("RGB")
    if img.width > THUMB_WIDTH:
        img = img.resize((THUMB_WIDTH, round(img.height * THUMB_WIDTH / img.width)), Image.LANCZOS)
    img.save(dest, "WEBP", quality=80)


def process_image(src: Path, thumb: Path) -> dict:
    with Image.open(src) as img:
        img = ImageOps.exif_transpose(img)
        w, h = img.size
        _save_thumb(img, thumb)
        text = ocr_image(img)
    return {"width": w, "height": h, "ocr_text": text}


def process_gif(src: Path, thumb: Path) -> dict:
    with Image.open(src) as img:
        w, h = img.size
        n = getattr(img, "n_frames", 1)
        frames = sorted({0, n // 2, max(n - 1, 0)})
        texts = []
        for idx in frames:
            img.seek(idx)
            frame = img.convert("RGB")
            if idx == frames[len(frames) // 2]:
                _save_thumb(frame, thumb)
            texts.append(ocr_image(frame))
    return {"width": w, "height": h, "ocr_text": merge_texts(texts)}


def _probe(src: Path) -> tuple[int, int, float]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height:stream_tags=rotate:format=duration",
         "-of", "json", str(src)],
        capture_output=True, text=True, timeout=60,
    )
    info = json.loads(out.stdout or "{}")
    st = (info.get("streams") or [{}])[0]
    w, h = int(st.get("width", 0)), int(st.get("height", 0))
    if str(st.get("tags", {}).get("rotate", "0")) in ("90", "270", "-90"):
        w, h = h, w
    dur = float(info.get("format", {}).get("duration", 0) or 0)
    return w, h, dur


def _frame(src: Path, t: float) -> Image.Image | None:
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(src),
             "-frames:v", "1", f.name],
            capture_output=True, timeout=120,
        )
        if r.returncode != 0 or os.path.getsize(f.name) == 0:
            return None
        with Image.open(f.name) as im:
            return im.convert("RGB")


def process_video(src: Path, thumb: Path) -> dict:
    w, h, dur = _probe(src)
    times = [dur * p for p in (0.1, 0.5, 0.9)] if dur > 1 else [0]
    texts, thumbed = [], False
    for t in times:
        frame = _frame(src, t)
        if frame is None:
            continue
        if not thumbed:
            _save_thumb(frame, thumb)
            thumbed = True
            if not w:
                w, h = frame.size
        texts.append(ocr_image(frame))
    if not thumbed:
        Image.new("RGB", (THUMB_WIDTH, 270), (30, 30, 30)).save(thumb, "WEBP")
        w, h = w or 480, h or 270
    return {"width": w, "height": h, "duration": dur, "ocr_text": merge_texts(texts)}


PROCESSORS = {"image": process_image, "gif": process_gif, "video": process_video}
