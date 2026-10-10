import argparse
import concurrent.futures
import csv
import glob
import json
import os
import shutil
import tempfile
import time
import zipfile

import requests
from dotenv import load_dotenv

from ocr_tesseract import close_tesseract_cache

load_dotenv()

results_tsv = os.environ.get("RESULTS_TSV", "libris_results.tsv")
# Pause the batch every BATCH_PAUSE_EVERY cards for BATCH_PAUSE_SECONDS, to not exhaust the API (0 disables)
batch_pause_every = int(os.environ.get("BATCH_PAUSE_EVERY", "100"))
batch_pause_seconds = float(os.environ.get("BATCH_PAUSE_SECONDS", "30"))

confidence_labels = {
    "matched": "Matched",
    "possible": "Possible match",
    "no_match": "No match",
}

# (CSV column, card JSON field) in output order; the id column is the image name
csv_fields = [
    ("authors", "authors"),
    ("editors", "editors"),
    ("title", "title"),
    ("place_of_publication", "place_of_publication"),
    ("year", "year_of_publication"),
    ("edition", "edition"),
    ("source", "source_publication"),
    ("series", "series"),
    ("shelf", "shelf"),
    ("monograph", "monograph_card"),
    ("systematic", "systematic_card"),
    ("reference", "reference_card"),
    ("article_reference", "article_reference_card"),
    ("offprint", "offprint_card"),
    ("serial_publication", "serial_publication_card"),
    ("multipart_work", "multipart_work_card"),
    ("needs_review", "needs_review"),
    ("uncertain_fields", "uncertain_fields"),
    ("handwritten_fields", "handwritten_fields"),
]

def csv_value(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, list):
        return "; ".join(str(v) for v in value if v not in (None, ""))
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return int(value.lower() == "true")
    return value


def describe_match(match_result):
    confidence = match_result.get("confidence", "no_match")
    result_label = confidence_labels.get(confidence, confidence)

    match = match_result.get("match")
    candidate = match or match_result.get("closest_candidate")

    if candidate:
        citation = f"{candidate.get('title', '')} — {candidate.get('creator', '')}, {candidate.get('date', '')}"
        libris_id = candidate.get("identifier", "")
        score = match_result.get("score", "")
        notes = "" if match else "closest candidate, below confidence threshold"
    else:
        citation = ""
        libris_id = ""
        score = ""
        notes = match_result.get("reason", "")

    return result_label, citation, libris_id, score, notes


def load_backend(backend):
    if backend == "litellm":
        from ipac_litellm import litellm_ocr, vlm_model
        return litellm_ocr, vlm_model
    from ipac_hybrid import ollama_ocr, vlm_model
    return ollama_ocr, vlm_model


class LiveWriter:
    """CSV/TSV file that gets its header at creation and is flushed after every row,
    so the file can be followed during a batch and survives an interrupted run."""

    def __init__(self, path, header, delimiter=",", encoding="utf-8"):
        file_dir = os.path.dirname(path)
        if file_dir:
            os.makedirs(file_dir, exist_ok=True)
        self.path = path
        self.count = 0
        self.file = open(path, "w", encoding=encoding, newline="")
        self.writer = csv.writer(self.file, delimiter=delimiter)
        self.writer.writerow(header)
        self.file.flush()

    def writerow(self, row):
        self.writer.writerow(row)
        self.file.flush()
        self.count += 1

    def close(self):
        self.file.close()


def open_tsv():
    return LiveWriter(results_tsv, ["ipac_ID", "ipac_title", "ipac_year", "monograph_card", "vlm", "match_result", "libris_citation", "libris_ID", "score", "notes"], delimiter="\t")


def open_csv(csv_path):
    # utf-8-sig adds a BOM so Excel detects the encoding (å, ä, ö, ü etc.)
    return LiveWriter(csv_path, ["id"] + [column for column, _ in csv_fields], encoding="utf-8-sig")


def csv_row(name, card):
    return [name] + [csv_value(card.get(field)) for _, field in csv_fields]


