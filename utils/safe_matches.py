"""Compiles the reasonably safe Libris matches from the *_enhanced.csv files (written by enhance_outfile.py) in a
directory into an Excel file: a Summary sheet and one sheet per tier, with all original columns plus check_score,
check_notes and reason.

Cards with match_stat "No match" (reference cards too) get a sheet of their own (no check, Libris fields empty), not
counted as matches. Matched cards that are in no tier (the check fails) are on the Rejected matches sheet, and all
reference cards (reference_card=1, matched or not) on the Reference cards sheet; matched reference cards are in no tier.
These two sheets have one row per card: the best candidate, with its check. The card fields (title, author, location, year) are compared
with source_*; a good match is title >= 0.85, year within one year and an author that is not different, or
title >= 0.75, year within one year and a matching author. A one-word title (on either side) also needs a matching
author. Location is only supporting evidence (it is part of check_score but not of the decision).

Tiers:
    1a  safe_match=1, confirmed by the check
    1b  safe_match=1, the check disagrees
    2   Single, safe_match=0, good match
    3   best candidate of a Multiple match (if it is a good match and not already a safe_match=1 row)
    4   other Multiple candidate with a Chalmers holding (zipa_holding, z_holding, za_holding), good match
    5   Unqualified, good match
"""

import argparse
import csv
import glob
import os
import re
import unicodedata
from collections import Counter
from datetime import date
from difflib import SequenceMatcher
from itertools import groupby

import openpyxl
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

HOLDINGS = ("zipa_holding", "z_holding", "za_holding")
GOOD_TITLE = 0.85
FAIR_TITLE = 0.75
# letters that NFKD does not decompose
FOLD = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"})
ARTICLES = {"the", "a", "an", "der", "die", "das", "des", "le", "la", "les", "l", "el", "il", "lo", "gli",
            "un", "une", "ein", "eine", "den", "det"}

# tier -> (sheet name, colour, meaning, what to do)
TIERS = {
    "1a": ("1a safe confirmed", "C6EFCE", "safe_match=1, confirmed by the field check", "Accept"),
    "1b": ("1b safe to review", "FFEB9C", "safe_match=1, but the field check disagrees",
           "Review manually: check_notes says which field disagrees"),
    "2": ("2 single verified", "DDEBF7", "Single match with safe_match=0, good match on the fields",
          "Accept, or spot-check the lowest scores"),
    "3": ("3 multiple best", "E4DFEC", "Best candidate of a Multiple match, good match on the fields",
          "Accept, or spot-check the lowest scores"),
    "4": ("4 multiple holding", "FCE4D6", "Other Multiple candidate with a Chalmers holding, good match on the fields",
          "Review: a second record of the same work (another edition, print or reprint)"),
    "5": ("5 unqualified ok", "F2F2F2", "Unqualified match (low similarity), but a good match on the fields",
          "Spot-check before accepting"),
    "no": ("No match", "F4CCCC", "No Libris match (reference cards included, see Reason)", "Catalogue manually"),
    "rejected": ("Rejected matches", "E7E6E6", "Matched, but in no tier: the field check fails (best candidate per card)",
                 "Review manually: check_notes says which field disagrees"),
    "ref": ("Reference cards", "D0CECE", "All reference cards (reference_card=1), matched or not (best candidate per card)",
            "Follow the reference to the main card"),
}
# sheets that are not matches: not counted in "Matches (rows written)"
NOT_MATCHES = ("no", "rejected", "ref")
GREY = PatternFill("solid", fgColor="D9D9D9")
LINK = Font(color="0563C1", underline="single")

# leading columns (in order) and readable headings; the rest of the original columns follow
LEADING = [("id", "Card id"), ("check_score", "Score"), ("check_notes", "Check notes"), ("reason", "Reason"),
           ("title", "Title (card)"), ("source_title", "Title (Libris)"),
           ("author", "Author (card)"), ("source_author", "Author (Libris)"),
           ("location", "Place (card)"), ("source_location", "Place (Libris)"),
           ("year", "Year (card)"), ("source_year", "Year (Libris)"),
           ("libris_id", "Libris id"), ("match_stat", "Match stat"), ("similarity", "Similarity"),
           ("zipa_holding", "Zipa holding"), ("z_holding", "Z holding"), ("za_holding", "Za holding")]
WIDTHS = {"check_notes": 42, "reason": 34, "title": 45, "source_title": 45, "author": 28, "source_author": 28,
          "location": 18, "source_location": 18, "libris_id": 36, "zipa_holding": 18, "z_holding": 18,
          "za_holding": 18}


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower().translate(FOLD))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w]+", " ", s).split())


