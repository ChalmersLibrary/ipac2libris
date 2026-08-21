import json
import sys
import urllib.parse
import urllib.request
import os
import re
import lancedb
import ollama
import pyarrow as pa
from rapidfuzz import fuzz

_ALLOWED_RE = re.compile(r"[^\w ,.]")  # keep alphanumeric, space, comma, dot

embed_model = os.environ.get("EMBED_MODEL", "bge-m3")
embed_dim = int(os.environ.get("EMBED_DIM", 1024))
db_path = "./libris_db"
table_name = "libris_candidates"

xsearch_url = "http://libris.kb.se/xsearch"

high_confidence_score = int(os.environ.get("LIBRIS_MATH_HIGH_CONFIDENCE_SCORE", 80))
medium_confidence_score = int(os.environ.get("LIBRIS_MATH_MEDIUM_CONFIDENCE_SCORE", 40))

def embed_text(text):
    response = ollama.embed(model=embed_model, input=text)
    return response.embeddings[0]

def fetch_libris_candidates(title, year=None, n=10):
    query = title or ""
    if year:
        query = f"{query} {year}"
    query = _ALLOWED_RE.sub("", query).strip()

    params = {"query": query, "format": "json", "n": n}
    print(f"Fetching candidates from Libris with query: {query}")
    url = xsearch_url + "?" + urllib.parse.urlencode(params)

    with urllib.request.urlopen(url, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    return data.get("xsearch", {}).get("list", [])

def _get_table(db):
    schema = pa.schema([
        pa.field("identifier", pa.string()),
        pa.field("title", pa.string()),
        pa.field("creator", pa.string()),
        pa.field("isbn", pa.string()),
        pa.field("publisher", pa.string()),
        pa.field("date", pa.string()),
        pa.field("vector", pa.list_(pa.float32(), embed_dim)),
    ])
    try:
        return db.open_table(table_name)
    except (FileNotFoundError, ValueError):
        return db.create_table(table_name, schema=schema)

def _as_text(value):
    """Xsearch fields are sometimes a string, sometimes a list (multiple authors/dates/publishers)."""
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(str(v) for v in value if v)
    return str(value)
def _candidate_text(candidate):
    return " ".join(
        _as_text(candidate.get(field))
        for field in ("title", "creator", "date")
        if _as_text(candidate.get(field))
    )

def ensure_cached(table, candidates):
    existing_ids = set()
    if table.count_rows() > 0:
        existing_ids = set(table.to_pandas()["identifier"].tolist())

    new_rows = []
    for c in candidates:
        identifier = _as_text(c.get("identifier"))
        if not identifier or identifier in existing_ids:
            continue

        new_rows.append({
            "identifier": identifier,
            "title": _as_text(c.get("title")),
            "creator": _as_text(c.get("creator")),
            "isbn": _as_text(c.get("isbn")),
            "publisher": _as_text(c.get("publisher")),
            "date": _as_text(c.get("date")),
            "vector": embed_text(_candidate_text(c)),
        })
        existing_ids.add(identifier)

    if new_rows:
        table.add(new_rows)

def _surname(name):
    if not name:
        return ""
    return name.split(",")[0].strip().lower()

def _rerank(query_title, query_author, query_year, query_isbn, rows):
    scored = []
    for row in rows:
        if query_isbn and row["isbn"] and query_isbn == row["isbn"]:
            scored.append({**row, "score": 100, "reason": "isbn_exact_match"})
            continue

        title_score = fuzz.token_sort_ratio(query_title or "", row["title"] or "")

        author_score = 0
        if query_author and row["creator"]:
            if _surname(query_author) and _surname(query_author) in row["creator"].lower():
                author_score = 100
            else:
                author_score = fuzz.token_sort_ratio(query_author, row["creator"])

        year_score = 0
        if query_year and row["date"]:
            row_year = "".join(ch for ch in row["date"] if ch.isdigit())[:4]
            if row_year == str(query_year):
                year_score = 100
            elif row_year and abs(int(row_year) - int(query_year)) <= 1:
                year_score = 60

        composite = 0.6 * title_score + 0.20 * author_score + 0.20 * year_score
        scored.append({**row, "score": round(composite, 1), "reason": "weighted_match"})

    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored


def match_card(card, top_k=10):
    title = card.get("title") or card.get("main_heading") or ""
    authors = card.get("authors") or card.get("editors") or []
    if isinstance(authors, list):
        author = authors[0] if authors else None
    else:
        author = authors
    year = card.get("year_of_publication")
    if isinstance(year, str):
        year = "".join(ch for ch in year if ch.isdigit())[:4] or None
    isbn = card.get("isbn")
    if isinstance(isbn, list):
        isbn = isbn[0] if isbn else None

    if not title:
        return {"match": None, "confidence": "no_match", "reason": "no_title_extracted"}

    candidates = fetch_libris_candidates(title, year,  n=top_k)

    db = lancedb.connect(db_path)
    table = _get_table(db)
    ensure_cached(table, candidates)

    query_text = _candidate_text({"title": title, "date": year})
    query_vector = embed_text(query_text)

    identifiers = [c.get("identifier") for c in candidates if c.get("identifier")]
    if not identifiers:
        return {"match": None, "confidence": "no_match", "reason": "no_candidates_found", "alternatives": []}

    id_list = ", ".join(f"'{i}'" for i in identifiers)
    rows = (
        table.search(query_vector)
        .where(f"identifier IN ({id_list})")
        .limit(top_k)
        .to_list()
    )

    ranked = _rerank(title, author, year, isbn, rows)

    if not ranked:
        return {"match": None, "confidence": "no_match", "reason": "no_candidates_found", "alternatives": []}

    best = ranked[0]
    if best["score"] >= high_confidence_score:
        confidence = "matched"
    elif best["score"] >= medium_confidence_score:
        confidence = "possible"
    else:
        confidence = "no_match"

    return {
        "match": best if confidence != "no_match" else None,
        "confidence": confidence,
        "score": best["score"],
        "closest_candidate": best,
        "alternatives": ranked[1:5],
    }

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 libris_match.py <card_json_path>")
        sys.exit(1)

    with open(sys.argv[1], "r", encoding="utf-8") as f:
        card_data = json.load(f)

    result = match_card(card_data)
    print(json.dumps(result, indent=2, ensure_ascii=False))
