from tempfile import TemporaryFile
from zipfile import ZIP_STORED, ZipFile


def build_album_zip(photos):
    archive = TemporaryFile(prefix="pixelcam-album-", mode="w+b")
    try:
        # JPEGs are already compressed. Stage on disk so a missing file cannot yield a partial ZIP.
        with ZipFile(archive, "w", compression=ZIP_STORED, strict_timestamps=False) as output:
            for photo in photos:
                output.write(photo.file_path, arcname=photo.filename)
        archive.seek(0)
    except BaseException:
        archive.close()
        raise
    return archive
