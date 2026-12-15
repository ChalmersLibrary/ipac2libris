"""Adds card data from a main.py CSV (--csv) to a Libris match file (xlsx), and writes the result as a new CSV
(--output-csv) and/or XLSX (--output-xlsx).

Requires openpyxl (pip install openpyxl).
"""

import argparse
import csv
import functools
import os
import re
from concurrent.futures import ThreadPoolExecutor

import openpyxl
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
import requests
from dotenv import load_dotenv

load_dotenv()

holding_lookup = os.environ.get("LIBRIS_ENH_HOLDING_LOOKUP", "false").lower() == "true"

# output column -> CSV column
AFTER_YEAR = {"shelf": "shelf", "shelf_heading": "shelf_heading", "serial_holdings": "serial_holdings", "classification": "classification_code",
              "source_publication": "source_publication"}
LAST = ["multiple_editions", "monograph_card", "systematic_card", "reference_card", "offprint_card", "article_reference_card",
        "serial_publication_card", "multipart_work_card", "tokens_sent", "tokens_received"]
HOLDINGS_MATCH_STATS = {"Single", "Multiple", "Unqualified"}
SAFE_MATCH_STATS = {"Single", "Multiple"}
SAFE_MIN_SIMILARITY = 0.6
# output column -> library sigel
HOLDINGS = {"zipa_holding": "Zipa", "z_holding": "Z", "za_holding": "Za"}


# format notes that are always kept in front of the shelf code, e.g. "(Fol. Br.) TK"
FORMAT_NOTE = re.compile(r"\(?\s*(?:ligg\.?\s*)?(?:fol|br)\b\.?(?:\s*,?\s*(?:fol|br)\b\.?)?\s*\)?,?", re.IGNORECASE)
SHELF_CODE = re.compile(r"([A-Za-z]+)\s*\.?\s*(\d{1,5})?")
RUNNING_NUMBER = re.compile(r"(?:V|√)\s*(\d+)")
# shelf codes that are always arranged on another shelf, regardless of the rules in shelf_mark_label
SHELF_EXCEPTIONS = {
    "TA 402": "TAp", "TA 502": "TAp",
    "TD 1002": "TDp", "TD 6002": "TDp", "TD 6202": "TDp", "TD 6502": "TDp",
    "TH 6012": "THp", "TH 9012": "THp", "TH 9112": "THp",
    "TK 5102": "TKp",
    "TL 502": "TLp",
    "TS 202": "TSp", "TS 782": "TSp", "TS 802": "TSp", "TS 942": "TSp",
    "TS 1081": "TSp", "TS 1301": "TSp", "TS 1872": "TSp", "TS 1952": "TSp",
    "SB 2": "(Sp)", "SD 2": "(Sp)", "SH 2": "(Sp)",
}


# clean_label: punctuation of the shelf heading as written on the card, applied until nothing changes
LOWER, UPPER = "a-zåäöüéèøæ", "A-ZÅÄÖÜÉØÆ"
LABEL_RULES = [
    (r":/", ":"),                                         # "1956:/3/" -> "1956:3"
    (r"(?<!\d)/|/(?!\d)", " "),                           # a slash, unless it is between digits (3/12, 1962/63)
    (r",\s*\.{2,}\s*", ", "),                             # "Manne, ... 1886" -> "Manne, 1886"
    (r",\s+\.(?!\.)\s*", ". "),                           # "föreningens, . 344" -> "föreningens. 344"
    (r"\s*\.{2,}\s*", ". "),                              # "Ostwald's...Nr.88" -> "Ostwald's. Nr.88"
    (r"\.\s+\.", ". "),                                   # ". ." left by the rules above
    (r"\s+\.(?=\S)", ". "),                               # "Publikationer .Sveriges" -> "Publikationer. Sveriges"
    (r"\s+([.,])", r"\1"),                                # "philosophy . 3" -> "philosophy. 3", "Nr 51 ." -> "Nr 51."
    (rf"([{LOWER}])\.([{UPPER}][{LOWER}])", r"\1. \2"),   # "Tekniska.Nr 146" -> "Tekniska. Nr 146"
    (rf",([{LOWER}{UPPER}])", r", \1"),                   # "Förlag,Militär..." -> "Förlag, Militär..."
    (r"\s{2,}", " "),
]


def clean_label(label):
    """The shelf heading as shelfLabel: "..", "...", stray "/" and spacing around "." and "," cleaned up, e.g.
    "Klassiker, Ostwald's...Nr.106." -> "Klassiker, Ostwald's. Nr.106.", "nybyggnaderna /vid K.T.H./ .1918" ->
    "nybyggnaderna vid K.T.H. 1918". A "." before a number ("Nr.88"), a "/" between digits ("3/12") and
    abbreviations ("U.S.dep.") are kept."""
    label = (label or "").strip()
    previous = None
    while label != previous:
        previous = label
        for pattern, replacement in LABEL_RULES:
            label = re.sub(pattern, replacement, label)
        label = label.strip()
    return label


