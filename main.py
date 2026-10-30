import argparse
import concurrent.futures
import csv
import datetime
import glob
import json
import os
import re
import shutil
import tempfile
import time
import zipfile

import requests
from dotenv import load_dotenv

from catalog_card import IpacCatalogCard, QUALITY_FIELDS
from utils.ocr_tesseract import close_tesseract_cache

load_dotenv()

# empty = no results TSV
results_tsv = os.environ.get("RESULTS_TSV", "results.tsv").strip()
# Pause the batch every BATCH_PAUSE_EVERY cards for BATCH_PAUSE_SECONDS, to not exhaust the API (0 disables)
batch_pause_every = int(os.environ.get("BATCH_PAUSE_EVERY", "100"))
batch_pause_seconds = float(os.environ.get("BATCH_PAUSE_SECONDS", "30"))

# CSV columns follow the IpacCatalogCard fields, with needs_review (set in code) before the quality fields;
# the id column is the image name; tokens_sent/tokens_received (all LLM requests for the card) are set by the backend
csv_fields = [name for name in IpacCatalogCard.model_fields if name not in QUALITY_FIELDS] + ["needs_review", *QUALITY_FIELDS, "tokens_sent", "tokens_received"]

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


def load_backend(backend):
    if backend == "vllm":
        from ipac_vllm import vllm_ocr, vlm_model
        return vllm_ocr, vlm_model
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
    return LiveWriter(results_tsv, ["ipac_ID", "ipac_title", "ipac_year", "monograph_card", "vlm", "status", "notes"], delimiter="\t")


def open_error_log(log_path):
    return LiveWriter(log_path, ["id", "timestamp", "error_type", "message"], encoding="utf-8-sig")


def error_message(error):
    """The most useful text for an exception: for an HTTP error the API's own message from the response body
    (e.g. "Failed to load image: cannot identify image file") rather than just "400 Client Error", on one line."""
    message = str(error)
    response = getattr(error, "response", None)
    if response is not None and response.text:
        message = response.text
        try:
            body_error = response.json().get("error")
            message = body_error.get("message", message) if isinstance(body_error, dict) else str(body_error or message)
        except ValueError:
            pass
    return " ".join(message.split())


def open_csv(csv_path):
    # utf-8-sig adds a BOM so Excel detects the encoding (å, ä, ö, ü etc.)
    return LiveWriter(csv_path, ["id"] + csv_fields, encoding="utf-8-sig")


