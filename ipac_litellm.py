import os
import shutil
import base64
import json
import mimetypes
import subprocess
import sys
import requests
from dotenv import load_dotenv

from catalog_card import IpacCatalogCard, QUALITY_FIELDS, field_instructions

load_dotenv()

litellm_base_url = os.environ.get("LITELLM_BASE_URL", "http://localhost:4000").rstrip("/")
litellm_api_key = os.environ.get("LITELLM_API_KEY", "")
litellm_timeout = float(os.environ.get("LITELLM_TIMEOUT", "60"))  # seconds
# json_schema (strict structure), json_object (any valid JSON) or none - depends on what the model behind the proxy supports
litellm_response_format = os.environ.get("LITELLM_RESPONSE_FORMAT", "json_schema").lower()
vlm_model = os.environ.get("LITELLM_VLM_MODEL", "gpt-4o")
# Qwen3.x on vLLM thinks by default, which makes card extraction far slower (minutes instead of seconds)
litellm_enable_thinking = os.environ.get("LITELLM_ENABLE_THINKING", "false").lower() == "true"
# 0 = deterministic output, so runs are repeatable and prompt changes can be compared
litellm_temperature = float(os.environ.get("LITELLM_TEMPERATURE", "0"))
# Cap on answer length; a normal card needs ~500 tokens. With json_schema the model occasionally gets stuck
# emitting whitespace forever, the cap stops that and the request is retried once (0 = no cap)
litellm_max_tokens = int(os.environ.get("LITELLM_MAX_TOKENS", "2000"))
use_tesseract = os.environ.get("USE_TESSERACT", "true").lower() == "true"
use_vlmocr = os.environ.get("USE_VLMOCR", "false").lower() == "true"
vlmocr_model = os.environ.get("LITELLM_VLMOCR_MODEL", vlm_model)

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

def chat_completion(model, prompt, image_url, response_format=None):
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": image_url}},
            ]
        }],
        "temperature": litellm_temperature,
        "chat_template_kwargs": {"enable_thinking": litellm_enable_thinking}
    }
    if response_format:
        payload["response_format"] = response_format
    if litellm_max_tokens > 0:
        payload["max_tokens"] = litellm_max_tokens

    headers = {"Content-Type": "application/json"}
    if litellm_api_key:
        headers["Authorization"] = f"Bearer {litellm_api_key}"

    for attempt in (1, 2):
        response = requests.post(
            f"{litellm_base_url}/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=litellm_timeout
        )
        response.raise_for_status()
        choice = response.json()["choices"][0]
        if choice.get("finish_reason") != "length" or attempt == 2:
            break
        print(f"  Response cut off at max {litellm_max_tokens} tokens (runaway output), retrying once...")
    return (choice["message"]["content"] or "").strip()

def vlmocr_ocr(image_url):
    return chat_completion(
        vlmocr_model,
        "Transcribe all text visible on this scanned document page, including both typed and "
        "handwritten text, in natural reading order. Return plain text only, no explanation.",
        image_url
    )

def card_response_format():
    if litellm_response_format == "json_schema":
        return {
            "type": "json_schema",
            "json_schema": {"name": "ipac_catalog_card", "schema": IpacCatalogCard.model_json_schema()}
        }
    if litellm_response_format == "json_object":
        return {"type": "json_object"}
    return None

def litellm_ocr(image_path):
    mime_type = mimetypes.guess_type(image_path)[0] or "image/jpeg"
    with open(image_path, "rb") as f:
        image_data = base64.standard_b64encode(f.read()).decode("utf-8")
    image_url = f"data:{mime_type};base64,{image_data}"

    typed_text = tesseract_ocr(image_path) if use_tesseract else None
    vlmocr_text = vlmocr_ocr(image_url) if use_vlmocr else None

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

    text = chat_completion(vlm_model, prompt, image_url, card_response_format())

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
        print("Usage: python ipac_litellm.py <image_path>")
        sys.exit(1)

    response_json = litellm_ocr(sys.argv[1])
    print("Response for " + sys.argv[1] + ":")
    print(json.dumps(response_json, indent=2, ensure_ascii=False))