def format_note(text):
    words = text.lower()
    note = "Fol. Br." if "fol" in words and "br" in words else "Fol." if "fol" in words else "Br."
    return f"({'Ligg. ' if 'ligg' in words else ''}{note})"


def shelf_mark_label(shelf, classification, heading):
    """The shelf arrangement used in the library as (shelfMark, shelfLabel), e.g. "QA 2" + "Achisier" ->
    ("QAp", "Achisier"):
    - the shelf, or the classification when the card has no shelf
    - (Br.), (Fol.), (Fol. Br.) are kept in front of the code
    - √ or V + running number -> V + number (no heading)
    - AS -> Ap, QD -> QDb, VK/VM + 1 digit, 1 or 2 -> Vp
    - letters + 1 digit, 1 or 2 -> letters + p, otherwise only the letters
    - exceptions in SHELF_EXCEPTIONS come first, e.g. TA 402 -> TAp, SB 2 -> (Sp)
    - shelfLabel is the shelf heading (cleaned by clean_label), only when there is a shelf code to arrange by"""
    text = (shelf or classification or "").strip()
    if not text:
        return "", ""
    notes = FORMAT_NOTE.findall(text)
    prefix = format_note(" ".join(notes)) + " " if notes else ""
    # leave out the format notes and anything else in brackets, e.g. "QDb (QD 931)"
    text = re.sub(r"[(\[][^)\]]*[)\]]", " ", FORMAT_NOTE.sub(" ", text)).strip(" .,/()[]")
    if not text and classification and classification.strip() != (shelf or "").strip():
        # a shelf with only a format note, e.g. "(Br.)": the code comes from the classification
        return shelf_mark_label(f"{prefix}{classification}", "", heading)

    running = RUNNING_NUMBER.fullmatch(text)
    if running:
        return f"{prefix}V{running.group(1)}", ""
    code = SHELF_CODE.match(text)
    if not code:
        # e.g. "Ligg. fol. 409": no shelf code to arrange by
        return (prefix + text).strip(), ""
    letters, digits = code.group(1).upper(), code.group(2) or ""
    periodical = digits in ("1", "2")
    if f"{letters} {digits}" in SHELF_EXCEPTIONS:
        label = SHELF_EXCEPTIONS[f"{letters} {digits}"]
    elif letters == "AS":
        label = "Ap"
    elif letters in ("QD", "QDB"):
        label = "QDb"
    elif digits == "5" and ("NA" <= letters <= "VK" if "Fol." in prefix else letters >= "HA"):
        # congresses and conferences keep their 5: HA5-Z5, Fol. NA5-Fol. VK5
        label = letters + "5"
    elif letters in ("VK", "VM"):
        label = "Vp" if periodical else letters
    else:
        label = letters + "p" if periodical else letters
    return f"{prefix}{label}", clean_label(heading)


FINDHOLD_URL = "https://libris.kb.se/_findhold"
LIBRARY_URL = "https://libris.kb.se/library/{}"
USER_AGENT = "cth-ipac/v1.0"


@functools.cache
def library_holding(libris_id, sigel):
    """The first holding (a Libris link) of a matched record at the library with the given sigel (e.g. "Zipa"),
    or "" if it has none or the lookup fails.
    _findhold rejects the xlsx forms (400), so they are rewritten: https://libris.kb.se/bib/1358978 (old control
    number) -> http://libris.kb.se/bib/1358978, https://libris.kb.se/bib/xfsqmns9vs31370m -> https://libris.kb.se/xfsqmns9vs31370m."""
    if not libris_id:
        return ""
    libris_id = str(libris_id).strip()
    m = re.match(r"^https?://libris\.kb\.se/bib/(\w+)$", libris_id)
    if m:
        libris_id = (f"http://libris.kb.se/bib/{m.group(1)}" if m.group(1).isdigit()
                     else f"https://libris.kb.se/{m.group(1)}")
    try:
        response = requests.get(FINDHOLD_URL, params={"id": libris_id, "library": LIBRARY_URL.format(sigel)},
                                headers={"User-Agent": USER_AGENT}, timeout=30)
        if response.status_code not in (200, 404):
            print(f"  {libris_id} ({sigel}): holdings lookup returned HTTP {response.status_code}")
        holdings = response.json() if response.status_code == 200 else []
    except (requests.RequestException, ValueError) as e:
        print(f"  {libris_id} ({sigel}): holdings lookup failed ({type(e).__name__})")
        return ""
    return holdings[0] if isinstance(holdings, list) and holdings else ""


def read_xlsx(path):
    ws = openpyxl.load_workbook(path, read_only=True).active
    rows = ws.iter_rows(values_only=True)
    header = ["libris_id" if h == "id" else h for h in next(rows)]
    records = [dict(zip(header, row)) for row in rows if any(v not in (None, "") for v in row)]
    # drop the columns that are empty in every row
    header = [h for h in header if h and any(r.get(h) not in (None, "") for r in records)]
    return header, records


def read_csv(path):
    # utf-8-sig: main.py writes the CSV with a BOM
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {row["id"]: row for row in csv.DictReader(f)}


