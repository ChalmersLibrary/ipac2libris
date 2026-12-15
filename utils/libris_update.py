"""Reads the first sheet of an xlsx with the rows to update (the sheet "Selected for update" of safe_matches.py, saved
as a workbook of its own, with rows removed by hand) and writes a Libris holding (JSON-LD) per row to --outdir, as
<card id>.json. Every row of the sheet is sent; the columns are found by their headings ("Card id", "Libris id", ...).

Each holding is also POSTed to LIBRIS_EP/data (as LIBRIS_SIGEL). A 201 (the new holding's URL in the
Location header) is logged to --output-log, anything else to --error-log, as are libris_ids that could not be looked
up. Cards already in --output-log (same id and libris_id) are skipped, so a rerun does not create duplicate holdings.
Libris allows one holding per library and record: a card whose record already has a holding from another card (in
this run, in --output-log or in --previous-logs) is not sent but logged to --error-log as "not sent: the record
already has a holding from card ..." (Libris would answer 404 "Document not found"). Cards in --skip (a text file with one card id per line) are left out. With --pause the script waits that many seconds
after every --pause-every (default 100) processed rows, i.e. rows looked up in Libris (and sent).
With --no-json-files no .json files are written, only the logs (in --outdir unless --output-log and --error-log
say otherwise). With --dry-run nothing is sent to Libris (and nothing is logged).

Errors do not stop the script: a row that fails (lookup, POST or anything else) is logged to --error-log and the
next row is processed. An expired token is renewed, and 429/502-504 answers are retried. A POST that got no answer
is logged with "the holding may have been created": check that card in Libris before a rerun.
"""

import argparse
import csv
import json
import os
import sys
import time
import unicodedata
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
# retries of a request that the server refused for now (429, 502-504) or that could not connect
RETRIES = 3
RETRY_STATUS = (429, 502, 503, 504)
RETRY_WAIT = 10  # seconds, doubled for every retry (unless the server sends Retry-After)
# a POST without an answer may still have created the holding
MAYBE_CREATED = "no answer, the holding may have been created: check Libris before a rerun"
NOTES = ["Maskinellt genererat bestånd. Annan upplaga eller del kan finnas.", "Projekt Chalmers Katalog -65"]

session = requests.Session()
session.headers["User-Agent"] = USER_AGENT


class TokenError(Exception):
    pass


def bearer_token():
    """An access token from the Libris login service (OAuth client credentials); raises TokenError if none is
    returned."""
    if not (LIBRIS_UID and LIBRIS_PW):
        raise TokenError("libris_uid and libris_pw must be set in .env")
    try:
        response = requests.post(TOKEN_URL, params={"grant_type": "client_credentials"},
                                 auth=(LIBRIS_UID, LIBRIS_PW), headers={"User-Agent": USER_AGENT}, timeout=30)
        response.raise_for_status()
        token = response.json()["access_token"]
    except (requests.RequestException, ValueError, KeyError) as e:
        # the response body is not printed, it could hold credentials
        raise TokenError(f"Could not get a Libris token from {TOKEN_URL}: {type(e).__name__} {e}") from None
    print(f"Got a Libris token from {TOKEN_URL}", file=sys.stderr)
    return token


def retry_wait(response, attempt):
    """Seconds to wait before retry attempt (0, 1, ...): Retry-After if the server sent it in seconds."""
    after = response.headers.get("Retry-After", "") if response is not None else ""
    return min(int(after), 300) if after.isdigit() else RETRY_WAIT * 2 ** attempt


