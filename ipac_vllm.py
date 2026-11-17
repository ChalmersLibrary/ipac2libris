import os
import base64
import json
import mimetypes
import sys
import time
import requests
from dotenv import load_dotenv

from catalog_card import IpacCatalogCard, QUALITY_FIELDS, add_review_flag, field_instructions
from utils.ocr_tesseract import cached_tesseract_ocr

load_dotenv()

vllm_base_url = os.environ.get("VLLM_BASE_URL", "http://localhost:4000").rstrip("/")
vllm_api_key = os.environ.get("VLLM_API_KEY", "")
vllm_timeout = float(os.environ.get("VLLM_TIMEOUT", "60"))  # seconds
# json_schema (strict structure), json_object (any valid JSON) or none - depends on what the model behind the proxy supports
vllm_response_format = os.environ.get("VLLM_RESPONSE_FORMAT", "json_schema").lower()
vlm_model = os.environ.get("VLLM_VLM_MODEL", "gpt-4o")
# Qwen3.x on vLLM thinks by default, which makes card extraction far slower (minutes instead of seconds)
vllm_enable_thinking = os.environ.get("VLLM_ENABLE_THINKING", "false").lower() == "true"
# 0 = deterministic output, so runs are repeatable and prompt changes can be compared
vllm_temperature = float(os.environ.get("VLLM_TEMPERATURE", "0"))
# Cap on answer length; a normal card needs ~500 tokens. With json_schema the model occasionally gets stuck
# emitting whitespace forever, the cap stops that and the request is retried once (0 = no cap)
vllm_max_tokens = int(os.environ.get("VLLM_MAX_TOKENS", "2000"))
use_tesseract = os.environ.get("USE_TESSERACT", "false").lower() == "true"
use_vlmocr = os.environ.get("USE_VLMOCR", "false").lower() == "true"
vlmocr_model = os.environ.get("VLLM_VLMOCR_MODEL", vlm_model)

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
        "temperature": vllm_temperature,
        "chat_template_kwargs": {"enable_thinking": vllm_enable_thinking}
    }
    if response_format:
        payload["response_format"] = response_format
    if vllm_max_tokens > 0:
        payload["max_tokens"] = vllm_max_tokens

    headers = {"Content-Type": "application/json"}
    if vllm_api_key:
        headers["Authorization"] = f"Bearer {vllm_api_key}"

    # prompt (sent) and completion (received) tokens of all attempts, the cut-off one included
    tokens_sent = tokens_received = 0
    for attempt in (1, 2):
        response = requests.post(
            f"{vllm_base_url}/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=vllm_timeout
        )
        response.raise_for_status()
        body = response.json()
        usage = body.get("usage") or {}
        tokens_sent += usage.get("prompt_tokens") or 0
        tokens_received += usage.get("completion_tokens") or 0
        print(f"  {model}: {usage.get('prompt_tokens')} tokens sent, {usage.get('completion_tokens')} received")
        choice = body["choices"][0]
        if choice.get("finish_reason") != "length" or attempt == 2:
            break
        print(f"  Response cut off at max {vllm_max_tokens} tokens (runaway output), retrying once...")
    return (choice["message"]["content"] or "").strip(), (tokens_sent, tokens_received)

def vlmocr_ocr(image_url):
    return chat_completion(
        vlmocr_model,
        "Transcribe all text visible on this scanned document page, including both typed and "
        "handwritten text, in natural reading order. Return plain text only, no explanation.",
        image_url
    )

def card_response_format():
    if vllm_response_format == "json_schema":
        schema = IpacCatalogCard.model_json_schema()
        # every key required (null still allowed where the field is Optional): otherwise the model can skip keys,
        # e.g. items, source_publication and series between shelf and shelf_heading
        schema["required"] = list(schema["properties"])
        return {
            "type": "json_schema",
            "json_schema": {"name": "ipac_catalog_card", "schema": schema}
        }
    if vllm_response_format == "json_object":
        return {"type": "json_object"}
    return None

def vllm_ocr(image_path):
    start_time = time.perf_counter()
    mime_type = mimetypes.guess_type(image_path)[0] or "image/jpeg"
    with open(image_path, "rb") as f:
        image_bytes = f.read()
    if not image_bytes:
        # an empty scan would only get a vague "cannot identify image file" 400 from the server
        raise ValueError(f"Empty image file (0 bytes): {image_path}")
    image_data = base64.standard_b64encode(image_bytes).decode("utf-8")
    image_url = f"data:{mime_type};base64,{image_data}"

    typed_text = cached_tesseract_ocr(image_path) if use_tesseract else None
    vlmocr_text, (tokens_sent, tokens_received) = vlmocr_ocr(image_url) if use_vlmocr else (None, (0, 0))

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

    text, (card_sent, card_received) = chat_completion(vlm_model, prompt, image_url, card_response_format())
    tokens_sent += card_sent
    tokens_received += card_received

    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()

    try:
        result = add_review_flag(IpacCatalogCard.model_validate_json(text).model_dump())
        result["vlm"] = vlm_model
        # whole card in seconds, with ms precision, incl. the optional OCR passes
        result["processing_time"] = round(time.perf_counter() - start_time, 3)
        # all requests for the card, incl. the optional VLMOCR pass and a retried cut-off answer
        result["tokens_sent"] = tokens_sent
        result["tokens_received"] = tokens_received
        return result
    except (json.JSONDecodeError, ValueError) as e:
        print(f"JSON parse error: {e}")
        print(f"Raw response:\n{text}")
        return {"error": "parse_failed", "raw": text}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python ipac_vllm.py <image_path>")
        sys.exit(1)

    response_json = vllm_ocr(sys.argv[1])
    print("Response for " + sys.argv[1] + ":")
    print(json.dumps({k: v for k, v in response_json.items() if v is not None}, indent=2, ensure_ascii=False))