def norm_title(s):
    """Normalized title without a trailing "..." and a leading article (but not the A of an abbreviation, "A.E.S.")."""
    tokens = norm(re.sub(r"\.\.\.\s*$", "", s or "")).split()
    article = len(tokens) > 1 and tokens[0] in ARTICLES and not (tokens[0] == "a" and len(tokens[1]) == 1)
    return " ".join(tokens[1:] if article else tokens)


def main_title(title):
    """The title proper of a Libris title: "Med bil å båt : en sjörättslig fråga /" -> "Med bil å båt"."""
    return re.split(r"\s+[:/;=]\s*|\s*/\s*$", title or "")[0]


def similar_token(token, tokens):
    """token is in tokens, as a small spelling/OCR variant, or as an abbreviation ("botan" -> "botanische")."""
    return token in tokens or any(
        len(t) > 3 and len(token) > 3 and (SequenceMatcher(None, token, t).ratio() >= 0.8 or t.startswith(token))
        for t in tokens)


def content(tokens):
    """The words that carry meaning (not "of", "och", "von", ...), or all of them if there are none."""
    return [t for t in tokens if len(t) >= 4 or t.isdigit()] or tokens


def coverage(tokens, other):
    return sum(similar_token(t, other) for t in tokens) / len(tokens) if tokens else 0.0


def title_score(card_title, source_title):
    """0..1, the lower of a character and a word comparison. Character: the best of the card title against the
    Libris title proper, against the start of the whole Libris title (the card leaves out the subtitle) and, when the
    card is longer, the start of the card title against the title proper. Word: the share of content words of the card
    title found in the whole Libris title (so "The motor boat manual" is not "Motor boats"). Both are needed: the
    characters alone get too high for long titles that share most words ("Effects of wetting and drying on the
    permeability ..." / "Effect of heating and cooling on the permeability ...")."""
    card, proper, full = norm_title(card_title), norm_title(main_title(source_title)), norm_title(source_title)
    if not card or not proper:
        return 0.0
    ratios = [SequenceMatcher(None, card, proper).ratio(), SequenceMatcher(None, card, full[:len(card)]).ratio()]
    if len(card) > len(proper) and len(content(proper.split())) > 1:
        ratios.append(SequenceMatcher(None, card[:len(proper)], proper).ratio())
    words = coverage(content(card.split()), full.split())
    # compounds written apart or with a hyphen: "Mathematiker-Anekdoten" / "Matematikeranekdoten"
    compact, compact_full = card.replace(" ", ""), full.replace(" ", "")
    joined = SequenceMatcher(None, compact, compact_full[:len(compact)]).ratio()
    if joined >= 0.9:
        words = max(words, joined)
    return min(max(ratios), words)


def surnames(author):
    """The surnames of a card author field: "Abadie, Paul; Vassy, Etienne" -> ["abadie", "vassy"], "N. Esquillan"
    -> ["esquillan"]; a double surname is kept whole ("vedel petersen")."""
    result = []
    for name in (author or "").split(";"):
        name = norm(name.split(",")[0]) if "," in name else " ".join(norm(name).split()[-1:])
        if name:
            result.append(name)
    return result


def author_match(card_author, source_author):
    """"ok" if a card surname (all of its parts) is in the Libris author, "differs" if none is, None if either side
    has no author."""
    names, source = surnames(card_author), norm(source_author).split()
    if not names or not source:
        return None
    return "ok" if any(all(similar_token(part, source) for part in name.split()) for name in names) else "differs"


def location_match(card_location, source_location):
    card, source = content(norm(card_location).split()), norm(source_location).split()
    if not card or not source:
        return None
    return "ok" if coverage(card, source) >= 0.5 else "differs"


def year_diff(card_year, source_year):
    years = [re.search(r"\d{4}", y or "") for y in (card_year, source_year)]
    return abs(int(years[0].group()) - int(years[1].group())) if all(years) else None


