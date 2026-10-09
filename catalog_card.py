from typing import List, Optional
from pydantic import BaseModel, Field

class IpacCatalogCard(BaseModel):
    """Field descriptions hold the exact prompt wording tested against the VLM, including notations (spaces etc.) — they are
    injected into the extraction prompt verbatim (see field_instructions), so any rewording
    changes model behavior and should be re-verified against a few sample cards."""

    heading: Optional[str] = Field(None, description=(
            ' - always in the top left corner, underlined with a straight or dotted line, return only the underlined part as heading, '
            'Sometimes it is the titel or author, in these cases it should be included in the title or author field,' \
            'i.e. both heading and title/author should be included in the response, otherwise heading should be included as is, '
            'include commas and dots as is'
        ))
    authors: List[str] = Field(default_factory=list, description=(
        ' (surnames are often underlined and sometimes following the first name, "/" is often used '
        'to mark calling name, / should be removed in response), include commas and dots as is, '
        'multiple authors are usually seaparated with "&" or "and" or "och", return multiple as a list'
    ))
    editors: List[str] = Field(default_factory=list, description=(
        ' (usually preceded by "ed" or "ed." or "red." or "redaktör" or "editor") and in the form '
        '"firstname lastname" (if possible to determine, otherwise return as is) '
        ' if authors are present, editors could be omitted in response'
    ))
    title: Optional[str] = Field(None, description=(
        ' - usually the line below authors, should never start with "=" (then it is a series title instead), '
        'include commas and dots as is'
    ))
    language: Optional[str] = Field(None, description=(
        ' - if possible try and determine the language of title, return as iso-639-2 code [eg. "eng" for '
        'English, "swe" for Swedish, "ger" for German], otherwise return null'
    ))
    place_of_publication: Optional[str] = Field(None, description=(
        ', sometimes handwritten within square brackets, e.g. "[Stockholm]" or "[Uppsala]" '
    ))
    year_of_publication: Optional[str] = Field(None, description=(
        ' - if possible, return as a 4-digit year (string), otherwise return as is (e.g. "1950-")'
    ))
    extent: Optional[str] = Field(None, description=(
        ' - number of pages, (often preceded or followed by "s." or "sidor" or or "s" or "p" or "pp")'
    ))
    edition: Optional[str] = Field(None, description=(
        ' - usually numeric and followed by "uppl." or "uppl" or "upplaga" or "edition" or "ed." or "ed" or "utgåva" or "utg"'
    ))
    format: List[str] = Field(default_factory=list, description=(
        ' - Example of formats are ["Br.", "Br", "(Br)", "(Br.)", "4:o", "8:o", "12:o", "Fol"], '
        'often handwritten'
    ))
    shelf: Optional[str] = Field(None, description=(
        ' (often in the form of a handwritten square root symbol followed by digits, e.g. '
        '"√" + "2023", sometimes preceded by a handwritten abbreviation, e.g. "br" or "hylla" or "fol") that should be included in response '
        'or a square root symbol that should be replaced with "V" in response. Can also be a handwritten note in the lower right part of the card, consisting of an acronym followed by digits i.e. "TA 123". ' \
        'This can also be follwed by square brackets, i.e. "[Stockholm]" that should be included in response. '
        'Can also be a similair code in the top right corner that does not start with "+", e.g. "VM 745" (a top right code starting with "+" is classification_code). '
        'It does not always have a leading square root symbol or contain digits, i.e. can be "Q". '
        'If shelf not found, return classification_code as shelf if present. If shelf or classification_code not found on the card, return null.'
    ))
    classification_code: Optional[str] = Field(None, description=(
        ' (only in the top right corner, never the heading, normally hand written, usually in the format letters and '
        'numbers, i.e. "+QC 21", almost always preceded by "+" that should not be included in response, '
        'sometimes preceeded by a handwritten abbreviation [e.g. "br] that should not be included in response; '
        'a code in the top right corner without a leading "+" is shelf, not classification_code)'
    ))
    items: List[str] = Field(default_factory=list, description=(
        ' (repeatable, usually located in the bottom left corner or centered, normally notated accession '
        'numbers [short year + number, e.g. "53.123"]), sometimes preceded by an abbreviation, e.g. "Sv.", '
        'that should be included in response, usually typed, remove any trailing dots "." from items in response, '
        'only accession numbers containing digits, never the bottom_note acronym [e.g. "IJ" or "kh"])'
    ))
    source_publication: Optional[str] = Field(None, description=' (usually preceded by "in:" or "i:" or "ur:")')
    series: Optional[str] = Field(None, description=(
        ' - often preceded by "=" or "serie" (should not be included in response), can be enclosed in '
        'slashes ("/") or parentheses, eg. "=Paper. ...." or "serie: Papers - ....", please include the '
        'full string after "=" or "serie" in response (can include multiple ".")'
    ))
    reference: Optional[str] = Field(None, description=' (usually preceded by (case insensitive) "se:" or "se " or "Se;" or "hänvis" or "ref:" or "I:". Author name(s) or subject on top left is usually preceeded by "+")')
    notes: Optional[str] = None
    bottom_note: Optional[str] = Field(None, description=' (bottom center, usually an acronym, e.g. ["vb" or "kh"])')
    systematic_card: bool = Field(False, description=(
        ', true or false, return true if the card only consists of a single call number and description or keywords, and no title or author/editor etc., ' \
        'usually in the top right corner, '
        '(otherwise return false)'
    ))
    reference_card: bool = Field(False, description=', true or false, return true if reference has a value, otherwise return false')
    offprint_card: bool = Field(False, description=(
            ', true or false, return true if the card describes an offprint (source usually indicated by "Ur:" or "ur:" '
            'followed by a source_publication), otherwise return false'
    ))
    article_reference_card: bool = Field(False, description=(
        ', true or false, return true if the card is a reference to an article (usually indicated by "i:" or "in:" '
        'followed by a journal name and sometimes a volume/issue/year), otherwise return false'
    ))
    serial_publication_card: bool = Field(False, description=(
        ', true or false, usually indicated by year_of_publication being a range (e.g. "1950-") or multiple '
        'years (e.g. "1990, 1992, 1995"), often has information about volume ("vol." or "Vol.")'
    ))
    multipart_work_card: bool = Field(False, description=(
        ', true or false, return true if the card is describing a multipart work, usually identified with "Bd" or '
        'Band" or "bd." or "Bd" followed by numbers, eg "Bd 1-2" when adjacent to the title (only), '
        'Often the card will have multiple parts listed on separate lines, i.e. "1 (1926)", "2 (1930)", "3 (abcd)" etc. and also multiple items,'
        'otherwise return false'
    ))
    monograph_card: bool = Field(False, description=(
        ', true or false, return true if all the previous are false (multipart_work_card excluded, could be true in this case) and the card has a title and author/editor, otherwise return false. Return 0 if the card is a reference card, serial publication card, or multipart work card'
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

def field_instructions(fields):
    lines = []
    for name in fields:
        description = IpacCatalogCard.model_fields[name].description or ""
        lines.append(f"- {name}{description}")
    return "\n".join(lines)
