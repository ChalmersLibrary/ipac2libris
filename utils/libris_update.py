"""Reads an enhanced CSV (enhance_outfile.py --output-csv) line by line and writes a Libris holding (JSON-LD) per
matched record to --outdir, as <card id>.json.

The libris_id (e.g. https://libris.kb.se/bib/742515) is looked up to get the record URL it redirects to
(https://libris.kb.se/5ng220hh1z5g9x3), which the holding's itemOf points at. The lookup is made on the LIBRIS_EP
server (.env), e.g. https://libris-stg.kb.se/bib/742515 when testing against staging.

Only safe matches (safe_match = 1) are used, unless --all is given (then every row with a libris_id).

    python utils/libris_update.py --csv outfiles/10745672/00001_10000_enhanced.csv --outdir holdings/00001_10000

Each holding is also POSTed to LIBRIS_EP/data (as LIBRIS_SIGEL). A 201 (the new holding's URL in the
Location header) is logged to --output-log, anything else to --error-log, as are libris_ids that could not be looked
up. Cards already in --output-log (same id and libris_id) are skipped, so a rerun does not create duplicate holdings.
With --dry-run nothing is sent to Libris (and nothing is logged), the holdings are only written to --outdir.
"""

import argparse
import csv
import functools
import json
import os
import sys
from datetime import datetime
from urllib.parse import urlsplit

import requests
from dotenv import load_dotenv

load_dotenv()

# Libris API client (Basic auth) for the bearer token; staging unless LIBRIS_TOKEN_URL says otherwise
TOKEN_URL = os.environ.get("LIBRIS_TOKEN_URL", "https://login-stg.libris.kb.se/oauth/token")
LIBRIS_UID = os.environ.get("libris_uid") or os.environ.get("LIBRIS_UID", "")
LIBRIS_PW = os.environ.get("libris_pw") or os.environ.get("LIBRIS_PW", "")
# Libris API (e.g. https://libris-stg.kb.se) and the sigel the holdings are created for
LIBRIS_EP = os.environ.get("LIBRIS_EP", "").rstrip("/")
LIBRIS_SIGEL = os.environ.get("LIBRIS_SIGEL", "Zipa")

USER_AGENT = os.environ.get("LIBRIS_USER_AGENT", "ipac2libris/1.0")
# heldBy: always the production library URL, also when testing against staging
LIBRARY_URL = "https://libris.kb.se/library/{}"
OUTPUT_COLUMNS = ["id", "title", "libris_id", "libris_redir", "new_holding", "timestamp", "http_status_code"]
ERROR_COLUMNS = ["id", "title", "libris_id", "timestamp", "http_status_code", "http_error_message"]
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
    parser = argparse.ArgumentParser(description="Write a Libris holding (JSON-LD) per matched card in a CSV.")
    parser.add_argument("--csv", required=True, help="enhanced CSV with the columns id and libris_id")
    parser.add_argument("--outdir", required=True, help="directory to write the <card id>.json files to")
    parser.add_argument("--library", default=LIBRIS_SIGEL,
                        help=f"sigel of the holding library (default: LIBRIS_SIGEL in .env, now {LIBRIS_SIGEL})")
    parser.add_argument("--all", action="store_true", help="every row with a libris_id, not only safe matches")
    parser.add_argument("--dry-run", action="store_true",
                        help="only write the holdings to --outdir, nothing is POSTed to LIBRIS_EP/data")
    parser.add_argument("--output-log", help="CSV log of the holdings created (201) "
                                             "(default: <outdir>/output.csv); appended to")
    parser.add_argument("--error-log", help="CSV log of the failed POSTs and lookups "
                                            "(default: <outdir>/error.csv); appended to")
    args = parser.parse_args()
    args.send = not args.dry_run
    if args.send and not LIBRIS_EP:
        parser.error("LIBRIS_EP must be set in .env (or use --dry-run)")
    os.makedirs(args.outdir, exist_ok=True)
    token = bearer_token()  # before the file is processed: no point in building holdings that cannot be sent

    written = skipped = failed = sent = done = 0
    created = set()
    if args.send:
        output_log = args.output_log or os.path.join(args.outdir, "output.csv")
        error_log = args.error_log or os.path.join(args.outdir, "error.csv")
        created = already_created(output_log)  # read before the log is opened for appending
        output_file, output_writer = log_writer(output_log, OUTPUT_COLUMNS)
        error_file, error_writer = log_writer(error_log, ERROR_COLUMNS)
    used = set()  # file names written in this run (a rerun overwrites the files)
    # utf-8-sig: the enhanced CSV is written with a BOM
    with open(args.csv, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for column in ("id", "libris_id"):
            if column not in reader.fieldnames:
                parser.error(f"{args.csv} has no column {column}")
        for row in reader:
            libris_id = (row.get("libris_id") or "").strip()
            if not libris_id or not (args.all or row.get("safe_match") == "1"):
                skipped += 1
                continue
            if (row["id"], libris_id) in created:
                done += 1  # created in an earlier run
                continue
            # looked up on the LIBRIS_EP server: the redirect is then that server's record URL
            record_url, status, message = redirect_url(endpoint_url(libris_id))
            if not record_url:
                failed += 1
                if args.send:
                    error_writer.writerow([row["id"], row.get("title", ""), libris_id, timestamp(), status, message])
                    error_file.flush()
                continue
            # with --all a card can have several candidates: <card id>_2.json, ...
            name, n = row["id"], 1
            while (f"{name}_{n}" if n > 1 else name) in used:
                n += 1
            name = f"{name}_{n}" if n > 1 else name
            used.add(name)
            path = os.path.join(args.outdir, f"{name}.json")
            payload = holding(row, record_url, args.library)
            with open(path, "w", encoding="utf-8") as out:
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
                print(f"{written} holdings written", file=sys.stderr)

    print(f"Wrote {written} holdings to {args.outdir}; {skipped} rows skipped (no match"
          f"{'' if args.all else ' or not a safe match'}), {failed} lookups failed", file=sys.stderr)
    if args.send:
        output_file.close()
        error_file.close()
        if done:
            print(f"{done} cards skipped, already in {output_log}", file=sys.stderr)
        print(f"Sent {sent} of {written} holdings to {LIBRIS_EP}/data as {LIBRIS_SIGEL}; "
              f"created: {output_log}, errors: {error_log}", file=sys.stderr)


if __name__ == "__main__":
    main()