class JsonOutput:
    """Per-card JSON files, written to a directory or, if the path ends in .zip, added one at a time to that zip.
    An existing zip is added to, not overwritten: done holds the cards already in it, which are skipped, so an
    interrupted batch can be resumed. The zip is reopened for every card, so its index is always written and the
    zip stays readable even if the run is killed."""
    def __init__(self, path):
        self.path = path
        self.is_zip = path.lower().endswith(".zip")
        self.done = set()
        if not self.is_zip:
            os.makedirs(path, exist_ok=True)
            return
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if os.path.exists(path):
            try:
                with zipfile.ZipFile(path) as zf:
                    self.done = {os.path.splitext(n)[0] for n in zf.namelist()}
            except zipfile.BadZipFile:
                raise SystemExit(f"{path} is not a readable zip file; repair it (zip -FF) or choose another name")

    def write(self, name, data):
        text = json.dumps(data, indent=2, ensure_ascii=False)
        if self.is_zip:
            with zipfile.ZipFile(self.path, "a", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(f"{name}.json", text)
            self.done.add(name)
        else:
            with open(os.path.join(self.path, f"{name}.json"), "w", encoding="utf-8") as f:
                f.write(text)


def json_record(card):
    """The per-card JSON file: title, author (authors, else editors, joined with "; ") and one edition with
    place (compact string, else as written) and year (first 4-digit year as an integer)."""
    names = card.get("authors") or card.get("editors") or []
    year = re.search(r"\d{4}", card.get("year_of_publication") or "")
    return {
        "title": card.get("title"),
        "author": "; ".join(names) or None,
        "editions": [{
            "placeOfPublication": card.get("place_of_publication_compact_string") or card.get("place_of_publication"),
            "yearOfPublication": int(year.group()) if year else None,
        }],
    }


def csv_row(name, card):
    return [name] + [csv_value(card.get(field)) for field in csv_fields]


def iter_images(img_dir, img_zip=None, tmp_dir=None, skip=()):
    """Yields (label, image_path, is_temp) for each *.jpeg, from img_dir or, if given, from the zip file img_zip,
    except the images whose name (without .jpeg) is in skip.
    Zip members are extracted one at a time to tmp_dir (in TMPDIR); the caller deletes each one once its card
    is done, to keep the file count low."""
    def skipped(path):
        return os.path.splitext(os.path.basename(path))[0] in skip

    if not img_zip:
        for image_path in sorted(glob.glob(os.path.join(img_dir, "*.jpeg"))):
            if not skipped(image_path):
                yield image_path, image_path, False
        return

    with zipfile.ZipFile(img_zip) as zf:
        # skip folders and the "__MACOSX/._name.jpeg" metadata files macOS adds to zips
        members = sorted((m for m in zf.namelist()
                          if m.lower().endswith(".jpeg") and not m.startswith("__MACOSX/")
                          and not os.path.basename(m).startswith("._")),
                         key=os.path.basename)
        for member in members:
            if skipped(member):
                continue
            image_path = os.path.join(tmp_dir, os.path.basename(member))
            with zf.open(member) as src, open(image_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            yield f"{img_zip}:{member}", image_path, True


def record_card(name, image_path, card, error, vlm_model, json_output, tsv, card_csv, card_db, error_log):
    """Stores one card's result: JSON file or card DB, TSV row, CSV row and, for a failed card, an error log row.
    Always called from the main thread, so the files and databases are only written by one thread."""
    def log_error(error_type, message):
        if error_log:
            error_log.writerow((name, datetime.datetime.now().isoformat(timespec="seconds"), error_type, message))

    def tsv_row(*row):
        if tsv:
            tsv.writerow(row)

    if isinstance(error, requests.exceptions.Timeout):
        print(f"  {name}: timeout, no response from the LLM API within the time limit, skipping card ({error})")
        tsv_row(name, "", "", "", vlm_model, "Error", f"OCR timed out: {error}")
        log_error(type(error).__name__, error_message(error))
        return
    if error is not None:
        message = error_message(error)
        print(f"  {name}: OCR failed: {message}")
        tsv_row(name, "", "", "", vlm_model, "Error", f"OCR failed: {message}")
        status = getattr(getattr(error, "response", None), "status_code", None)
        log_error(f"{type(error).__name__} {status}" if status else type(error).__name__, message)
        return

    if card_db:
        card_db.write(name, image_path, card, vlm_model)
    if json_output:
        if not card.get("error"):
            json_output.write(name, json_record(card))
        elif not json_output.is_zip:
            # a card in the zip is skipped on a rerun, so unparseable cards are left out of it to be retried
            json_output.write(name, card)

    title = card.get("title") or card.get("main_heading") or ""
    year = card.get("year_of_publication") or ""
    monograph_card = card.get("monograph_card", "")
    card_vlm = card.get("vlm", vlm_model)

    if card.get("error"):
        tsv_row(name, title, year, monograph_card, card_vlm, "Error", f"OCR returned no parseable JSON: {card.get('raw', '')[:200]}")
        log_error("ParseError", f"OCR returned no parseable JSON: {' '.join(card.get('raw', '').split())[:200]}")
        return

    if card_csv:
        card_csv.writerow(csv_row(name, card))

    tsv_row(name, title, year, monograph_card, card_vlm, "OK", "")


def process_images(img_dir, json_output, backend, tsv, card_csv=None, img_zip=None, card_db=None, workers=1, error_log=None):
    ocr, vlm_model = load_backend(backend)

    skip = json_output.done if json_output else set()
    if skip:
        print(f"Skipping {len(skip)} cards already in {json_output.path}")

    # Only the OCR/VLM call runs in the worker threads; results are recorded here, in the main thread.
    # At most 2 x workers cards are in flight, so a zip isn't extracted all at once.
    pending = {}  # future -> (name, image_path, is_temp)

    def record_done(wait_for):
        done, _ = concurrent.futures.wait(pending, return_when=wait_for)
        for future in done:
            name, image_path, is_temp = pending.pop(future)
            error = future.exception()
            card = None if error else future.result()
            record_card(name, image_path, card, error, vlm_model, json_output, tsv, card_csv, card_db, error_log)
            if is_temp:
                os.remove(image_path)

    with tempfile.TemporaryDirectory(prefix="ipac2libris_") as tmp_dir:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        try:
            for i, (label, image_path, is_temp) in enumerate(iter_images(img_dir, img_zip, tmp_dir, skip)):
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
    parser = argparse.ArgumentParser(description="OCR IPAC catalog cards into structured records.")
    parser.add_argument("--img_dir", default=os.environ.get("IMG_DIR", "img"),
                        help="Directory with the input card images (*.jpeg) (default: IMG_DIR from env, else img)")
    parser.add_argument("--img_zip",
                        help="Zip file with the input card images (*.jpeg), read instead of --img_dir (default: none)")
    parser.add_argument("--json_output",
                        help="Directory for the per-card JSON files, or a zip file (path ending in .zip, e.g. ./outfiles/1-100.zip) "
                             "they are added to; can be combined with --json_db (default: ./output, or none if --json_db is given)")
    parser.add_argument("--json_db",
                        help="Write the card records to this DuckDB file (table cards, one row per card); without "
                             "--json_output no JSON files are written (default: no DB)")
    parser.add_argument("--csv",
                        help="Write selected card fields to this CSV file (default: no CSV)")
    parser.add_argument("--workers", type=int, default=1,
                        help="Number of cards sent to the OCR/VLM backend in parallel (default: 1)")
    parser.add_argument("--backend", choices=["ollama", "vllm"], default="ollama",
                        help="OCR/VLM backend (default: ollama)")
    parser.add_argument("--error_log",
                        help="Write one row per failed card (id, timestamp, error_type, message) to this CSV file, "
                             "e.g. error_261020.log (default: no error log)")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    tsv = open_tsv() if results_tsv else None
    card_csv = open_csv(args.csv) if args.csv else None
    error_log = open_error_log(args.error_log) if args.error_log else None
    card_db = json_output = None
    if args.json_db:
        from card_db import CardDB
        card_db = CardDB(args.json_db)
    if args.json_output or not args.json_db:
        json_output = JsonOutput(args.json_output or "./output")
    try:
        process_images(args.img_dir, json_output, args.backend, tsv, card_csv, args.img_zip, card_db, args.workers, error_log)
    finally:
        print()
        if tsv:
            tsv.close()
            print(f"Wrote {tsv.count} rows to {tsv.path}")
        if card_csv:
            card_csv.close()
            print(f"Wrote {card_csv.count} rows to {card_csv.path}")
        if error_log:
            error_log.close()
            print(f"Wrote {error_log.count} errors to {error_log.path}")
        if card_db:
            card_db.close()
            print(f"Wrote {card_db.count} cards to {card_db.path}")
        close_tesseract_cache()
