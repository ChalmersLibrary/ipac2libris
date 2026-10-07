import io
import multiprocessing
import zipfile
from argparse import ArgumentParser
from pathlib import Path
from typing import List, Tuple

import duckdb
import pytesseract
from ipac_hybrid import tesseract_ocr, vlmocr_ocr
from loguru import logger
from PIL import Image

DB_INIT = """
CREATE SEQUENCE IF NOT EXISTS image_id_seq START 1;

CREATE TABLE IF NOT EXISTS imagefiles (
    id INTEGER PRIMARY KEY DEFAULT nextval('image_id_seq'),
    filename VARCHAR UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS ocr_texts (
    image_id INTEGER,
    ocr_model VARCHAR,
    ocr_text VARCHAR,
    parse_timestamp TIMESTAMPTZ DEFAULT now(),
    FOREIGN KEY (image_id) REFERENCES imagefiles(id)
)
"""


def initiate_db(database: Path):
    """Initiate the database

    Args:
        database (Path): database
    """
    with duckdb.connect(database) as db:
        db.sql(DB_INIT)


def get_image_id(filename: Path, database: Path) -> int:
    """Retrieve image id from database based on filename.

    If the filename does not exist in the database, it will insert it instead.

    Args:
        filename (Path): filename
        database (Path): database

    Returns:
        int: image database ID number
    """
    query_string = f"SELECT id, filename FROM imagefiles WHERE filename = '{filename}';"
    with duckdb.connect(database) as db:
        res = db.execute(query=query_string)
        results = res.fetchall()

        # Image does not exist in DB yet
        if len(results) == 0:
            db.execute(f"INSERT INTO imagefiles(filename) VALUES ('{filename}');")
            image_id, _ = db.execute(query=query_string).fetchone()

        # Image already exists
        elif len(results) == 1:
            image_id, _ = results[0]
            logger.info(
                f"File {filename} already exists in database with id {image_id}"
            )

        # Image exists several times in DB
        else:
            logger.error(f"Image {filename} has multiple copies in database")
            raise SystemExit

    return image_id


def get_image_files(zip_archive: Path) -> List[Tuple[str, Image.Image]]:
    """Retrieve all image files from a zip archive and store them in a list.

    Args:
        zip_archive (Path): zip_archive

    Returns:
        List[Tuple[str, Image.Image]]: list with filenames and Image objects
    """
    images = []
    with zipfile.ZipFile(zip_archive, "r") as zf:
        member_names = zf.namelist()
        for mname in member_names:
            with zf.open(mname) as mfile:
                image = Image.open(io.BytesIO(mfile.read())).copy()
            images.append((mname, image))
    return images


def parse_tesseract(filename: str, image: Image.Image) -> dict:
    """Perform OCR with Tesseract, and structure for database entry.

    Args:
        filename (str): filename of the image file
        image (Image.Image): image

    Returns:
        dict: JSON-like object with filename, ocr_text, and ocr_model name
    """
    text = pytesseract.image_to_string(image)

    output = {"filename": filename, "ocr_model": "tesseract", "ocr_text": text}
    return output


def main(zip_archive: Path, database: Path, n_proc: int = 16):
    initiate_db(database)
    images = get_image_files(zip_archive=zip_archive)

    with multiprocessing.Pool(processes=n_proc) as pool:
        results = pool.starmap(parse_tesseract, images)

    prepped_results = [
        [
            get_image_id(item["filename"], database=database),
            item["ocr_model"],
            item["ocr_text"],
        ]
        for item in results
    ]

    with duckdb.connect(database) as db:
        db.executemany(
            "INSERT INTO ocr_texts(image_id, ocr_model, ocr_text) VALUES (?, ?, ?)",
            prepped_results,
        )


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
        help="output database file (DuckDB)",
    )

    args = parser.parse_args()
    main(zip_archive=args.zipfile, database=args.database)
