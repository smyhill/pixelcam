from io import BytesIO
import os

from PIL import Image

MAX_JPEG_BYTES = 3 * 1024 * 1024
MAX_PIXELS = 8_000_000


def jpeg_dimensions(raw):
    if len(raw) > MAX_JPEG_BYTES:
        raise ValueError("JPEG exceeds the size limit")
    with Image.open(BytesIO(raw)) as image:
        if image.format != "JPEG" or image.width * image.height > MAX_PIXELS:
            raise ValueError("Invalid JPEG")
        image.load()
        return image.size


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
