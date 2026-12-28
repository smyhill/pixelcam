from math import log1p

from PIL import Image, ImageFilter, ImageStat


LAPLACIAN = ImageFilter.Kernel((3, 3), (0, -1, 0, -1, 4, -1, 0, -1, 0), scale=4, offset=128)


def cover_score(path):
    try:
        with path.open("rb") as source, Image.open(source, formats=["JPEG"]) as image:
            image.draft("L", (160, 160))
            gray = image.convert("L")
            gray.thumbnail((160, 160), Image.Resampling.LANCZOS)
    except (OSError, ValueError, Image.DecompressionBombError):
        return 0.0

    width, height = gray.size
    if min(width, height) < 3:
        return 0.0

    histogram = gray.histogram()
    clipped = (sum(histogram[:12]) + sum(histogram[244:])) / (width * height)
    brightness = ImageStat.Stat(gray).mean[0]
    exposure = (1 - clipped) * min(1, brightness / 48, (255 - brightness) / 48)
    edges = gray.filter(LAPLACIAN).crop((1, 1, width - 1, height - 1))
    sharpness = ImageStat.Stat(edges).var[0]
    return log1p(sharpness) * exposure**2


def suggest_cover(photos):
    best = None
    best_score = 0.0
    for photo in photos:
        if photo.is_hidden:
            continue
        score = cover_score(photo.file_path)
        if score > best_score:
            best = photo
            best_score = score
    return best
