"""Adds card data from a main.py CSV (--csv) to a Libris match file (xlsx), and writes the result as a new CSV.

Rows are matched on the xlsx column card (e.g. "10006.json", without .json) and the CSV column id; an xlsx
row can occur more than once for a card (one per edition). The output has:
  - id (the card id) first
  - all xlsx columns that have a value in at least one row, with shelf and classification after year
    (the xlsx id column, the Libris link, is renamed libris_id)
  - systematic_card, reference_card, offprint_card, article_reference_card, serial_publication_card,
    multipart_work_card last
  - libris_holdings, only if LIBRIS_ENH_HOLDING_LOOKUP=true in .env (default false); holdings are only looked up
    for match_stat Single or Multiple

    python utils/enhance_outfile.py --xlsx-input ./libris_outfiles/outputfile_test.xlsx \\
        --csv_data ./output/1-100_xxx.csv --output-csv ./output/1-100_enhanced.csv

Requires openpyxl (pip install openpyxl).
"""

import argparse
import csv
import os

import openpyxl
from dotenv import load_dotenv

load_dotenv()

holding_lookup = os.environ.get("LIBRIS_ENH_HOLDING_LOOKUP", "false").lower() == "true"

# output column -> CSV column
AFTER_YEAR = {"shelf": "shelf", "classification": "classification_code"}
LAST = ["systematic_card", "reference_card", "offprint_card", "article_reference_card",
        "serial_publication_card", "multipart_work_card"]
HOLDINGS_MATCH_STATS = {"Single", "Multiple"}


def libris_holdings(libris_id):
    """Placeholder for a Libris holdings lookup of a matched record (libris_id is the Libris link,
    e.g. https://libris.kb.se/bib/1358978). Not implemented yet: returns an empty value."""
    return ""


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


def main():
    parser = argparse.ArgumentParser(description="Add card data from a main.py CSV to a Libris match file (xlsx).")
    parser.add_argument("--xlsx-input", required=True, help="Libris match file (xlsx), with a column card")
    parser.add_argument("--csv_data", required=True, help="CSV written by main.py --csv, with a column id")
    parser.add_argument("--output-csv", required=True, help="CSV file to write")
    args = parser.parse_args()

    xlsx_header, records = read_xlsx(args.xlsx_input)
    cards = read_csv(args.csv_data)

    columns = ["id"]
    for h in xlsx_header:
        columns.append(h)
        if h == "year":
            columns.extend(AFTER_YEAR)
    if "year" not in xlsx_header:
        columns.extend(AFTER_YEAR)
    columns.extend(LAST)
    if holding_lookup:
        columns.append("libris_holdings")
    from_csv = {**AFTER_YEAR, **{c: c for c in LAST}}

    missing = set()
    with open(args.output_csv, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        for record in records:
            name = card_id(record.get("card"))
            card = cards.get(name)
            if card is None:
                missing.add(name)
                card = {}
            row = {"id": name, **{h: record.get(h) for h in xlsx_header},
                   **{out: card.get(src, "") for out, src in from_csv.items()}}
            if holding_lookup:
                row["libris_holdings"] = (libris_holdings(record.get("libris_id"))
                                          if record.get("match_stat") in HOLDINGS_MATCH_STATS else "")
            writer.writerow("" if row[c] is None else row[c] for c in columns)

    print(f"Wrote {len(records)} rows to {args.output_csv}")
    if missing:
        print(f"{len(missing)} cards not found in {args.csv_data}: {', '.join(sorted(missing, key=lambda s: (len(s), s)))}")


if __name__ == "__main__":
    main()