def post_holding(auth, payload):
    """POSTs a holding to LIBRIS_EP/data: (HTTP status, the new holding's URL) on 201, otherwise
    (HTTP status or "" when there was no response, the error message); never raises. auth is {"token": ...}: on a
    401 (the token has expired) a new token is fetched and the POST sent again. 429 and 502-504 and a failed connect
    are retried RETRIES times; a POST that got no answer is not (it may have created the holding)."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    refreshed = False
    attempt = 0
    while True:
        try:
            response = session.post(f"{LIBRIS_EP}/data", data=data,
                                    headers={"Authorization": f"Bearer {auth['token']}",
                                             "Content-Type": "application/ld+json",
                                             "XL-Active-Sigel": LIBRIS_SIGEL},
                                    timeout=60)
        except requests.ConnectTimeout as e:
            # not connected: nothing was sent
            if attempt < RETRIES:
                time.sleep(retry_wait(None, attempt))
                attempt += 1
                continue
            return "", f"{type(e).__name__}: {e}"
        except requests.RequestException as e:
            return "", f"{type(e).__name__}: {e} ({MAYBE_CREATED})"
        except Exception as e:
            return "", f"{type(e).__name__}: {e}"
        if response.status_code == 201:
            return 201, response.headers.get("Location", "")
        if response.status_code == 401 and not refreshed:
            refreshed = True
            try:
                auth["token"] = bearer_token()
            except TokenError as e:
                return 401, f"token expired, a new one could not be fetched: {e}"
            continue
        if response.status_code in RETRY_STATUS and attempt < RETRIES:
            wait = retry_wait(response, attempt)
            print(f"  POST: HTTP {response.status_code}, retrying in {wait} s", file=sys.stderr)
            time.sleep(wait)
            attempt += 1
            continue
        try:
            message = " ".join(response.text.split())[:500]
        except Exception:
            message = ""
        return response.status_code, message or response.reason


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


redirects = {}  # libris_id -> the result of redirect_url, only for those that redirect


def redirect_url(libris_id):
    """(the Location the Libris URL redirects to, HTTP status, error message); the URL is "" if it does not
    redirect or the request fails (never raises). Failures are not cached: a later row with the same libris_id is
    looked up again. 429, 5xx and failed requests are retried RETRIES times (a HEAD changes nothing)."""
    if libris_id in redirects:
        return redirects[libris_id]
    for attempt in range(RETRIES + 1):
        try:
            # not followed: the first redirect is the one we want
            response = session.head(libris_id, allow_redirects=False, timeout=30)
        except Exception as e:
            if attempt < RETRIES:
                time.sleep(retry_wait(None, attempt))
                continue
            return "", "", f"libris_id lookup failed: {type(e).__name__}: {e}"
        if (response.status_code in RETRY_STATUS or response.status_code >= 500) and attempt < RETRIES:
            time.sleep(retry_wait(response, attempt))
            continue
        break
    if not response.is_redirect:
        return "", response.status_code, "libris_id lookup: no redirect"
    # some records redirect to http://
    location = response.headers.get("Location", "")
    redirects[libris_id] = ("https://" + location[len("http://"):] if location.startswith("http://") else location,
                            response.status_code, "")
    return redirects[libris_id]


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


def already_created(paths):
    """The holdings already created (201) according to the output logs: (set of (id, libris_id), {libris_id: card id},
    {record URL (libris_redir): card id}). A missing log is skipped, and so are holdings created on another server
    than LIBRIS_EP (a staging log does not count in production, nor the other way round)."""
    server = urlsplit(LIBRIS_EP).netloc
    done, by_libris_id, by_record = set(), {}, {}
    for path in paths:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("http_status_code") == "201":
                    if server and urlsplit(row.get("libris_redir") or "").netloc not in ("", server):
                        continue
                    done.add((row["id"], row["libris_id"]))
                    by_libris_id.setdefault(row["libris_id"], row["id"])
                    if row.get("libris_redir"):
                        by_record.setdefault(row["libris_redir"], row["id"])
    return done, by_libris_id, by_record


def timestamp():
    return datetime.now().isoformat(timespec="seconds")


def text(value):
    """A cell value as text, NFC-normalized and stripped: the xlsx stores numeric strings as numbers (card id 35,
    shelfMark 761)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    # NFC: a letter and its combining mark ("o" + U+0308) as one character ("ö"), as Libris stores them
    return unicodedata.normalize("NFC", str(value)).strip()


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
    # the card's holdings lines joined into one line with "; ": a trailing ",", ";" or "." of a line is dropped before
    # the "; " (the last line keeps its "."), spaces within a line collapsed
    lines = [" ".join(line.split()).rstrip(",;").rstrip() for line in (row.get("serial_holdings") or "").splitlines()]
    lines = [line for line in lines if line]
    serial_holdings = "; ".join([line.rstrip(".").rstrip() for line in lines[:-1]] + lines[-1:])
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
    parser.add_argument("--previous-logs", nargs="*", default=[], metavar="CSV",
                        help="output logs of earlier runs (e.g. libris_outfiles/logs/*/output.csv): their records "
                             "already have a holding, so no other card is sent for them")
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
    auth = {}
    if args.send:
        # before the file is processed: no point in building holdings that cannot be sent
        try:
            auth["token"] = bearer_token()
        except TokenError as e:
            sys.exit(str(e))

    written = skipped = failed = sent = done = skip_listed = processed = errors = held = 0
    output_log = args.output_log or os.path.join(args.outdir, "output.csv")
    error_log = args.error_log or os.path.join(args.outdir, "error.csv")
    # read before the log is opened for appending; also with --dry-run, to show which cards would not be sent
    created, holder_by_libris_id, holder_by_record = already_created(
        [output_log] + [p for p in args.previous_logs if os.path.abspath(p) != os.path.abspath(output_log)])
    if holder_by_libris_id:
        print(f"{len(holder_by_libris_id)} records already have a holding according to the logs", file=sys.stderr)
    if args.send:
        output_file, output_writer = log_writer(output_log, OUTPUT_COLUMNS)
        error_file, error_writer = log_writer(error_log, ERROR_COLUMNS)

    def log_error(row, status, message):
        print(f"  {row['id']}: {'HTTP ' + str(status) + ' ' if status else ''}{message}", file=sys.stderr)
        if args.send:
            error_writer.writerow([row["id"], row.get("title", ""), row["libris_id"], timestamp(), status, message])
            error_file.flush()

    used = set()  # file names written in this run (a rerun overwrites the files)
    try:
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
            # one holding per library and record: a second card for the same record would get a 404
            holder = holder_by_libris_id.get(libris_id)
            if holder and holder != row["id"]:
                held += 1
                log_error(row, "", f"not sent: the record already has a {args.library} holding, from card {holder}")
                continue
            # rows that reach Libris (lookup and POST); the pause comes before the next one, not after the last row
            if args.pause and processed and processed % args.pause_every == 0:
                print(f"{processed} rows processed, pausing {args.pause:g} s", file=sys.stderr)
                time.sleep(args.pause)
            processed += 1
            try:
                # looked up on the LIBRIS_EP server: the redirect is then that server's record URL
                record_url, status, message = redirect_url(endpoint_url(libris_id))
                if not record_url:
                    failed += 1
                    log_error(row, status, message)
                    continue
                # another libris_id can lead to the same record (e.g. an old id of a merged record)
                holder = holder_by_record.get(record_url)
                if holder and holder != row["id"]:
                    held += 1
                    log_error(row, "", f"not sent: the record already has a {args.library} holding, from card "
                                       f"{holder} (via {record_url})")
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
                if not args.send:
                    # --dry-run: as if it were created, so a later card for the same record is reported
                    holder_by_libris_id.setdefault(libris_id, row["id"])
                    holder_by_record.setdefault(record_url, row["id"])
                if written % 100 == 0:
                    print(f"{written} holdings built", file=sys.stderr)
                if args.send:
                    status, result = post_holding(auth, payload)
                    if status == 201:
                        holder_by_libris_id.setdefault(libris_id, row["id"])
                        holder_by_record.setdefault(record_url, row["id"])
                        output_writer.writerow([row["id"], row.get("title", ""), libris_id, record_url, result,
                                                timestamp(), status])
                        output_file.flush()
                        sent += 1
                    else:
                        errors += 1
                        log_error(row, status, f"POST failed: {result}")
            except Exception as e:
                # anything else (e.g. a .json file that cannot be written): logged, the next row is processed
                errors += 1
                log_error(row, "", f"{type(e).__name__}: {e}")
    except KeyboardInterrupt:
        print(f"Interrupted after {processed} processed rows", file=sys.stderr)
    finally:
        if args.send:
            output_file.close()
            error_file.close()

    print(f"Built {written} holdings" + (f", written to {args.outdir}" if args.json_files else " (no .json files)")
          + f"; {skipped} rows skipped (no Libris id), {skip_listed} rows in --skip left out, "
          f"{failed} lookups failed, {held} not sent (the record already has a holding), {errors} other errors",
          file=sys.stderr)
    if args.send:
        if done:
            print(f"{done} cards skipped, already in {output_log}", file=sys.stderr)
        print(f"Sent {sent} of {written} holdings to {LIBRIS_EP}/data as {LIBRIS_SIGEL}; "
              f"created: {output_log}, errors: {error_log}", file=sys.stderr)

if __name__ == "__main__":
    main()
