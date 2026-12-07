"""Reads the first sheet of an xlsx with the rows to update (the sheet "Selected for update" of safe_matches.py, saved
as a workbook of its own, with rows removed by hand) and writes a Libris holding (JSON-LD) per row to --outdir, as
<card id>.json. Every row of the sheet is sent; the columns are found by their headings ("Card id", "Libris id", ...).

Each holding is also POSTed to LIBRIS_EP/data (as LIBRIS_SIGEL). A 201 (the new holding's URL in the
Location header) is logged to --output-log, anything else to --error-log, as are libris_ids that could not be looked
up. Cards already in --output-log (same id and libris_id) are skipped, so a rerun does not create duplicate holdings.
Cards in --skip (a text file with one card id per line) are left out. With --pause the script waits that many seconds
after every --pause-every (default 100) processed rows, i.e. rows looked up in Libris (and sent).
With --no-json-files no .json files are written, only the logs (in --outdir unless --output-log and --error-log
say otherwise). With --dry-run nothing is sent to Libris (and nothing is logged).
"""

import argparse
import csv
import functools
import json
import os
import sys
import time
from datetime import datetime
from urllib.parse import urlsplit

import openpyxl
import requests
from dotenv import load_dotenv

load_dotenv()

# Libris API client (Basic auth) for the bearer token; staging unless LIBRIS_TOKEN_URL says otherwise
TOKEN_URL = os.environ.get("LIBRIS_TOKEN_URL", "https://login-stg.libris.kb.se/oauth/token")
LIBRIS_UID = os.environ.get("LIBRIS_UID", "")
LIBRIS_PW = os.environ.get("LIBRIS_PW", "")
# Libris API (e.g. https://libris-stg.kb.se) and the sigel the holdings are created for
LIBRIS_EP = os.environ.get("LIBRIS_EP", "").rstrip("/")
LIBRIS_SIGEL = os.environ.get("LIBRIS_SIGEL", "Zipa")

USER_AGENT = os.environ.get("LIBRIS_USER_AGENT", "ipac2libris/1.0")
# heldBy: always the production library URL, also when testing against staging
LIBRARY_URL = "https://libris.kb.se/library/{}"
OUTPUT_COLUMNS = ["id", "title", "libris_id", "libris_redir", "new_holding", "timestamp", "http_status_code"]
ERROR_COLUMNS = ["id", "title", "libris_id", "timestamp", "http_status_code", "http_error_message"]
# the headings of the sheet "Selected for update" (safe_matches.py) -> the fields used here
FIELDS = {"Card id": "id", "Title (card)": "title", "Libris id": "libris_id", "shelfMark": "shelfMark",
          "shelfLabel": "shelfLabel", "Serial holdings": "serial_holdings"}
REQUIRED = ("Card id", "Libris id")
NOTES = ["Maskinellt genererat bestånd. Annan upplaga eller del kan finnas.", "Projekt Chalmers Katalog -65"]

session = requests.Session()
session.headers["User-Agent"] = USER_AGENT


def bearer_token():
    """An access token from the Libris login service (OAuth client credentials); exits if none is returned."""
    if not (LIBRIS_UID and LIBRIS_PW):
        sys.exit("libris_uid and libris_pw must be set in .env")
    try:
        response = requests.post(TOKEN_URL, params={"grant_type": "client_credentials"},
                                 auth=(LIBRIS_UID, LIBRIS_PW), headers={"User-Agent": USER_AGENT}, timeout=30)
        response.raise_for_status()
        token = response.json()["access_token"]
    except (requests.RequestException, ValueError, KeyError) as e:
        # the response body is not printed, it could hold credentials
        sys.exit(f"Could not get a Libris token from {TOKEN_URL}: {type(e).__name__} {e}")
    print(f"Got a Libris token from {TOKEN_URL}", file=sys.stderr)
    return token


def post_holding(token, payload):
    """POSTs a holding to LIBRIS_EP/data: (HTTP status, the new holding's URL) on 201, otherwise
    (HTTP status or "" when there was no response, the error message)."""
    try:
        response = session.post(f"{LIBRIS_EP}/data", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                headers={"Authorization": f"Bearer {token}",
                                         "Content-Type": "application/ld+json",
                                         "XL-Active-Sigel": LIBRIS_SIGEL},
                                timeout=60)
    except requests.RequestException as e:
        return "", f"{type(e).__name__}: {e}"
    if response.status_code == 201:
        return 201, response.headers.get("Location", "")
    return response.status_code, " ".join(response.text.split())[:500] or response.reason


def endpoint_url(libris_id):
    """libris_id on the LIBRIS_EP server, e.g. https://libris.kb.se/bib/485167 -> https://libris-stg.kb.se/bib/485167
    when testing against staging, so the holding is linked to the record there; unchanged when it already matches
    or LIBRIS_EP is not set."""
    if not LIBRIS_EP:
        return libris_id
    ep, url = urlsplit(LIBRIS_EP), urlsplit(libris_id)
    if (url.scheme, url.netloc) == (ep.scheme, ep.netloc):
        return libris_id
    return url._replace(scheme=ep.scheme, netloc=ep.netloc).geturl()


