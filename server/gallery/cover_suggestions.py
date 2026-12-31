from dataclasses import dataclass
from functools import lru_cache
from math import log1p

from PIL import Image, ImageFilter, ImageStat


LAPLACIAN = ImageFilter.Kernel((3, 3), (0, -1, 0, -1, 4, -1, 0, -1, 0), scale=4, offset=128)


@dataclass(frozen=True)
class Quality:
    score: float
    warning: str
    signature: bytes = b""


@lru_cache(maxsize=1024)
def _measure(path, modified_ns, size):
    # Include file metadata in the cache key so a restored JPEG is rescored.
    with Image.open(path, formats=["JPEG"]) as image:
        image.draft("RGB", (160, 160))
        image.thumbnail((160, 160), Image.Resampling.LANCZOS)
        gray = image.convert("L")
        signature = image.convert("RGB").resize((16, 12), Image.Resampling.BOX).tobytes()
    width, height = gray.size
    if min(width, height) < 3:
        return Quality(0, "Too small to assess")

    histogram = gray.histogram()
    dark = sum(histogram[:12]) / (width * height)
    light = sum(histogram[244:]) / (width * height)
    brightness = ImageStat.Stat(gray).mean[0]
    exposure = (1 - dark - light) * min(1, brightness / 48, (255 - brightness) / 48)
    edges = gray.filter(LAPLACIAN).crop((1, 1, width - 1, height - 1))
    sharpness = ImageStat.Stat(edges).var[0]
    warning = ""
    if brightness < 42 or dark > .45:
        warning = "Too dark"
    elif brightness > 213 or light > .45:
        warning = "Too bright"
    elif sharpness < 6:
        warning = "Soft or low detail"
    return Quality(log1p(sharpness) * exposure**2, warning, signature)


def assess(path):
    try:
        stat = path.stat()
        return _measure(path, stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError, Image.DecompressionBombError):
        return Quality(0, "Couldn’t read photo")


def suggest_cover(photos):
    best = None
    best_score = 0.0
    for photo in photos:
        if photo.is_hidden:
            continue
        score = assess(photo.file_path).score
        if score > best_score:
            best = photo
            best_score = score
    return best


def recommend_frames(groups):
    """Attach review hints only to the visible frame instances in this response."""
    for group in groups:
        ranked = []
        for photo in group["photos"]:
            if not photo.is_hidden:
                quality = assess(photo.file_path)
                photo.quality_warning = quality.warning
                ranked.append((photo, quality))
        if not group["burst"] or len(ranked) < 2:
            continue
        ranked.sort(key=lambda pair: (not pair[1].warning, pair[1].score), reverse=True)
        best, quality = ranked[0]
        if not quality.warning:
            best.burst_pick = True
        # Compare small colour maps with better frames in the same event only.
        references = []
        for photo, quality in ranked:
            pixels = quality.signature
            if not pixels:
                continue
            if any(sum(abs(a - b) for a, b in zip(pixels, ref)) <= 7 * len(pixels) for ref in references):
                photo.similar_frame = True
            else:
                references.append(pixels)
