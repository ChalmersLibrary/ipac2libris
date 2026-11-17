from typing import List, Optional
from pydantic import BaseModel, Field

class IpacCatalogCard(BaseModel):
    """Field descriptions hold the exact prompt wording tested against the VLM, including notations (spaces etc.) — they are
    injected into the extraction prompt verbatim (see field_instructions), so any rewording
    changes model behavior and should be re-verified against a few sample cards."""

    heading: Optional[str] = Field(None, description=(
        ' - the first line in the top left corner, usually underlined with a straight or dotted handwritten line, '
        'often an author name, a title or a subject word. Always return it here, '
        'even if the same text is also returned as authors or title (then return it in both fields). '
        'Include commas, dots and a leading "+" as is, but only the underlined part. If there is no such line, return null'
    ))
    authors: List[str] = Field(default_factory=list, description=(
        ' (surnames are often underlined and sometimes following the first name, "/" is often used '
        'to mark calling name, "/" should be removed and NOT replaced with blanks (spaces) in response), include commas and dots as is, ' \
        'multiple authors are usually separated with "&" or "and" or "och" or ";" or ",". Only actual persons should be returned as authors, not headings like "standards" or "abstracts" or "subjects" or "annuals" or "proceedings" etc. '
        'Return multiple authors as a list'
    ))
    editors: List[str] = Field(default_factory=list, description=(
        ' (usually preceded by "ed" or "ed." or "red." or "Ed. by"or "redaktör" or "editor") and in the form "firstname lastname" '
        ' Can be located after the title, i.e. "title / ed. by editorname" or "title. Ed. by editorname" or "title / red. editorname" or "title. Redaktör editorname", '
        'If not possible to determine first and last name, return as is) '
    ))
    title: Optional[str] = Field(None, description=(
        ' - usually the line below authors, should never start with "=" (then it is a series title instead), '
        'Extract the Title Proper for MARC Field 245 $a. This is the primary name of the work on the card. '
        'Instruction: Extract the main title exactly as it appears. In older cards, the title often ends where a descriptive phrase (like "a novel") or an authors name begins. '
        'If there is no punctuation like a colon or slash to mark the end, stop extraction once the text shifts to describing the work or naming a person.") '
    ))
    remainder_of_title: Optional[str] = Field(None, description=(
        'Extract the remainder of Title for MARC Field 245 $b. This includes subtitles or alternative titles. '
        'Instruction: Look for descriptive phrases that explain the title (e.g., "a story of the sea" or "being a history of...").'
    ))
    place_of_publication: Optional[str] = Field(None, description=(
        ' - read it from the TYPED imprint line (place, year and pages, e.g. "Stockholm 1945. 54 s."), letter by letter, '
        'and return it as typed, even if a handwritten note elsewhere on the card (e.g. the heading) has a similar word. '
        'Only if there is no typed place, use a handwritten one." '
    ))
    place_of_publication_compact_string: Optional[str] = Field(None, description=(
        ' - the same place as place_of_publication, normalized, without square brackets, '
        'printer notes like "(tr.Stockholm)" and trailing dots, e.g. "Stockholm.." -> "Stockholm", '
        '"Umeå (tr.Stockholm)" -> "Umeå". If place_of_publication is null, return null'
    ))
    place_of_publication_normal: Optional[str] = Field(None, description=(
            ' - the same place as place_of_publication_compact_string, but if possible corrected and transformed into the standard Swedish name form, '
            'e.g. "Munich" -> "München", "Köbenhavn" -> "Köpenhamn", "Helsinki" -> "Helsingfors", otherwise return place_of_publication_compact_string. '
            'If place_of_publication is null, return null'
    ))   
    country_of_publication: Optional[str] = Field(None, description=(
        ', if possible try and determine this from place_of_publication, return as a 2-letter ISO 3166-1 alpha-2 country code (e.g., "se" for Sweden, "us" for United States, "de" for Germany, "no" for Norway, "dk" for Denmark). If the country cannot be determined, return null.'
    ))
    language: Optional[str] = Field(None, description=(
        ' - if possible try and determine the language of title and possibly country of publication, return as iso-639-2 code [eg. "eng" for '
        'English, "swe" for Swedish, "ger" for German, "fre" for French, "nor" for Norwegian, "dan" for Danish], otherwise return null'
    ))
    year_of_publication: Optional[str] = Field(None, description=(
        ' - if possible, return as is as a 4-digit year (string). If a date span or multiple years are present (e.g., "1924-1925" or "1850, 1852"), extract ONLY the earliest year as the integer (e.g., 1924). '
    ))   
    year_of_publication_compact_string: Optional[str] = Field(None, description=(
        """A compact string representing the year or years of publication, following a specific grammar. The output MUST strictly adhere to these rules:
            **Single Year:** Use a four-digit format 'YYYY'. Example: '1984'.
            **Multiple Items:** Use a comma ',' without spaces to separate distinct years or ranges. Example: '1984,1992'.
            **Closed Range:** For a continuous range of years, use a hyphen '-' between the start and end year. Example: '1990-1995'.
            **Open Range:** For an ongoing publication, use the start year followed by a hyphen. Example: '2010-'.
            **Combinations:** Combine these rules for complex cases. For a card listing years 1850, 1852, the period from 1901 to 1910, and an ongoing series started in 1925, the correct output is '1850,1852,1901-1910,1925-'."""
    ))
    extent: Optional[str] = Field(None, description=(
        ' - number of pages, (often preceded or followed by "s." or "sidor" or or "s" or "p" or "pp")'
    ))
    edition: Optional[str] = Field(None, description=(
        ' - usually numeric and followed by "uppl." or "uppl" or "upplaga" or "edition" or "ed." or "ed" or "utgåva" or "utg"'
        'Do not confuse with "Ed. by" or "edited " which indicates an Editor and should be returned as Editors, not an edition., '
        ' If edition is not found, return null'
    ))
    supplement: Optional[str] = Field(None, description=(
        ' - usually preceded by "Suppl" or "Suppl." or "Suppl. t" or "Supplement" or "Suppl. till" or "Suppl. to" or "Supplement to" or "Suppl. till" or "Suppl. till" or "Supplement till" or "Suppl. till" or "Supplement till". '
        'Return the whole string as is, excluding the prefix (eg. "Suppl.:" ) and if supplement is not found, return null'
    ))
    classification_code: Optional[str] = Field(None, description=(
            ' (only in the top right corner, never the heading, normally hand written, in the format letters and '
            'numbers, i.e. "+QC 21", almost always preceded by "+" that should not be included in response, '
            'a code in the top right corner without a leading "+" is a shelf and not a classification_code, '
            'UNLESS there is also a handwritten code lower on the card next to the series: then that code is the shelf and the top right code is classification_code, '
            'e.g. "QC 407" (top right) is classification_code when "QC 1" is written next to "=Arkiv för fysik...")'
    ))
    shelf: Optional[str] = Field(None, description=(
        ' (often in the form of 1-2 handwritten letters or a square root symbol followed by digits, e.g. '
        '"√" + "2023" or "Br." + "2023" or "TA 208", sometimes preceded by a handwritten abbreviation, e.g. "Br." or "hylla" or "Fol.") that should be included in response '
        'or a square root symbol that should be replaced with "V" in response. Can also be a handwritten note in the lower right part of the card, consisting of an acronym followed by digits i.e. "TA 123". ' \
        'This can be preceeded or followed by one or more handwritten brackets or square brackets, sometimes on the lines directly above or below, i.e. "(Fol)" or [Stockholm]" or "(Fol.)" or ("Br.") or ("Fol. Br.") or ("Ligg. fol."), that should always be included in response. '
        'Shelf should never start with or be preceeded by "Ex." or "ex." or "Ex" or "Ex." , if it is, it is NOT a shelf but an item note and should not be included in response. Shelf is located elsewhere on the card. '
        'Can also be a similair code in the top right corner that does NOT start with "+", e.g. "VM 745". A top right code starting with "+" is classification_code, not shelf. '
        'A handwritten code written next to or below the series (a line starting with "=") is always the shelf, also when there is a code in the top right corner without "+": '
        'e.g. "QC 1" next to "=Arkiv för fysik.Bd 2:15." is the shelf, and the top right "QC 407" is then classification_code. This is not an ambiguous case. '
        'It does not always have a leading square root symbol or contain digits, i.e. can be "Q". '
        'The whole string should be returned as is, including any abbreviations - like "Br." - and spaces or square brackets. '
        'If shelf is empty or not found, return classification_code as shelf if present, when there is also a format string, eg. "Fol." or "Br" or "Fol. Br." or "Ligg. fol.", return this as well. '
        'If the data is ambiguous (eg. multiple shelf references) and/or it is impossible to determine or if there is a shelf reference AND multiple classification_code (sometimes in brackets) or if parts of the shelf is hard to read, please add "shelf" to uncertain_fields, set needs_review to TRUE, and return null. ' 
        'Please note and be extra careful that handwritten "V" (or square root) can commonly look like "K" and "T" can look like or "I" with an artefact abov and "1" can look like "/"! '
        'A shelf code in the top right corner always starts with letters, never only digits: if you only see digits (e.g. "1225"), the strokes to the left of them are letters, '
        'often a large "TJ" where the bar of the T touches the vertical line of the card and the hook of the J hangs below the horizontal line, e.g. "TJ 1225". '
        'The handwritten preceeding notes are usually one of "√" or "V" or "Br." or (Br.)" or "Fol." or "(Fol)" or "Fol. Br." OR "Ligg. Fol." and should always be included in response, please be extra careful as they can be interpreted as something else! '
        'If shelf or classification_code are not found on the card, return null. '
        'Place names or acronyms in brackets (e.g. "[Stockholm]") should NOT be included in response. '
    ))
    items: List[str] = Field(default_factory=list, description=(
        ' (repeatable, usually located in the bottom left corner or centered, normally notated accession '
        'numbers [short year + number, e.g. "53.123"]), sometimes preceded by an abbreviation, e.g. "Sv.", '
        'that should be included in response, usually typed, remove any trailing dots "." from items in response, '
        'only accession numbers containing digits, never the bottom_note acronym [e.g. "IJ" or "kh"])'
    ))
    source_publication: Optional[str] = Field(None, description=(
        ' (usually preceded by "in:" or "i:" or "ur:", which should not be included in response, '
        'e.g. "Klassiker, Ostwald\'s...Nr.159." for "i:Klassiker, Ostwald\'s...Nr.159."). '
        'Text after "Se:" or "se " (a cross-reference) is NEVER source_publication, it is reference.'
    ))
    series: Optional[str] = Field(None, description=(
            ' - often preceded by "=" or "serie" (should not be included in response), can be enclosed in '
            'slashes ("/") or parentheses, eg. "=Paper. ...." or "serie: Papers - ....", please include the '
            'full string after "=" or "serie" in response (can include multiple "." and also information such as "Bd" or "Bd" or "Vol" or "Vol." followed by numbers, e.g. "Bd 1-2" when adjacent to the series title, even on a new line), '
            'A line starting with "=" is always the series, also when it comes right after a note line such as "Diss. Uppsala.": '
            'e.g. "Arkiv för fysik. Bd 2:15" for "Diss.Uppsala." followed by "=Arkiv för fysik.Bd 2:15." - never put it in notes. '
    ))
    shelf_heading: Optional[str] = Field(None, description=(
            ' - only if shelf is not null. If there is a series, source_publication or supplement with the first word, words or letters underlined in any way '
            '(dotted, dashed, or only some of its letters underlined, e.g. "=B̲ul̲l̲e̲ti̲n" or "=G̲ru̲n̲d̲le̲h̲r̲e̲n̲") (and preceded by "=" or "i:" or "in:" or "ur:" or "Suppl." or "Suppl.t."), the shelf belongs to that publication: '
            'such underlines are often faint, short or broken: look closely under each letter of the first word, and if there are marks under some of its letters, treat it as underlined. '
            'If there are no marks at all under the first word (plain typed text, e.g. "ur:Berichte der Deutschen..." or "=Veröffentlichungen der Bayerischen..."), it is NOT underlined: use the heading rule below. '
            'return the COMPLETE series, source_publication or supplement string as shelf_heading, exactly as in that field (never only its first word, and without the prefix "=", "i:", "in:", "ur:", "Suppl." or "Suppl.t."), '
            'e.g. "Journal of the Australian chemical institute" for "/Suppl.t.J̲o̲u̲r̲n̲a̲l̲ of the Australian chemical institute./", '
            'e.g. "Bulletin of the University. University of London.32" for "=B̲ul̲l̲e̲ti̲n of the University. University of London.32" or "Meddelelser, Bygningsstatiske meddelelser. Bd 12" for "i:Meddelelser, Bygningsstatiske meddelelser. Bd 12", NOT the heading. '
            'Otherwise, if heading does not start with "+", return the first word of the heading, e.g. "Andersson" for "Andersson, Fredrik". '
            'If heading starts with "+" (e.g. "+Ahlberg, Carl-Fredrik") and there is no underlined series, source_publication or supplement, return null, never the name. '
            'Return null if not found or if shelf is null. '
    ))
    reference: Optional[str] = Field(None, description=('usually preceded by (case insensitive) "se:" or "se " or "Se;" or "hänvis" or "ref:" or "I:" or "Suppl." or "Suppl. t" or "Supplement". Author name(s) or subject on top left is usually preceeded by "+") '))
    bottom_note: Optional[str] = Field(None, description=' (bottom center, usually an acronym, e.g. ["vb" or "kh"])')
    notes: Optional[str] = Field(None, description=' Use this for all kinds of notes, handwritten or typed, that are not included in the other fields, e.g. notes about the series, notes about the card itself, etc. ')
    is_dissertation: bool = Field(False, description=(
        ', true or false, return true if the card describes a dissertation, indicatec by "diss." or "Diss" or "Diss" or "Avhandlingar" or "Abhandlungen" in notes or series. This is also always a monograph card, so if this is true, monograph_card should also be true. '
    ))
    multiple_editions: bool = Field(False, description=(
        ', true or false, return true if the card describes multiple editions of a work on the same card, usually subsequent editions on separate rows, '
        'sometimes indicated by a number or letter, e.g. "2." or "Andra utg." or "Ny " or "omarb" or "3rd ed." or "utökad ". Return false if the card describes a single edition or if it is a multipart work card. '
    ))
    systematic_card: bool = Field(False, description=(
        ', true or false, return true if the card only consists of a single call number and description or keywords, and no title or author/editor etc., ' \
        'usually in the top right corner, '
        '(otherwise return false)'
    ))
    reference_card: bool = Field(False, description=(
        ', true or false, return true if the heading is preceded by "+", otherwise return false'
    ))
    offprint_card: bool = Field(False, description=(
            ', true or false, return true if the card describes an offprint. Source should be preceeded by "Ur:" or "ur:" or "Särtryck" '
            'followed by a source_publication), otherwise return false'
    ))
    article_reference_card: bool = Field(False, description=(
        ', true or false, return true if the card is a reference to an article (usually indicated by "i:" or "in:" '
        'followed by a journal name and sometimes a volume/issue/year), otherwise return false'
    ))
    serial_publication_card: bool = Field(False, description=(
        ', true or false, usually indicated by year_of_publication being a range (e.g. "1950-") or multiple '
        'years (e.g. "1990, 1992, 1995"), often has information about volume ("vol." or "Vol." or "Årg." or "Jahrg." or "Jahrgang" or "Årgång" or "År"). '
    ))
    serial_holdings: Optional[str] = Field(None, description=(' - if the card is a serial_publication_card (only), return the holdings information, usually handwritten notes on one or more lines, '
            'preceeded by "Årg." or "Jahrg." or "Jahrgang" or "Årgång" or "År" or "Vol." or "vol" or "Volume" or "Year". '
            'Include the whole string as is, including any punctuation and spaces, but not the prefix. If there are multiple holdings lines, return them all as a single string with line breaks. '
            'If the card is not a serial_publication_card, return null'
    ))
    multipart_work_card: bool = Field(False, description=(
        ', true or false, return true if the card is describing a multipart work, usually identified with "Bd" or '
        'Band" or "bd." or "Bd" or "Vol:" or "vol" or "T." or "Teil" followed by numbers, eg "Bd 1-2" when adjacent to the title or as notes. '
        'Return false if this information is part of the series title only! Then it is likely a monograph_card. '
        'Often the card will have multiple parts listed on separate lines, i.e. "Vol. 1 (1926)", "Vol. 2 (1930)", "Vol. 3 (abcd)" etc. and also multiple items, ' \
        'or short info in titel and the parts listed with full title, eg. "Bd. 1-2" and "Bd. 1: Title of part 1", "Bd. 2: Title of part 2" etc., if so return these titles as parts. '
        'If none of these criteria is met return false'
    ))
    parts: List[str] = Field(default_factory=list, description=(
        ' If this is a multipart work card, try and extract and return the titles och descriptions of the individual parts (repeatable, usually preceded by "del" or "d." or "part" or "pt." or "Vol" or "vol." or "Vol" or "Bd" or "Band" or "bd." or "Bd" followed by numbers, eg "Bd. 1-2"). '
    ))
    monograph_card: bool = Field(False, description=(
        ', true or false, return true if all the previous are false (multipart_work_card excluded, could be true in this case) and the card has a title and author/editor, otherwise return false. Return 0 if the card is a reference card, serial publication card, or multipart work card'
    ))
    uncertain_fields: List[str] = Field(default_factory=list, description=(
        ' (list the names of every field above, exactly as written above, whose value you could not read with '
        'certainty: e.g. smudged, faint, partly hidden, ambiguous handwriting, or a value you had to guess. '
        'Check each field you filled in; an empty list means you are certain of every value, '
        'e.g. ["shelf", "items"])'
    ))
    handwritten_fields: List[str] = Field(default_factory=list, description=(
        ' (list the names of every field above, exactly as written above, whose value is handwritten on the card '
        'rather than typed, e.g. ["shelf", "classification_code"])'
    ))

QUALITY_FIELDS = ("uncertain_fields", "handwritten_fields")

def add_review_flag(card):
    # needs_review is set in code rather than asked for: the models said "high confidence" and "no review" on every card
    card["needs_review"] = bool(card.get("uncertain_fields"))
    # a heading starting with "+" always means a reference card, also if the model forgot the flag
    if (card.get("heading") or "").lstrip().startswith("+"):
        card["reference_card"] = True
    return card

def field_instructions(fields):
    lines = []
    for name in fields:
        description = IpacCatalogCard.model_fields[name].description or ""
        lines.append(f"- {name}{description}")
    return "\n".join(lines)