def check(row):
    """(good, score 0-100, notes) of the comparison of the card fields with the Libris fields."""
    title = title_score(row["title"], row["source_title"])
    author = author_match(row["author"], row["source_author"])
    place = location_match(row["location"], row["source_location"])
    years = year_diff(row["year"], row["source_year"])
    one_word = min(len(norm_title(row["title"]).split()), len(norm_title(row["source_title"]).split())) == 1

    year_ok = years is not None and years <= 1
    good = year_ok and ((title >= GOOD_TITLE and author != "differs") or (title >= FAIR_TITLE and author == "ok"))
    if one_word and author != "ok":
        good = False
    score = (60 * title + {"ok": 20, None: 10, "differs": 0}[author]
             + (15 if years == 0 else 8 if years == 1 else 0) + {"ok": 5, None: 2.5, "differs": 0}[place])
    notes = [f"title {title:.2f}" + (" (one word)" if one_word else ""),
             f"author {author or 'missing'}",
             "year ok" if years == 0 else "year ±1" if years == 1 else "year missing" if years is None
             else f"year differs ({years})",
             f"place {place or 'missing'}"]
    return good, round(score), "; ".join(notes)


def checked(group):
    """group with check_good, check_score and check_notes set on each row."""
    for row in group:
        row["check_good"], row["check_score"], row["check_notes"] = check(row)
    return group


def best(group):
    """The best candidate of a card: a good match first, then the highest check_score and similarity."""
    return max(group, key=lambda r: (r["check_good"], r["check_score"], float(r["similarity"] or 0)))


def candidates(group):
    return f"{group[0]['match_stat']}" + (f", best of {len(group)} candidates" if len(group) > 1 else "")


def select(group):
    """The rows of one card to include, as (tier, row, reason); row has check_good, check_score, check_notes."""
    checked(group)
    stat = group[0]["match_stat"]
    picked = []
    for row in group:
        if row["safe_match"] == "1":
            picked.append(("1a", row, "safe_match=1, check agrees") if row["check_good"] else
                          ("1b", row, "safe_match=1, check disagrees"))
    if stat == "Single":
        row = group[0]
        if row["safe_match"] != "1" and row["check_good"]:
            picked.append(("2", row, "Single, good match on the fields"))
    elif stat == "Unqualified":
        row = group[0]
        if row["safe_match"] != "1" and row["check_good"]:
            picked.append(("5", row, "Unqualified, good match on the fields"))
    elif stat == "Multiple":
        top = best(group)
        if top["check_good"] and top["safe_match"] != "1":
            picked.append(("3", top, f"best of {len(group)} Multiple candidates"))
        for row in group:
            if row is not top and row["safe_match"] != "1" and row["check_good"] and any(row.get(h) for h in HOLDINGS):
                held = ", ".join(h.split("_")[0].capitalize() for h in HOLDINGS if row.get(h))
                picked.append(("4", row, f"other Multiple candidate, holding {held}"))
    return picked


def full_title(row):
    """The card title with its remainder: "Kemi" + "en lärobok" -> "Kemi en lärobok"."""
    return " ".join(p for p in (row["title"].strip(), (row.get("remainder_of_title") or "").strip()) if p)


def number(value):
    """Numeric strings as numbers in the xlsx (no "number stored as text"); others as they are."""
    if isinstance(value, str) and re.fullmatch(r"-?(0|[1-9]\d*)(\.\d+)?", value):
        return float(value) if "." in value else int(value)
    if isinstance(value, str):
        # control characters (e.g. a LaTeX "\frac" read as a form feed) are not allowed in xlsx
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
    return value if value != "" else None


def write_xlsx(path, tiers, columns, summary):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    bold = Font(bold=True)
    for label, value in summary:
        ws.append([label, value])
        ws.cell(ws.max_row, 1).font = bold
    ws.append([])
    ws.append(["Tier", "Rows", "Meaning", "What to do"])
    for cell in ws[ws.max_row]:
        cell.font = bold
    for tier, (sheet, colour, meaning, action) in TIERS.items():
        ws.append([sheet, len(tiers[tier]), meaning, action])
        for cell in ws[ws.max_row]:
            cell.fill = PatternFill("solid", fgColor=colour)
    ws.append([])
    ws.append(["Score", "0-100: title 60, author 20 (missing 10), year 15 (±1 year 8), place 5 (missing 2.5)"])
    ws.append(["Libris columns", "shaded grey on the tier sheets"])
    for letter, width in zip("ABCD", (24, 12, 72, 66)):
        ws.column_dimensions[letter].width = width

    headings = dict(LEADING)
    # snake_case -> "Shelf heading"; camelCase names (shelfMark, shelfLabel) are kept as they are
    heading = lambda c: headings.get(c, c if c != c.lower() else c.replace("_", " ").capitalize())
    libris = {c for c in columns if c.startswith("source_") or c in ("libris_id", "similarity", *HOLDINGS)}
    for tier, (sheet, colour, _, _) in TIERS.items():
        ws = wb.create_sheet(sheet)
        ws.sheet_properties.tabColor = colour
        ws.append([heading(c) for c in columns])
        for cell in ws[1]:
            cell.font = bold
            cell.fill = PatternFill("solid", fgColor=colour)
        grey = [i for i, c in enumerate(columns, 1) if c in libris]
        link_col = columns.index("libris_id") + 1
        rows = sorted(tiers[tier], key=lambda r: (-(r.get("check_score") or 0), int(r["id"]) if r["id"].isdigit() else 0))
        for n, row in enumerate(rows, 2):
            ws.append([number(row.get(c, "")) for c in columns])
            for i in grey:
                ws.cell(n, i).fill = GREY
            link = ws.cell(n, link_col)
            if isinstance(link.value, str) and link.value.startswith("http"):
                link.hyperlink = link.value
                link.font = LINK
        for i, c in enumerate(columns, 1):
            ws.column_dimensions[get_column_letter(i)].width = WIDTHS.get(c, max(10, len(heading(c)) + 3))
        ws.freeze_panes = "B2"
        ws.auto_filter.ref = ws.dimensions
    wb.save(path)


