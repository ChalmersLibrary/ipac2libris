"""Stores the card records in a local DuckDB, one row per processed card, instead of one JSON file per card.

The columns follow the fields of IpacCatalogCard (catalog_card.py); a field added later gets its column
added automatically. Every row also keeps the complete record as JSON (card_json). Re-running a card adds
a new row, so earlier results are kept; see README for a query that picks the newest row per card.
"""

import hashlib
import json
import typing

import duckdb

from catalog_card import IpacCatalogCard


def duckdb_type(annotation):
    # List[str] -> VARCHAR[], bool -> BOOLEAN, Optional[str] and anything else -> VARCHAR
    if typing.get_origin(annotation) in (list, typing.List):
        return "VARCHAR[]"
    if annotation is bool:
        return "BOOLEAN"
    return "VARCHAR"


CARD_COLUMNS = {name: duckdb_type(field.annotation) for name, field in IpacCatalogCard.model_fields.items()}
# set in code by catalog_card.add_review_flag, not a model field
CARD_COLUMNS["needs_review"] = "BOOLEAN"


class CardDB:
    def __init__(self, path):
        self.path = path
        self.count = 0
        self.connection = duckdb.connect(path)
        self.connection.execute("CREATE SEQUENCE IF NOT EXISTS card_id_seq START 1")
        self.connection.execute("""
            CREATE TABLE IF NOT EXISTS cards (
                id INTEGER PRIMARY KEY DEFAULT nextval('card_id_seq'),
                image_id VARCHAR NOT NULL,     -- image name without extension, e.g. ipac09
                image_hash VARCHAR,            -- sha256 of the image file, same key as the Tesseract cache
                vlm VARCHAR,
                created_at TIMESTAMP DEFAULT current_timestamp,
                error VARCHAR,                 -- set when the model's answer could not be parsed
                card_json JSON                 -- the complete record
            )
        """)
        for name, column_type in CARD_COLUMNS.items():
            self.connection.execute(f'ALTER TABLE cards ADD COLUMN IF NOT EXISTS "{name}" {column_type}')

    def write(self, image_id, image_path, card, vlm):
        with open(image_path, "rb") as f:
            image_hash = hashlib.sha256(f.read()).hexdigest()
        names = ["image_id", "image_hash", "vlm", "error", "card_json"] + list(CARD_COLUMNS)
        values = [image_id, image_hash, card.get("vlm", vlm), card.get("error"), json.dumps(card, ensure_ascii=False)]
        values += [card.get(name) for name in CARD_COLUMNS]
        column_list = ", ".join(f'"{n}"' for n in names)
        placeholders = ", ".join("?" for _ in names)
        self.connection.execute(f"INSERT INTO cards ({column_list}) VALUES ({placeholders})", values)
        self.count += 1

    def close(self):
        self.connection.close()
