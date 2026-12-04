"""Selects the rows to catalogue from a safe_matches xlsx (written by safe_matches.py) into one sheet, with all the
original columns and an extra column "Worksheet" (the sheet the row came from) after "Score".

Rules:
    - sheets left out: Summary, 1b safe to review, No match, Rejected matches, Reference cards
    - a row with a Chalmers holding (Zipa holding, Z holding or Za holding is not empty) is always left out
    - a row is included if Similarity >= 0.6 or Score >= 80
    - a row from 3 multiple best is included regardless of Similarity and Score, unless the same Card id is on
      4 multiple holding with a Chalmers holding (then it is left out, even with a high Similarity or Score)

Usage:
    python utils/select_matches.py safe_matches_261204.xlsx
    python utils/select_matches.py safe_matches_261204.xlsx --output-xlsx selection.xlsx
"""

import argparse
import os
from collections import Counter

import openpyxl
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

SKIPPED_SHEETS = ("Summary", "1b safe to review", "No match", "Rejected matches", "Reference cards")
MULTIPLE_BEST = "3 multiple best"
MULTIPLE_HOLDING = "4 multiple holding"
HOLDINGS = ("Zipa holding", "Z holding", "Za holding")
MIN_SIMILARITY = 0.6
MIN_SCORE = 80
WORKSHEET = "Worksheet"
LINK = Font(color="0563C1", underline="single")


def number(value):
    """A cell value as a number, or None if it is empty or not a number."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def has_holding(row):
    return any(str(row.get(h) or "").strip() for h in HOLDINGS)


def high_score(row):
    similarity, score = number(row.get("Similarity")), number(row.get("Score"))
    return (similarity is not None and similarity >= MIN_SIMILARITY) or (score is not None and score >= MIN_SCORE)


def read_sheet(ws):
    """(headings, rows as dicts) of a sheet."""
    values = ws.iter_rows(values_only=True)
    headings = list(next(values, []))
    return headings, [dict(zip(headings, row)) for row in values if any(v is not None for v in row)]


def main():
    parser = argparse.ArgumentParser(description="Select the rows to catalogue from a safe_matches xlsx.")
    parser.add_argument("input_xlsx", help="safe_matches xlsx written by safe_matches.py")
    parser.add_argument("--output-xlsx", help="xlsx file to write (default <input name>_selection.xlsx)")
    args = parser.parse_args()
    output = args.output_xlsx or f"{os.path.splitext(args.input_xlsx)[0]}_selection.xlsx"

    source = openpyxl.load_workbook(args.input_xlsx)
    for sheet in (MULTIPLE_BEST, MULTIPLE_HOLDING):
        if sheet not in source.sheetnames:
            parser.error(f"the sheet '{sheet}' is missing in {args.input_xlsx}")

    # cards with a Chalmers holding on another Multiple candidate
    held_cards = {row["Card id"] for row in read_sheet(source[MULTIPLE_HOLDING])[1] if has_holding(row)}

    headings, selected, counts = None, [], Counter()
    for ws in source.worksheets:
        if ws.title in SKIPPED_SHEETS:
            continue
        sheet_headings, rows = read_sheet(ws)
        headings = headings or sheet_headings
        colour = ws.sheet_properties.tabColor.rgb if ws.sheet_properties.tabColor else None
        for row in rows:
            if has_holding(row):
                counts[f"left out, holding: {ws.title}"] += 1
                continue
            if ws.title == MULTIPLE_BEST:
                keep = row["Card id"] not in held_cards
            else:
                keep = high_score(row)
            if keep:
                selected.append((ws.title, colour, row))
                counts[ws.title] += 1
            else:
                counts[f"left out, rules: {ws.title}"] += 1

    # the original columns, with Worksheet after Score
    columns = list(headings)
    columns.insert(columns.index("Score") + 1, WORKSHEET)
    widths = {c: source[selected[0][0]].column_dimensions[get_column_letter(i)].width
              for i, c in enumerate(headings, 1)} if selected else {}

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Selection"
    ws.append(columns)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    link_col = columns.index("Libris id") + 1 if "Libris id" in columns else None
    for n, (sheet, colour, row) in enumerate(selected, 2):
        ws.append([sheet if c == WORKSHEET else row.get(c) for c in columns])
        if colour:
            ws.cell(n, columns.index(WORKSHEET) + 1).fill = PatternFill("solid", fgColor=colour)
        if link_col:
            link = ws.cell(n, link_col)
            if isinstance(link.value, str) and link.value.startswith("http"):
                link.hyperlink = link.value
                link.font = LINK
    for i, c in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = 20 if c == WORKSHEET else (widths.get(c) or 14)
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(output)

    print("Selected rows per worksheet:")
    for sheet in source.sheetnames:
        if counts[sheet]:
            print(f"  {sheet}: {counts[sheet]}")
    print("Left out:")
    for label, value in sorted(counts.items()):
        if label.startswith("left out"):
            print(f"  {label[len('left out, '):]}: {value}")
    print(f"Rows written: {len(selected)} ({len({r['Card id'] for _, _, r in selected})} cards)")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