def main():
    parser = argparse.ArgumentParser(description="Compile the reasonably safe Libris matches from *_enhanced.csv files.")
    parser.add_argument("input_dir", help="directory with *_enhanced.csv files")
    parser.add_argument("--output-xlsx", help="xlsx file to write (default safe_matches_<input_dir name>_<yymmdd>.xlsx)")
    args = parser.parse_args()
    output = args.output_xlsx or (f"safe_matches_{os.path.basename(os.path.normpath(args.input_dir))}_"
                                  f"{date.today():%y%m%d}.xlsx")

    paths = sorted(glob.glob(os.path.join(args.input_dir, "*_enhanced.csv")))
    if not paths:
        parser.error(f"no *_enhanced.csv files in {args.input_dir}")
    original, tiers = None, {tier: [] for tier in TIERS}
    rows_read, cards, left_out = 0, 0, Counter()
    for path in paths:
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            original = original or reader.fieldnames
            for _, group in groupby(reader, key=lambda r: (r["id"], r["edition_idx"])):
                group = list(group)
                rows_read += len(group)
                cards += 1
                no_match = group[0]["match_stat"] == "No match"
                if group[0]["reference_card"] == "1":
                    if no_match:
                        row, reason = group[0], "Reference card, no match"
                    else:
                        row, reason = best(checked(group)), f"Reference card, {candidates(group)}"
                        left_out["reference_card=1"] += len(group)
                    tiers["ref"].append({**row, "title": full_title(row), "reason": reason})
                if no_match:
                    reason = "No match, reference card" if group[0]["reference_card"] == "1" else "No match"
                    tiers["no"].extend({**row, "title": full_title(row), "reason": reason} for row in group)
                    continue
                if group[0]["reference_card"] == "1":
                    continue
                picked = select(group)
                for tier, row, reason in picked:
                    tiers[tier].append({**row, "title": full_title(row), "reason": reason})
                if not picked:
                    row = best(group)
                    tiers["rejected"].append({**row, "title": full_title(row),
                                              "reason": f"{candidates(group)}, check fails"})

    # the holding columns are only there when enhance_outfile.py ran with the Libris holding lookup
    lead = [c for c, _ in LEADING if c not in HOLDINGS or c in original]
    # remainder_of_title is part of title; card and edition_idx are not needed in the output
    columns = lead + [c for c in original if c not in lead and c not in ("remainder_of_title", "card", "edition_idx")]
    written = [row for tier, rows in tiers.items() if tier not in NOT_MATCHES for row in rows]
    summary = [("Source", os.path.abspath(args.input_dir)), ("Files read", len(paths)), ("Rows read", rows_read),
               ("Cards read", cards), ("Rows in no tier, matched reference_card=1", left_out["reference_card=1"]),
               ("No match (own sheet)", len(tiers["no"])),
               ("Rejected matches, cards (own sheet)", len(tiers["rejected"])),
               ("Reference cards (own sheet)", len(tiers["ref"])), ("Matches (rows written)", len(written)),
               ("Cards covered", len({r["id"] for r in written})), ("Created", date.today().isoformat())]
    write_xlsx(output, tiers, columns, summary)

    for label, value in summary[1:]:
        print(f"{label}: {value}")
    for tier, rows in tiers.items():
        print(f"  {TIERS[tier][0]}: {len(rows)}")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
