"""Tesseract OCR of the typed text on a card, shared by ipac_litellm.py and ipac_hybrid.py.

The output is cached in a local duckdb (TESSERACT_CACHE_DB, default ocr_only.db), keyed by the
image file's sha256, so each image only goes through Tesseract once.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import threading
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

# Swedish, one uniform block of text, no dictionaries (they "correct" names and codes into ordinary words)
TESSERACT_OPTIONS = ["-l", "swe", "--psm", "6", "-c", "load_system_dawg=0", "-c", "load_freq_dawg=0"]

def run_tesseract(image_path=None, image_bytes=None):
    # Tesseract outputs UTF-8; decoded explicitly, as Windows would otherwise use cp1252 and garble å/ä/ö.
    # With image_bytes the image is passed on stdin, so nothing has to be written to disk
    try:
        result = subprocess.run(
            [find_tesseract(), image_path or "stdin", "-"] + TESSERACT_OPTIONS,
            input=image_bytes, capture_output=True, check=True
        )
    except subprocess.CalledProcessError as e:
        # e.g. Swedish language data (swe.traineddata) not installed
        raise RuntimeError(f"Tesseract failed: {e.stderr.decode('utf-8', 'replace').strip()}") from e
    return result.stdout.decode("utf-8").strip()

def tesseract_ocr(image_path):
    return run_tesseract(image_path=image_path)

def tesseract_ocr_bytes(image_bytes):
    return run_tesseract(image_bytes=image_bytes)

def image_hash(image_bytes):
    # cache key: sha256 of the image file, so renamed or moved images still hit
    return hashlib.sha256(image_bytes).hexdigest()

def open_tesseract_cache(db_path):
    # duckdb is only imported when the cache is used, so it isn't needed with USE_TESSERACT=false or no cache
    import duckdb
    connection = duckdb.connect(db_path)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS tesseract_ocr (
            image_hash VARCHAR PRIMARY KEY,
            image_name VARCHAR,
            ocr_text VARCHAR,
            created_at TIMESTAMP DEFAULT current_timestamp
        )
    """)
    return connection

def cache_lookup(connection, hash_value):
    row = connection.execute("SELECT ocr_text FROM tesseract_ocr WHERE image_hash = ?", [hash_value]).fetchone()
    return row[0] if row else None

def cache_store(connection, hash_value, image_name, text):
    connection.execute("INSERT INTO tesseract_ocr (image_hash, image_name, ocr_text) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                       [hash_value, image_name, text])

_cache_connection = None
# main.py --workers calls cached_tesseract_ocr from several threads; a DuckDB connection mustn't be used
# by two threads at once, so every use of it goes through this lock (Tesseract itself runs outside it)
_cache_lock = threading.Lock()

def tesseract_cache():
    global _cache_connection
    if _cache_connection is None:
        _cache_connection = open_tesseract_cache(tesseract_cache_db)
    return _cache_connection

def close_tesseract_cache():
    # writes all changes into the database file (no leftover .wal), so it can be copied right after the run
    global _cache_connection
    with _cache_lock:
        if _cache_connection is not None:
            _cache_connection.close()
            _cache_connection = None

def cached_tesseract_ocr(image_path):
    # Tesseract output is cached in a local duckdb (TESSERACT_CACHE_DB); delete the file after changing TESSERACT_OPTIONS
    if not tesseract_cache_db:
        return tesseract_ocr(image_path)
    with open(image_path, "rb") as f:
        hash_value = image_hash(f.read())
    with _cache_lock:
        text = cache_lookup(tesseract_cache(), hash_value)
    if text is None:
        text = tesseract_ocr(image_path)
        with _cache_lock:
            cache_store(tesseract_cache(), hash_value, os.path.splitext(os.path.basename(image_path))[0], text)
    return text