@functools.cache
def redirect_url(libris_id):
    """(the Location the Libris URL redirects to, HTTP status, error message); the URL is "" if it does not
    redirect or the request fails."""
    try:
        # not followed: the first redirect is the one we want
        response = session.head(libris_id, allow_redirects=False, timeout=30)
    except requests.RequestException as e:
        print(f"  {libris_id}: request failed ({type(e).__name__})", file=sys.stderr)
        return "", "", f"libris_id lookup failed: {type(e).__name__}"
    if not response.is_redirect:
        print(f"  {libris_id}: HTTP {response.status_code}, no redirect", file=sys.stderr)
        return "", response.status_code, "libris_id lookup: no redirect"
    # some records redirect to http://
    location = response.headers.get("Location", "")
    return ("https://" + location[len("http://"):] if location.startswith("http://") else location,
            response.status_code, "")


def log_writer(path, columns):
    """(file, csv writer) appending to path; the header is written when the file is new or empty."""
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    f = open(path, "a", encoding="utf-8", newline="")
    writer = csv.writer(f)
    if new:
        writer.writerow(columns)
    return f, writer


def already_created(path):
    """(id, libris_id) of the holdings already created according to the output log."""
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8", newline="") as f:
        return {(row["id"], row["libris_id"]) for row in csv.DictReader(f) if row.get("http_status_code") == "201"}


def timestamp():
    return datetime.now().isoformat(timespec="seconds")


def text(value):
    """A cell value as text: the xlsx stores numeric strings as numbers (card id 35, shelfMark 761)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def read_rows(path):
    """(sheet name, the rows of the first sheet as dicts with the keys of FIELDS, all values text); exits if a
    required column is missing."""
    wb = openpyxl.load_workbook(path, read_only=True)
    sheet = wb.worksheets[0].title
    values = wb.worksheets[0].iter_rows(values_only=True)
    headings = [text(h) for h in next(values, [])]
    for column in REQUIRED:
        if column not in headings:
            sys.exit(f"{path}, sheet '{sheet}' has no column '{column}'")
    index = {field: headings.index(heading) for heading, field in FIELDS.items() if heading in headings}
    rows = [{field: text(row[i]) for field, i in index.items()} for row in values if any(v is not None for v in row)]
    wb.close()
    return sheet, rows


def read_skiplist(path):
    """The card ids in a text file, one per line; blank lines and # comments are ignored."""
    with open(path, encoding="utf-8-sig") as f:
        return {line.split("#")[0].strip() for line in f} - {""}


def holding(row, record_url, library):
    """The holding JSON-LD for one CSV row; empty fields are left out."""
    library_ref = {"@id": LIBRARY_URL.format(library)}
    component = {"@type": "Item", "heldBy": library_ref}
    if row.get("shelfMark", "").strip():
        component["shelfMark"] = {"@type": "ShelfMark", "label": [row["shelfMark"].strip()]}
    if row.get("shelfLabel", "").strip():
        component["shelfLabel"] = row["shelfLabel"].strip()
    component["cataloguersNote"] = [row["id"]]
    component["hasNote"] = [{"@type": "Note", "label": NOTES}]

    item = {"@id": "https://id.kb.se/TEMPID#it", "@type": "Item", "heldBy": library_ref,
            "itemOf": {"@id": record_url + "#it"}}
    # the card's holdings lines joined into one line
    serial_holdings = " ".join((row.get("serial_holdings") or "").split())
    if serial_holdings:
        item["marc:hasTextualHoldingsBasicBibliographicUnit"] = [
            {"@type": "marc:TextualHoldingsBasicBibliographicUnit", "marc:textualString": serial_holdings}]
    item["hasComponent"] = [component]

    return {"@context": "/context.jsonld",
            "@graph": [{"@id": "https://id.kb.se/TEMPID", "@type": "Record",
                        "mainEntity": {"@id": "https://id.kb.se/TEMPID#it"}},
                       item]}


