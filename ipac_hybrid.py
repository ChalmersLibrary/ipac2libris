import os
import ollama
import base64
import json
import subprocess
import sys
from dotenv import load_dotenv

from catalog_card import IpacCatalogCard, QUALITY_FIELDS, field_instructions

load_dotenv()

vlm_model = os.environ.get("VLM_MODEL", "qwen2.5vl:7b")

def tesseract_ocr(image_path):
    result = subprocess.run(
        ["tesseract", image_path, "-", "-l", "swe", "--psm", "6",
         "-c", "load_system_dawg=0", "-c", "load_freq_dawg=0"],
        capture_output=True, text=True, check=True
    )
    return result.stdout.strip()

def ollama_ocr(image_path):
    with open(image_path, "rb") as f:
        image_data = base64.standard_b64encode(f.read()).decode("utf-8")

    typed_text = tesseract_ocr(image_path)

    content_fields = [name for name in IpacCatalogCard.model_fields if name not in QUALITY_FIELDS]

    prompt = f"""This is a scanned type written library catalog card with handwritten notes.

A dedicated OCR engine already transcribed the TYPED text on this card. Treat this transcription as authoritative for typed characters (it does not make the language-model-style substitutions a vision model can make, e.g. reading a word as a different but similar-looking one). It may be missing or garbled where text is handwritten, stamped, faint, or where the OCR engine's layout detection failed — for those parts, and for anything the transcription does not cover, rely on the image directly.

--- OCR transcription (typed text only, may be incomplete) ---
{typed_text}
--- end OCR transcription ---

Using both the image and the OCR transcription above, extract these fields if present:
{field_instructions(content_fields)}
Also include these quality/review fields:
{field_instructions(QUALITY_FIELDS)}

Return as JSON only, no explanation."""

    response = ollama.chat(
        model=vlm_model,
        format=IpacCatalogCard.model_json_schema(),
        options={
                'num_ctx': 16384  # default is 4096, increase if needed for larger context
                },
        messages=[{
            "role": "user",
            "content": prompt,
            "images": [image_data]
        }]
    )

    text = response["message"]["content"].strip()

    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()

    try:
        result = IpacCatalogCard.model_validate_json(text).model_dump()
        result["vlm"] = vlm_model
        return result
    except (json.JSONDecodeError, ValueError) as e:
        print(f"JSON parse error: {e}")
        print(f"Raw response:\n{text}")
        return {"error": "parse_failed", "raw": text}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python ipac_hybrid.py <image_path>")
        sys.exit(1)

    response_json = ollama_ocr(sys.argv[1])
    print("Response for " + sys.argv[1] + ":")
    print(json.dumps(response_json, indent=2, ensure_ascii=False))
