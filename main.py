import csv
import glob
import json
import os

from ipac_hybrid import ollama_ocr, vlm_model
from libris_match import match_card

img_dir = os.environ.get("IMG_DIR", "img")
out_dir = os.environ.get("OUT_DIR", "out")
results_tsv = os.environ.get("RESULTS_TSV", "libris_results.tsv")

confidence_labels = {
    "matched": "Matched",
    "possible": "Possible match",
    "no_match": "No match",
}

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


def process_images():
    os.makedirs(out_dir, exist_ok=True)
    image_paths = sorted(glob.glob(os.path.join(img_dir, "*.jpeg")))

    rows = []
    for image_path in image_paths:
        name = os.path.splitext(os.path.basename(image_path))[0]
        print(f"Processing {image_path}...")

        try:
            card = ollama_ocr(image_path)
        except Exception as e:
            print(f"  OCR failed: {e}")
            rows.append((name, "", "", "", vlm_model, "Error", "", "", "", f"OCR failed: {e}"))
            continue

        out_path = os.path.join(out_dir, f"{name}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(card, f, indent=2, ensure_ascii=False)

        title = card.get("title") or card.get("main_heading") or ""
        year = card.get("year_of_publication") or ""
        monograph_card = card.get("monograph_card", "")
        card_vlm = card.get("vlm", vlm_model)

        if card.get("error"):
            rows.append((name, title, year, monograph_card, card_vlm, "Error", "", "", "", f"OCR returned no parseable JSON: {card.get('raw', '')[:200]}"))
            continue

        try:
            match_result = match_card(card)
        except Exception as e:
            print(f"  Libris match failed: {e}")
            rows.append((name, title, year, monograph_card, card_vlm, "Error", "", "", "", f"Libris match failed: {e}"))
            continue

        result_label, citation, libris_id, score, notes = describe_match(match_result)
        print(f"  {result_label}: {citation}")
        rows.append((name, title, year, monograph_card, card_vlm, result_label, citation, libris_id, score, notes))

    return rows


def write_tsv(rows):
    with open(results_tsv, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(["ipac_ID", "ipac_title", "ipac_year", "monograph_card", "vlm", "match_result", "libris_citation", "libris_ID", "score", "notes"])
        writer.writerows(rows)


if __name__ == "__main__":
    rows = process_images()
    write_tsv(rows)
    print(f"\nWrote {len(rows)} rows to {results_tsv}")