def main():
    parser = argparse.ArgumentParser(description="Write a Libris holding (JSON-LD) per row of a safe_matches xlsx.")
    parser.add_argument("--xlsx", required=True,
                        help="xlsx with the rows to update on its first sheet, in the columns of safe_matches.py")
    parser.add_argument("--outdir", required=True,
                        help="directory to write the <card id>.json files to, and the logs (unless given)")
    parser.add_argument("--no-json-files", dest="json_files", action="store_false",
                        help="do not write the <card id>.json files, only the logs")
    parser.add_argument("--library", default=LIBRIS_SIGEL,
                        help=f"sigel of the holding library (default: LIBRIS_SIGEL in .env, now {LIBRIS_SIGEL})")
    parser.add_argument("--dry-run", action="store_true",
                        help="only write the holdings to --outdir, nothing is POSTed to LIBRIS_EP/data")
    parser.add_argument("--pause", type=float, default=0,
                        help="seconds to wait after every --pause-every processed rows (default 0: no pause)")
    parser.add_argument("--pause-every", type=int, default=100, help="rows between the pauses (default 100)")
    parser.add_argument("--skip", help="text file with card ids to leave out, one per line (e.g. utils/skiplist.txt)")
    parser.add_argument("--output-log", help="CSV log of the holdings created (201) "
                                             "(default: <outdir>/output.csv); appended to")
    parser.add_argument("--error-log", help="CSV log of the failed POSTs and lookups "
                                            "(default: <outdir>/error.csv); appended to")
    args = parser.parse_args()
    args.send = not args.dry_run
    if args.send and not LIBRIS_EP:
        parser.error("LIBRIS_EP must be set in .env (or use --dry-run)")
    if args.dry_run and not args.json_files:
        parser.error("--dry-run with --no-json-files would do nothing")
    if args.pause < 0 or args.pause_every < 1:
        parser.error("--pause must be >= 0 and --pause-every >= 1")
    sheet, rows = read_rows(args.xlsx)
    skip = read_skiplist(args.skip) if args.skip else set()
    if skip:
        print(f"{len(skip)} card ids to skip in {args.skip}; "
              f"{sum(r['id'] in skip for r in rows)} rows of them in the sheet", file=sys.stderr)
    print(f"Read {len(rows)} rows from {args.xlsx}, sheet '{sheet}'", file=sys.stderr)
    os.makedirs(args.outdir, exist_ok=True)
    token = bearer_token()  # before the file is processed: no point in building holdings that cannot be sent

    written = skipped = failed = sent = done = skip_listed = processed = 0
    created = set()
    if args.send:
        output_log = args.output_log or os.path.join(args.outdir, "output.csv")
        error_log = args.error_log or os.path.join(args.outdir, "error.csv")
        created = already_created(output_log)  # read before the log is opened for appending
        output_file, output_writer = log_writer(output_log, OUTPUT_COLUMNS)
        error_file, error_writer = log_writer(error_log, ERROR_COLUMNS)
    used = set()  # file names written in this run (a rerun overwrites the files)
    for row in rows:
        if row["id"] in skip:
            skip_listed += 1
            continue
        libris_id = row["libris_id"]
        if not libris_id:
            skipped += 1
            continue
        if (row["id"], libris_id) in created:
            done += 1  # created in an earlier run
            continue
        # looked up on the LIBRIS_EP server: the redirect is then that server's record URL
        # rows that reach Libris (lookup and POST); the pause comes before the next one, not after the last row
        if args.pause and processed and processed % args.pause_every == 0:
            print(f"{processed} rows processed, pausing {args.pause:g} s", file=sys.stderr)
            time.sleep(args.pause)
        processed += 1
        record_url, status, message = redirect_url(endpoint_url(libris_id))
        if not record_url:
            failed += 1
            if args.send:
                error_writer.writerow([row["id"], row.get("title", ""), libris_id, timestamp(), status, message])
                error_file.flush()
            continue
        payload = holding(row, record_url, args.library)
        if args.json_files:
            # a card can have several rows (e.g. tier 1a for two editions): <card id>_2.json, ...
            name, n = row["id"], 1
            while (f"{name}_{n}" if n > 1 else name) in used:
                n += 1
            name = f"{name}_{n}" if n > 1 else name
            used.add(name)
            with open(os.path.join(args.outdir, f"{name}.json"), "w", encoding="utf-8") as out:
                json.dump(payload, out, ensure_ascii=False, indent=2)
        written += 1
        if args.send:
            status, result = post_holding(token, payload)
            if status == 201:
                output_writer.writerow([row["id"], row.get("title", ""), libris_id, record_url, result,
                                        timestamp(), status])
                output_file.flush()
                sent += 1
            else:
                error_writer.writerow([row["id"], row.get("title", ""), libris_id, timestamp(), status, result])
                error_file.flush()
                print(f"  {row['id']}: POST failed, HTTP {status or '-'} {result}", file=sys.stderr)
        if written % 100 == 0:
            print(f"{written} holdings built", file=sys.stderr)

    print(f"Built {written} holdings" + (f", written to {args.outdir}" if args.json_files else " (no .json files)")
          + f"; {skipped} rows skipped (no Libris id), "
          f"{skip_listed} rows in --skip left out, "
          f"{failed} lookups failed", file=sys.stderr)
    if args.send:
        output_file.close()
        error_file.close()
        if done:
            print(f"{done} cards skipped, already in {output_log}", file=sys.stderr)
        print(f"Sent {sent} of {written} holdings to {LIBRIS_EP}/data as {LIBRIS_SIGEL}; "
              f"created: {output_log}, errors: {error_log}", file=sys.stderr)


if __name__ == "__main__":
    main()
