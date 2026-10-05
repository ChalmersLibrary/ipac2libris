import os
import shutil
import ollama
import base64
import json
import subprocess
import sys
from dotenv import load_dotenv

from catalog_card import IpacCatalogCard, QUALITY_FIELDS, field_instructions

load_dotenv()

vlm_model = os.environ.get("VLM_MODEL", "qwen2.5vl:7b")
# 0 = deterministic output, so runs are repeatable and prompt changes can be compared
vlm_temperature = float(os.environ.get("VLM_TEMPERATURE", "0"))
use_tesseract = os.environ.get("USE_TESSERACT", "true").lower() == "true"
use_vlmocr = os.environ.get("USE_VLMOCR", "false").lower() == "true"
vlmocr_model = os.environ.get("VLMOCR_MODEL", "richardyoung/olmocr2:7b-q8")

def find_tesseract():
    # TESSERACT_CMD overrides; otherwise PATH, then the default Windows install dirs (the installer doesn't add it to PATH):
    # Program Files for "install for all users", %LOCALAPPDATA% (with or without Programs) for "install just for me"
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    candidates = [os.environ.get("TESSERACT_CMD"), shutil.which("tesseract"),
                  os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tesseract-OCR", "tesseract.exe"),
                  os.path.join(local_app_data, "Tesseract-OCR", "tesseract.exe") if local_app_data else None,
                  os.path.join(local_app_data, "Programs", "Tesseract-OCR", "tesseract.exe") if local_app_data else None]
    for cmd in candidates:
        if cmd and os.path.isfile(cmd):
            return cmd
    tried = "\n  ".join(repr(c) for c in candidates if c)
    sys.exit("Tesseract not found. Install it, add it to PATH or set TESSERACT_CMD in .env "
             f"(or set USE_TESSERACT=false). Tried:\n  {tried}")

def tesseract_ocr(image_path):
    # Tesseract outputs UTF-8; without an explicit encoding Windows decodes it as cp1252 and garbles å/ä/ö
    try:
        result = subprocess.run(
            [find_tesseract(), image_path, "-", "-l", "swe", "--psm", "6",
             "-c", "load_system_dawg=0", "-c", "load_freq_dawg=0"],
            capture_output=True, text=True, encoding="utf-8", check=True
        )
    except subprocess.CalledProcessError as e:
        # e.g. Swedish language data (swe.traineddata) not installed
        raise RuntimeError(f"Tesseract failed: {e.stderr.strip()}") from e
    return result.stdout.strip()

def vlmocr_ocr(image_data):
    response = ollama.chat(
        model=vlmocr_model,
        options={'num_ctx': 8192, 'temperature': vlm_temperature},
        messages=[{
            "role": "user",
            "content": (
                "Transcribe all text visible on this scanned document page, including both typed and "
                "handwritten text, in natural reading order. Return plain text only, no explanation."
            ),
            "images": [image_data]
        }]
    )
    return response["message"]["content"].strip()

def ollama_ocr(image_path):
    with open(image_path, "rb") as f:
        image_data = base64.standard_b64encode(f.read()).decode("utf-8")

    typed_text = tesseract_ocr(image_path) if use_tesseract else None
    vlmocr_text = vlmocr_ocr(image_data) if use_vlmocr else None

    content_fields = [name for name in IpacCatalogCard.model_fields if name not in QUALITY_FIELDS]

    anchor_intro = ""
    anchor_blocks = ""
    using_clause = "the image"

    if typed_text is not None:
        anchor_intro += (
            "A dedicated OCR engine already transcribed the TYPED text on this card. Treat this transcription as authoritative for typed characters (it does not make the language-model-style substitutions a vision model can make, e.g. reading a word as a different but similar-looking one). It may be missing or garbled where text is handwritten, stamped, faint, or where the OCR engine's layout detection failed — for those parts, and for anything the transcription does not cover, rely on the image directly.\n\n"
        )
        anchor_blocks += (
            "--- OCR transcription (typed text only, may be incomplete) ---\n"
            f"{typed_text}\n"
            "--- end OCR transcription ---\n\n"
        )
        using_clause = "both the image and the OCR transcription above"

    if vlmocr_text is not None:
        anchor_intro += (
            "A separate vision-based OCR model (VLMOCR) has also transcribed this card, covering both typed and handwritten text. Treat it as an additional reference alongside the image — it can still misread unclear handwriting, so verify against the image where it seems uncertain.\n\n"
        )
        anchor_blocks += (
            "--- VLMOCR transcription (typed and handwritten text, may be incomplete) ---\n"
            f"{vlmocr_text}\n"
            "--- end VLMOCR transcription ---\n\n"
        )
        using_clause = (
            "the image and the OCR transcription(s) above" if typed_text is not None
            else "both the image and the VLMOCR transcription above"
        )

    prompt = f"""This is a scanned type written library catalog card with handwritten notes.

{anchor_intro}{anchor_blocks}Using {using_clause}, extract these fields if present:
{field_instructions(content_fields)}
Also include these quality/review fields:
{field_instructions(QUALITY_FIELDS)}

Return as JSON only, no explanation."""

    response = ollama.chat(
        model=vlm_model,
        format=IpacCatalogCard.model_json_schema(),
        options={
                'num_ctx': 16384,  # default is 4096, increase if needed for larger context
                'temperature': vlm_temperature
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