def card_id(card):
    card = str(card or "").strip()
    return card[:-len(".json")] if card.endswith(".json") else card


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("-inf")


def cell_value(value):
    """value as an xlsx cell: numeric strings from the CSV ("1", "1944", "0.85") become numbers, unless they have
    a leading zero, "" becomes an empty cell."""
    if value == "":
        return None
    if isinstance(value, str) and re.fullmatch(r"-?(0|[1-9]\d*)(\.\d+)?", value):
        return float(value) if "." in value else int(value)
    if isinstance(value, str):
        # control characters (e.g. a LaTeX "\frac" read as a form feed) are not allowed in xlsx
        return ILLEGAL_CHARACTERS_RE.sub("", value)
    return value


def safe_matches(records):
    """Indexes of the records that are safe matches: per card (and edition) the Single row, or the Multiple row
    with the highest similarity (the first one on a tie), if its similarity is at least SAFE_MIN_SIMILARITY.
    zscore is not used for now."""
    best = {}
    for i, record in enumerate(records):
        if record.get("match_stat") not in SAFE_MATCH_STATS:
            continue
        key = (card_id(record.get("card")), record.get("edition_idx"))
        if key not in best or number(record.get("similarity")) > number(records[best[key]].get("similarity")):
            best[key] = i
    return {i for i in best.values() if number(records[i].get("similarity")) >= SAFE_MIN_SIMILARITY}


def main():
    parser = argparse.ArgumentParser(description="Add card data from a main.py CSV to a Libris match file (xlsx).")
    parser.add_argument("--xlsx-input", required=True, help="Libris match file (xlsx), with a column card")
    parser.add_argument("--csv_data", required=True, help="CSV written by main.py --csv, with a column id")
    parser.add_argument("--output-csv", help="CSV file to write")
    parser.add_argument("--output-xlsx", help="XLSX file to write (can be combined with --output-csv)")
    args = parser.parse_args()
    if not (args.output_csv or args.output_xlsx):
        parser.error("at least one of --output-csv and --output-xlsx is required")

    xlsx_header, records = read_xlsx(args.xlsx_input)
    if "card" not in xlsx_header:
        parser.error(f"{args.xlsx_input} has no column card (an already enhanced file?)")
    cards = read_csv(args.csv_data)

    columns = ["id"]
    for h in xlsx_header:
        columns.append(h)
        if h == "source_year" and holding_lookup:
            columns.extend(HOLDINGS)
        if h == "year":
            columns.extend(AFTER_YEAR)
        if h == "zscore":
            columns.append("safe_match")
    if "year" not in xlsx_header:
        columns.extend(AFTER_YEAR)
    if holding_lookup and "source_year" not in xlsx_header:
        columns.extend(HOLDINGS)
    columns.extend(LAST)
    columns[columns.index("shelf_heading") + 1:columns.index("shelf_heading") + 1] = ["shelfMark", "shelfLabel", "shelf_notes"]
    columns.insert(columns.index("title") + 1 if "title" in columns else len(columns), "remainder_of_title")
    from_csv = {**AFTER_YEAR, **{c: c for c in LAST}, "remainder_of_title": "remainder_of_title"}
    safe = safe_matches(records)

    missing = set()
    rows = []
    with ThreadPoolExecutor(max_workers=len(HOLDINGS)) as pool:
        for i, record in enumerate(records):
            name = card_id(record.get("card"))
            card = cards.get(name)
            if card is None:
                missing.add(name)
                card = {}
            row = {"id": name, **{h: record.get(h) for h in xlsx_header},
                   **{out: card.get(src, "") for out, src in from_csv.items()},
                   "safe_match": 1 if i in safe else 0,
                   "shelf_notes": ""}  # empty for now
            row["shelfMark"], row["shelfLabel"] = shelf_mark_label(card.get("shelf"), card.get("classification_code"),
                                                                  card.get("shelf_heading"))
            if holding_lookup:
                if record.get("match_stat") in HOLDINGS_MATCH_STATS:
                    # one lookup per library, in parallel
                    libris_id = record.get("libris_id")
                    row.update(zip(HOLDINGS, pool.map(lambda sigel: library_holding(libris_id, sigel),
                                                      HOLDINGS.values())))
                else:
                    row.update(dict.fromkeys(HOLDINGS, ""))
            rows.append(["" if row[c] is None else row[c] for c in columns])

    if args.output_xlsx:
        wb = openpyxl.Workbook(write_only=True)
        ws = wb.create_sheet()
        ws.append(columns)
        for row in rows:
            ws.append([cell_value(v) for v in row])
        wb.save(args.output_xlsx)
        print(f"Wrote {len(records)} rows to {args.output_xlsx}")
    if args.output_csv:
        with open(args.output_csv, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(columns)
            writer.writerows(rows)
        print(f"Wrote {len(records)} rows to {args.output_csv}")

    if missing:
        print(f"{len(missing)} cards not found in {args.csv_data}: {', '.join(sorted(missing, key=lambda s: (len(s), s)))}")


if __name__ == "__main__":
    main()
