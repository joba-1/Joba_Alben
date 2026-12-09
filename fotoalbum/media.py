"""Image handling: validation, technical EXIF, derivatives (docs/spec-images.md)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageOps

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover
    pillow_heif = None

Image.MAX_IMAGE_PIXELS = 200_000_000  # decompression-bomb guard (spec-upload §3)

ALLOWED_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "AVIF": "avif", "TIFF": "tif",
                   "HEIF": "heic", "MPO": "jpg"}
VARIANTS = ("thumb", "display", "large")
FORMATS = ("avif", "webp")

EXIF_KEYS = {
    "Make": "make", "Model": "model", "LensModel": "lens", "FNumber": "fnumber",
    "ExposureTime": "exposure", "ISO": "iso", "FocalLength": "focal",
    "FocalLengthIn35mmFormat": "focal35", "DateTimeOriginal": "datetime",
    "GPSLatitude": "lat", "GPSLongitude": "lon", "Software": "software",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def probe(path: Path) -> tuple[str, int, int]:
    """Validate the file is an allowed image. Returns (ext, width, height) after orientation."""
    with Image.open(path) as im:
        fmt = (im.format or "").upper()
        if fmt not in ALLOWED_FORMATS:
            raise ValueError(f"unsupported image format {fmt or '?'}")
    with Image.open(path) as im:
        im.load()  # decodes fully: catches truncated files and decompression bombs
        w, h = im.size
        try:
            orient = im.getexif().get(0x0112, 1)
        except Exception:
            orient = 1
        if orient in (5, 6, 7, 8):
            w, h = h, w
    return ALLOWED_FORMATS[fmt], w, h


def read_exif(path: Path) -> dict:
    """Technical metadata via exiftool (numeric GPS). Empty dict if exiftool is missing."""
    if not shutil.which("exiftool"):
        return {}
    try:
        out = subprocess.run(
            ["exiftool", "-j", "-n", *[f"-{k}" for k in EXIF_KEYS], str(path)],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout
        data = json.loads(out)[0]
    except (subprocess.SubprocessError, json.JSONDecodeError, IndexError):
        return {}
    return {v: data[k] for k, v in EXIF_KEYS.items() if k in data and data[k] not in ("", None)}


def strip_location(path: Path) -> None:
    """Lossless removal of GPS and XMP location tags (spec-upload §3 step 2)."""
    subprocess.run(
        ["exiftool", "-q", "-overwrite_original", "-gps:all=", "-xmp:LocationCreated*=",
         "-xmp:LocationShown*=", "-xmp-iptcCore:Location=", "-xmp-photoshop:City=",
         "-xmp-photoshop:State=", "-xmp-photoshop:Country=", "-iptc:City=",
         "-iptc:Province-State=", "-iptc:Country-PrimaryLocationName=", "-iptc:Sub-location=",
         str(path)],
        check=True, capture_output=True, timeout=120,
    )


def _dominant(im: Image.Image) -> str:
    small = im.convert("RGB").resize((1, 1), Image.Resampling.BOX)
    r, g, b = small.getpixel((0, 0))
    return f"#{r:02x}{g:02x}{b:02x}"


def make_derivatives(src: Path, outdir: Path, sizes: dict[str, int], quality: int,
                     force: bool = False) -> str:
    """Create thumb/display/large in AVIF+WebP without any metadata. Returns dominant colour."""
    outdir.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im0:
        im = ImageOps.exif_transpose(im0)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        dom = _dominant(im)
        for name in VARIANTS:
            long_edge = int(sizes[name])
            targets = [outdir / f"{name}.{fmt}" for fmt in FORMATS]
            if not force and all(t.exists() for t in targets):
                continue
            v = im.copy()
            v.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
            for fmt, t in zip(FORMATS, targets):
                tmp = t.with_suffix(t.suffix + ".tmp")
                if fmt == "avif":
                    v.save(tmp, "AVIF", quality=quality, speed=6)
                else:
                    v.save(tmp, "WEBP", quality=min(100, quality + 20), method=5)
                tmp.replace(t)
    return dom


def make_jpeg(src: Path, out: Path) -> None:
    """Full-resolution JPEG copy for HEIC originals (download button)."""
    with Image.open(src) as im0:
        im = ImageOps.exif_transpose(im0).convert("RGB")
        tmp = out.with_suffix(".tmp")
        im.save(tmp, "JPEG", quality=92, optimize=True)
        tmp.replace(out)
