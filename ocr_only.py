from pathlib import Path
from argparse import ArgumentParser

import duckdb
from loguru import logger

from ipac_hybrid import tesseract_ocr, vlmocr_ocr

DB_INIT = """
CREATE SEQUENCE IF NOT EXISTS image_id_seq START 1;

CREATE TABLE IF NOT EXISTS imagefiles (
    id INTEGER PRIMARY KEY DEFAULT nextval('image_id_seq'),
    filename VARCHAR DISTINCT NOT NULL
);

CREATE TABLE IF NOT EXISTS ocr_texts (
    image_id INTEGER,
    ocr_model VARCHAR,
    ocr_text VARCHAR,
    parse_timestamp TIMESTAMPTZ DEFAULT now(),
    FOREIGN KEY image_id REFERENCES imagefiles(id)
)
"""


def initiate_db(database: Path):
    with duckdb.connect(database) as db:
        db.sql(DB_INIT)


def get_image_id(filename: str, database: Path) -> int:
    query_string = f"SELECT id, filename FROM imagefiles WHERE filename = '{filename}';"
    with duckdb.connect(database) as db:
        res = db.execute(query=query_string)
        results = res.fetchall()

        # Image already exists
        if len(results) == 1:
            image_id, _ = results[0]
            logger.info(f"File {filename} already exists in database with id {image_id}")
            return image_id

        # Image does not exist in DB yet
        elif len(results) == 0:
            db.execute(f"INSERT INTO imagefiles(filename) VALUES ('{filename}');")
            image_id, _ = db.execute(query=query_string).fetchone()
            return image_id

        # Image exists several times in DB
        else:
            logger.error(f"Image {filename} has multiple copies in database")
            raise SystemExit


def main(filename: Path, database: Path):
    initiate_db(database)
    tesseract_text = tesseract_ocr(filename)
    vlm_text = vlmocr_ocr(filename)
    image_id = get_image_id(filename=filename, database=database)
    with duckdb.connect(database) as db:
        db.execute(
                f"INSERT INTO ocr_texts(image_id, ocr_model, ocr_text) VALUES"
                f"({image_id}, 'tesseract', '{tesseract_text}'), "
                f"({image_id}, 'vlm', '{vlm_text}');"
                )













if __name__ == "__main__":
    parser = ArgumentParser(prog="libarary_cards_ocr")
    parser.add_argument("-f", "--filename", type=Path, required=True)
    parser.add_argument("-d", "--database", type=Path, required=True)

    args = parser.parse_args()