def iter_images(img_dir, img_zip=None, tmp_dir=None):
    """Yields (label, image_path, is_temp) for each *.jpeg, from img_dir or, if given, from the zip file img_zip.
    Zip members are extracted one at a time to tmp_dir (in TMPDIR); the caller deletes each one once its card
    is done, to keep the file count low."""
    if not img_zip:
        for image_path in sorted(glob.glob(os.path.join(img_dir, "*.jpeg"))):
            yield image_path, image_path, False
        return

    with zipfile.ZipFile(img_zip) as zf:
        # skip folders and the "__MACOSX/._name.jpeg" metadata files macOS adds to zips
        members = sorted((m for m in zf.namelist()
                          if m.lower().endswith(".jpeg") and not m.startswith("__MACOSX/")
                          and not os.path.basename(m).startswith("._")),
                         key=os.path.basename)
        for member in members:
            image_path = os.path.join(tmp_dir, os.path.basename(member))
            with zf.open(member) as src, open(image_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            yield f"{img_zip}:{member}", image_path, True


def record_card(name, image_path, card, error, vlm_model, out_dir, libris_match, tsv, card_csv, card_db, match_card):
    """Stores one card's result: JSON file or card DB, TSV row, CSV row and optional Libris match.
    Always called from the main thread, so the files and databases are only written by one thread."""
    if isinstance(error, requests.exceptions.Timeout):
        print(f"  {name}: timeout, no response from the LLM API within the time limit, skipping card ({error})")
        tsv.writerow((name, "", "", "", vlm_model, "Error", "", "", "", f"OCR timed out: {error}"))
        return
    if error is not None:
        print(f"  {name}: OCR failed: {error}")
        tsv.writerow((name, "", "", "", vlm_model, "Error", "", "", "", f"OCR failed: {error}"))
        return

    if card_db:
        card_db.write(name, image_path, card, vlm_model)
    else:
        out_path = os.path.join(out_dir, f"{name}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(card, f, indent=2, ensure_ascii=False)

    title = card.get("title") or card.get("main_heading") or ""
    year = card.get("year_of_publication") or ""
    monograph_card = card.get("monograph_card", "")
    card_vlm = card.get("vlm", vlm_model)

    if card.get("error"):
        tsv.writerow((name, title, year, monograph_card, card_vlm, "Error", "", "", "", f"OCR returned no parseable JSON: {card.get('raw', '')[:200]}"))
        return

    if card_csv:
        card_csv.writerow(csv_row(name, card))

    if not libris_match:
        tsv.writerow((name, title, year, monograph_card, card_vlm, "Not matched", "", "", "", "Libris matching disabled"))
        return

    try:
        match_result = match_card(card)
    except Exception as e:
        print(f"  {name}: Libris match failed: {e}")
        tsv.writerow((name, title, year, monograph_card, card_vlm, "Error", "", "", "", f"Libris match failed: {e}"))
        return

    result_label, citation, libris_id, score, notes = describe_match(match_result)
    print(f"  {name}: {result_label}: {citation}")
    tsv.writerow((name, title, year, monograph_card, card_vlm, result_label, citation, libris_id, score, notes))


def process_images(img_dir, out_dir, backend, libris_match, tsv, card_csv=None, img_zip=None, card_db=None, workers=1):
    ocr, vlm_model = load_backend(backend)
    match_card = None
    if libris_match:
        from libris_match import match_card

    if not card_db:
        os.makedirs(out_dir, exist_ok=True)

    # Only the OCR/VLM call runs in the worker threads; results are recorded here, in the main thread.
    # At most 2 x workers cards are in flight, so a zip isn't extracted all at once.
    pending = {}  # future -> (name, image_path, is_temp)

    def record_done(wait_for):
        done, _ = concurrent.futures.wait(pending, return_when=wait_for)
        for future in done:
            name, image_path, is_temp = pending.pop(future)
            error = future.exception()
            card = None if error else future.result()
            record_card(name, image_path, card, error, vlm_model, out_dir, libris_match, tsv, card_csv, card_db, match_card)
            if is_temp:
                os.remove(image_path)

    with tempfile.TemporaryDirectory(prefix="ipac2libris_") as tmp_dir:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        try:
            for i, (label, image_path, is_temp) in enumerate(iter_images(img_dir, img_zip, tmp_dir)):
                if i > 0 and batch_pause_every > 0 and batch_pause_seconds > 0 and i % batch_pause_every == 0:
                    print(f"Submitted {i} cards, pausing {batch_pause_seconds:g} seconds...")
                    time.sleep(batch_pause_seconds)
                while len(pending) >= 2 * workers:
                    record_done(concurrent.futures.FIRST_COMPLETED)

                name = os.path.splitext(os.path.basename(image_path))[0]
                print(f"Processing {label}...")
                pending[pool.submit(ocr, image_path)] = (name, image_path, is_temp)

            while pending:
                record_done(concurrent.futures.FIRST_COMPLETED)
        finally:
            # on Ctrl+C or an error: drop the queued cards, wait for the ones already being processed,
            # and still record those that finished, so their work isn't lost
            pool.shutdown(wait=True, cancel_futures=True)
            for future in [f for f in pending if f.cancelled()]:
                pending.pop(future)
            if pending:
                record_done(concurrent.futures.ALL_COMPLETED)


def parse_args():
    parser = argparse.ArgumentParser(description="OCR IPAC catalog cards and optionally match them against Libris.")
    parser.add_argument("--libris_match", type=int, choices=[0, 1], default=0,
                        help="1 = match each card against Libris, 0 = OCR only (default: 0)")
    parser.add_argument("--img_dir", default=os.environ.get("IMG_DIR", "img"),
                        help="Directory with the input card images (*.jpeg) (default: IMG_DIR from env, else img)")
    parser.add_argument("--img_zip",
                        help="Zip file with the input card images (*.jpeg), read instead of --img_dir (default: none)")
    parser.add_argument("--json_output", default="./output",
                        help="Directory for the per-card JSON files (default: ./output)")
    parser.add_argument("--json_db",
                        help="Write the card records to this DuckDB file (table cards, one row per card) instead of "
                             "JSON files in --json_output (default: JSON files)")
    parser.add_argument("--csv",
                        help="Write selected card fields to this CSV file (default: no CSV)")
    parser.add_argument("--workers", type=int, default=1,
                        help="Number of cards sent to the OCR/VLM backend in parallel (default: 1)")
    parser.add_argument("--backend", choices=["ollama", "litellm"], default="ollama",
                        help="OCR/VLM backend (default: ollama)")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    tsv = open_tsv()
    card_csv = open_csv(args.csv) if args.csv else None
    card_db = None
    if args.json_db:
        from card_db import CardDB
        card_db = CardDB(args.json_db)
    try:
        process_images(args.img_dir, args.json_output, args.backend, args.libris_match, tsv, card_csv, args.img_zip, card_db, args.workers)
    finally:
        tsv.close()
        print(f"\nWrote {tsv.count} rows to {tsv.path}")
        if card_csv:
            card_csv.close()
            print(f"Wrote {card_csv.count} rows to {card_csv.path}")
        if card_db:
            card_db.close()
            print(f"Wrote {card_db.count} cards to {card_db.path}")
        close_tesseract_cache()
