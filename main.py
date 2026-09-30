import argparse
import csv
import glob
import json
import os
import time

import requests
from dotenv import load_dotenv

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


def process_images(img_dir, out_dir, backend, libris_match):
    ocr, vlm_model = load_backend(backend)
    if libris_match:
        from libris_match import match_card

    os.makedirs(out_dir, exist_ok=True)
    image_paths = sorted(glob.glob(os.path.join(img_dir, "*.jpeg")))

    rows = []
    for i, image_path in enumerate(image_paths):
        if i > 0 and batch_pause_every > 0 and batch_pause_seconds > 0 and i % batch_pause_every == 0:
            print(f"Processed {i} cards, pausing {batch_pause_seconds:g} seconds...")
            time.sleep(batch_pause_seconds)

        name = os.path.splitext(os.path.basename(image_path))[0]
        print(f"Processing {image_path}...")

        try:
            card = ocr(image_path)
        except requests.exceptions.Timeout as e:
            print(f"  Timeout: no response from the LLM API within the time limit, skipping to next card ({e})")
            rows.append((name, "", "", "", vlm_model, "Error", "", "", "", f"OCR timed out: {e}"))
            continue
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

        if not libris_match:
            rows.append((name, title, year, monograph_card, card_vlm, "Not matched", "", "", "", "Libris matching disabled"))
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


def parse_args():
    parser = argparse.ArgumentParser(description="OCR IPAC catalog cards and optionally match them against Libris.")
    parser.add_argument("--libris_match", type=int, choices=[0, 1], default=0,
                        help="1 = match each card against Libris, 0 = OCR only (default: 0)")
    parser.add_argument("--img_dir", default=os.environ.get("IMG_DIR", "img"),
                        help="Directory with the input card images (*.jpeg) (default: IMG_DIR from env, else img)")
    parser.add_argument("--json_output", default="./output",
                        help="Directory for the per-card JSON files (default: ./output)")
    parser.add_argument("--backend", choices=["ollama", "litellm"], default="ollama",
                        help="OCR/VLM backend (default: ollama)")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    rows = process_images(args.img_dir, args.json_output, args.backend, args.libris_match)
    write_tsv(rows)
    print(f"\nWrote {len(rows)} rows to {results_tsv}")
