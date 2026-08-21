import os
import ollama
import base64
import json
import subprocess
import sys
from typing import List, Optional
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()

vlm_model = os.environ.get("VLM_MODEL", "qwen2.5vl:7b")

class IpacCatalogCard(BaseModel):
    """Field descriptions hold the exact prompt wording tested against the VLM, including notations (spaces etc.) — they are
    injected into the extraction prompt verbatim (see _field_instructions), so any rewording
    changes model behavior and should be re-verified against a few sample cards."""

    authors: List[str] = Field(default_factory=list, description=(
        ' (surnames are often underlined and sometimes following the first name, "/" is often used '
        'to mark calling name, / should be excluded in response), include commas and dots as is, '
        'return multiple as a list'
    ))
    editors: List[str] = Field(default_factory=list, description=(
        ' (usually preceded by "ed" or "ed." or "red." or "redaktör" or "editor") and in the form '
        '"firstname lastname" (if possible to determine, otherwise return as is)'
    ))
    title: Optional[str] = Field(None, description=(
        ' - usually the line below authors, should never start with "=" (then it is a series instead), '
        'include commas and dots as is'
    ))
    language: Optional[str] = Field(None, description=(
        ' - if possible try and determine the language of title, return as iso-639-2 code [eg. "eng" for '
        'English, "swe" for Swedish, "ger" for German], otherwise return null'
    ))
    place_of_publication: Optional[str] = None
    publisher: Optional[str] = None
    year_of_publication: Optional[str] = None
    extent: Optional[str] = Field(None, description=(
        ' - number of pages, (often preceded or followed by "s." or "sidor" or or "s" or "p" or "pp")'
    ))
    format: List[str] = Field(default_factory=list, description=(
        ' - Example of formats are ["Br.", "Br", "(Br)", "(Br.)", "4:o", "8:o", "12:o", "Fol"], '
        'sometimes handwritten'
    ))
    source_publication: Optional[str] = Field(None, description=' (usually preceded by "in:" or "i:" or "ur:")')
    series: Optional[str] = Field(None, description=(
        ' - often preceded by "=" or "serie" (should not be included in response), can be enclosed in '
        'slashes ("/") or parentheses, eg. "=Paper. ...." or "serie: Papers - ....", please include the '
        'full string after "=" or "serie" in response (can include multiple ".")'
    ))
    isbn: Optional[str] = None
    classification_code: Optional[str] = Field(None, description=(
        ' (usually in the top right corner, normally hand written, usually in the format letters and '
        'numbers, i.e. "QC 21", sometimes preceeded by a handwritten abbreviation [e.g. "br] that should '
        'not be included in response, sometimes preceded by "+" that should not be included in response)'
    ))
    shelf: Optional[str] = Field(None, description=(
        ' (in the form of a square root symbol followed by a string, e.g. "√123-456", often preceded by '
        'a handwritten abbreviation, e.g. "br" or "hylla"), square root symbol should be replaced with '
        '"V" in response'
    ))
    call_number: Optional[str] = Field(None, description=(
        ' (usually in the top right corner, first alphabetic part of classification_code, e.g. "QB ", '
        'if "Shelf" is present, call_number call_number can be excluded in response'
    ))
    main_heading: Optional[str] = Field(None, description=(
        ' - usually in top left corner, often in the form of a single word or short sentence, usually '
        'underlined with a dashed line, e.g. "Physics" (underlined with dashed line)'
    ))
    subject_headings: List[str] = Field(default_factory=list, description=' (as a list if there are multiple)')
    items: List[str] = Field(default_factory=list, description=(
        ' (repeatable, usually located in the bottom left corner or centered, normally notated accession '
        'numbers [short year + number, e.g. "53.123"]), sometimes preceded by an abbreviation, e.g. "Sv.", '
        'that should be included in response, usually typed, remove any trailing dots "." from items in response)'
    ))
    reference: Optional[str] = Field(None, description=' (usually preceded by "se: " or "se " or "hänvis" or "ref:" or "I:")')
    notes: Optional[str] = None
    bottom_note: Optional[str] = Field(None, description=' (bottom center, usually an acronym, e.g. ["vb" or "kh"])')
    systematic_card: bool = Field(False, description=(
        ', 1 or 0, return 1 if the card only consists of a single call number and short description '
        '(otherwise return 0)'
    ))
    reference_card: bool = Field(False, description=', 1 or 0, return 1 if reference has a value, otherwise return 0')
    article_reference_card: bool = Field(False, description=(
        ', 1 or 0, return 1 if the card is a reference to an article (usually indicated by "i:" or "in:" '
        'or "ur:" followed by a journal name and sometimes a volume/issue/year), otherwise return 0'
    ))
    serial_publication_card: bool = Field(False, description=(
        ', 1 or 0, usually indicated by year_of_publication being a range (e.g. "1950-") or multiple '
        'years (e.g. "1990, 1992, 1995"), often has information about volume ("vol." or "Vol.")'
    ))
    multipart_work_card: bool = Field(False, description=(
        ', 1 or 0, return 1 if the card is describing a multipart work, usually identified with "Bd" or '
        'Band" or "bd." or "Bd" followed by numbers, eg "Bd 1-2" , otherwise return 0'
    ))
    monograph_card: bool = Field(False, description=(
        ', 1 or 0, return 1 if all the previous are 0 and the card has a title and author/editor, otherwise return 0'
    ))
    needs_review: bool = Field(False, description=(
        ' (true/false — set true if you are uncertain about any part of the transcription and/or overall '
        'confidence is classified as low)'
    ))
    review_reasons: List[str] = Field(default_factory=list, description=(
        ' (a list of specific reasons if needs_review is true, e.g. ["ambiguous call numbers","author name '
        'unclear", "possible smudge on year", "handwriting difficult to read"])'
    ))
    confidence: Optional[str] = Field(None, description=' (overall confidence as "high", "medium", or "low")')

QUALITY_FIELDS = ("needs_review", "review_reasons", "confidence")

def _field_instructions(fields):
    lines = []
    for name in fields:
        description = IpacCatalogCard.model_fields[name].description or ""
        lines.append(f"- {name}{description}")
    return "\n".join(lines)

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
{_field_instructions(content_fields)}
Also include these quality/review fields:
{_field_instructions(QUALITY_FIELDS)}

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
        return IpacCatalogCard.model_validate_json(text).model_dump()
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
