import multiprocessing
import os
import zipfile
from argparse import ArgumentParser
from pathlib import Path
from typing import Iterator, Tuple

from loguru import logger

from utils.ocr_tesseract import cache_store, image_hash, open_tesseract_cache, tesseract_ocr_bytes


def iter_zip_images(zip_archive: Path) -> Iterator[Tuple[str, bytes]]:
    """Yield the JPEG images in a zip archive, one at a time, read into memory.

    Folders and the "__MACOSX/._name.jpeg" metadata files macOS adds to zips are skipped.

    Args:
        zip_archive (Path): zip_archive

    Yields:
        Tuple[str, bytes]: image name (filename without folder and suffix, as used by main.py) and image bytes
    """
    with zipfile.ZipFile(zip_archive, "r") as zf:
        for member in sorted(zf.namelist(), key=os.path.basename):
            filename = os.path.basename(member)
            if not filename.lower().endswith(".jpeg") or member.startswith("__MACOSX/") or filename.startswith("._"):
                continue
            yield os.path.splitext(filename)[0], zf.read(member)


def parse_tesseract(item: Tuple[str, str, bytes]) -> Tuple[str, str, str]:
    """Perform OCR with Tesseract, using the same settings as the pipeline (ocr_tesseract.py).

    Args:
        item (Tuple[str, str, bytes]): image hash, image name and image bytes

    Returns:
        Tuple[str, str, str]: image hash, image name and OCR text
    """
    hash_value, image_name, image_bytes = item
    return hash_value, image_name, tesseract_ocr_bytes(image_bytes)


def main(zip_archive: Path, database: Path, n_proc: int = 16):
    # Only this process writes to the database (DuckDB allows one writer); the workers just run Tesseract
    # the connection is closed when the block ends, also if something fails
    with open_tesseract_cache(str(database)) as db:
        # read up front: the pool consumes uncached_images() from a background thread, and a DuckDB connection
        # mustn't be used from two threads at once
        cached = {row[0] for row in db.execute("SELECT image_hash FROM tesseract_ocr").fetchall()}

        def uncached_images():
            for image_name, image_bytes in iter_zip_images(zip_archive):
                hash_value = image_hash(image_bytes)
                if hash_value in cached:
                    logger.info(f"Image {image_name} already exists in database")
                    continue
                yield hash_value, image_name, image_bytes

        n_done = 0
        with multiprocessing.Pool(processes=n_proc) as pool:
            # results are stored as they come in, so an interrupted job keeps what it has done
            for hash_value, image_name, text in pool.imap_unordered(parse_tesseract, uncached_images()):
                cache_store(db, hash_value, image_name, text)
                n_done += 1
    logger.info(f"Added {n_done} images to {database}")


if __name__ == "__main__":
    parser = ArgumentParser(prog="libarary_cards_ocr")
    parser.add_argument(
        "-z",
        "--zipfile",
        type=Path,
        required=True,
        help="zipfile with images in JPEG format",
    )
    parser.add_argument(
        "-d",
        "--database",
        type=Path,
        required=True,
        help="output database file (DuckDB), the Tesseract cache read by main.py (TESSERACT_CACHE_DB)",
    )
    parser.add_argument(
        "-n",
        "--processes",
        type=int,
        default=16,
        help="number of parallel Tesseract processes (default: 16)",
    )

    args = parser.parse_args()
    main(zip_archive=args.zipfile, database=args.database, n_proc=args.processes)
