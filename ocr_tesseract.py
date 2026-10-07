"""Tesseract OCR of the typed text on a card, shared by ipac_litellm.py and ipac_hybrid.py.

The output is cached in a local duckdb (TESSERACT_CACHE_DB, default ocr_only.db), keyed by the
image file's sha256, so each image only goes through Tesseract once.
"""

import hashlib
import os
import shutil
import subprocess
import sys
from dotenv import load_dotenv

load_dotenv()

# local duckdb cache for Tesseract output, reused on later runs (empty = no cache)
tesseract_cache_db = os.environ.get("TESSERACT_CACHE_DB", "ocr_only.db")

def find_tesseract():
    # TESSERACT_CMD overrides; otherwise PATH, then the default Windows install dirs (the installer doesn't add it to PATH):
    # Program Files for "install for all users", %LOCALAPPDATA% (with or without Programs) for "install just for me"
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    candidates = [os.environ.get("TESSERACT_CMD"), shutil.which("tesseract"),
                  os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tesseract-OCR", "tesseract.exe"),
                  os.path.join(local_app_data, "Tesseract-OCR", "tesseract.exe") if local_app_data else None,
                  os.path.join(local_app_data, "Programs", "Tesseract-OCR", "tesseract.exe") if local_app_data else None]
    for cmd in candidates:
        if cmd and os.path.isfile(cmd):
            return cmd
    tried = "\n  ".join(repr(c) for c in candidates if c)
    sys.exit("Tesseract not found. Install it, add it to PATH or set TESSERACT_CMD in .env "
             f"(or set USE_TESSERACT=false). Tried:\n  {tried}")

def tesseract_ocr(image_path):
    # Tesseract outputs UTF-8; without an explicit encoding Windows decodes it as cp1252 and garbles å/ä/ö
    try:
        result = subprocess.run(
            [find_tesseract(), image_path, "-", "-l", "swe", "--psm", "6",
             "-c", "load_system_dawg=0", "-c", "load_freq_dawg=0"],
            capture_output=True, text=True, encoding="utf-8", check=True
        )
    except subprocess.CalledProcessError as e:
        # e.g. Swedish language data (swe.traineddata) not installed
        raise RuntimeError(f"Tesseract failed: {e.stderr.strip()}") from e
    return result.stdout.strip()

_cache_connection = None

def tesseract_cache():
    # duckdb is only imported when the cache is used, so it isn't needed with USE_TESSERACT=false or no cache
    global _cache_connection
    if _cache_connection is None:
        import duckdb
        _cache_connection = duckdb.connect(tesseract_cache_db)
        _cache_connection.execute("""
            CREATE TABLE IF NOT EXISTS tesseract_ocr (
                image_hash VARCHAR PRIMARY KEY,  -- sha256 of the image file, so renamed or moved images still hit
                image_name VARCHAR,
                ocr_text VARCHAR,
                created_at TIMESTAMP DEFAULT current_timestamp
            )
        """)
    return _cache_connection

def cached_tesseract_ocr(image_path):
    # Tesseract output is cached in a local duckdb (TESSERACT_CACHE_DB); delete the file after changing the Tesseract options
    if not tesseract_cache_db:
        return tesseract_ocr(image_path)
    with open(image_path, "rb") as f:
        image_hash = hashlib.sha256(f.read()).hexdigest()
    row = tesseract_cache().execute("SELECT ocr_text FROM tesseract_ocr WHERE image_hash = ?", [image_hash]).fetchone()
    if row:
        return row[0]
    text = tesseract_ocr(image_path)
    image_name = os.path.splitext(os.path.basename(image_path))[0]
    tesseract_cache().execute("INSERT INTO tesseract_ocr (image_hash, image_name, ocr_text) VALUES (?, ?, ?)",
                              [image_hash, image_name, text])
    return text
