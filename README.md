# ipac2libris   

Proof of concept all-in-one app for extracting structured quality data from previously scanned library cards in [Chalmers IPAC](https://ipac.lib.chalmers.se/chalmers-kat65/index.jsf) and matching them with existing records in the national library catalog [Libris](https://libris.kb.se/en). Mainly for local testing and prompt evaluation etc. (see *Known limitations* below), but should be possible to upscale.    

## Requirements    

* Python (>3.10) with required packages (see below)      
* [Ollama LLM](https://ollama.com/) (latest version, installed and running locally or boxed)   
* VLM models, tested with [qwen2.5vl:7b](https://ollama.com/library/qwen2.5vl:7b) and [bge-m3](https://huggingface.co/BAAI/bge-m3) (for vectorisation)      
* [Tesseract OCR Engine](https://github.com/tesseract-ocr/tesseract)    
* A decent PC (preferrably Mac or Linux) with at least 8 GB RAM and quadcore CPU   
* Access to a [LiteLLM API](https://docs.litellm.ai/docs/) (alternative to Ollama, see below) 

## Installation

Install Ollama (latest version for your o/s)   
 [download and installation instructions](https://ollama.com/download)  

Start Ollama    
```
ollama serve 
```   
Download the models to be used (selected, see below)   
```
ollama pull qwen2.5vl:7b  
ollama pull richardyoung/olmocr2:7b-q8        
ollama pull bge-m3      
```    
Install required python packages    
```
pip install ollama dotenv lancedb pyarrow rapidfuzz typing pydantic duckdb    
```   
Install Tesseract OCR Engine       
[download and installation instructions](https://tesseract-ocr.github.io/tessdoc/Installation.html)    

The Swedish language data (`swe`) is required; check with `tesseract --list-langs`. On Windows, use the [UB Mannheim installer](https://github.com/UB-Mannheim/tesseract/wiki) and tick Swedish under additional language data. The installer doesn't add Tesseract to PATH: the default install folders (`C:\Program Files\Tesseract-OCR` and, for a per-user install, `%LOCALAPPDATA%\Tesseract-OCR` or `%LOCALAPPDATA%\Programs\Tesseract-OCR`) are found automatically, otherwise set `TESSERACT_CMD` in *.env* to the full path of `tesseract.exe`.    

Test
``` 
ollama run qwen2.5vl:7b "Please print Hello world! to the screen"
```  

## Configuration   

Copy *env_examples* to *.env* if you want to configure some of the runtime variables (or use the default values in the scripts).    

## Overview   

The app will look for scanned IPAC cards (images) in */img* and batch process them in two steps, using:   

### catalog_card.py   

Contain the pre-defined static `IpacCatalogCard` model, also including the *prompt* variables for each extracted field.    

### ipac_hybrid.py   

Reads a scanned IPAC library card (jpeg) and transforms the extracted content into the JSON model. To achieve the best results, this is done in two steps:    

1. OCR anchor pass(es) - a dedicated OCR transcription is produced ahead of the main VLM call and included in its prompt as an authoritative reference. Two independent, optional sources can be used, controlled via `.env`:
   - **`tesseract_ocr(image_path)`** - the TYPED text on the card, extracted by [Tesseract](https://github.com/tesseract-ocr/tesseract). Enabled by default (`USE_TESSERACT=true`). See *ocr_tesseract.py* below.
   - **`vlm_ocr(image_data)`** - a vision-based OCR model (default [olmocr2:7b](https://ollama.com/richardyoung/olmocr2)) that transcribes both typed and handwritten text. Disabled by default (`USE_VLMOCR=false`); enable with `USE_VLMOCR=true` and optionally override the model with `VLMOCR_MODEL`. Could provide better results, but also makes the processing significantly slower.    

   Both can be enabled together, either alone, or neither (falling back to the image alone).

2. **`ollama_ocr(image_path)`** - the card is then analysed, using Ollama with a selected VLM model (currently *qwen2.5vl:7b*), using both the image and the previously extracted content together with a customized *prompt* (included in the JSON model).   
It will attempt to extract the following fields and create a JSON record, used for matching in the next step:   
- title   
- author(s)   
- editor(s)   
- location (place of publication)   
- year (of publication)   
- language (iso 632-2 code)   
- format   
- edition   
- extent   
- series   
- source (publication)   
- classification code   
- local shelf   
- item(s) information  
- notes     
- type of card [monograph, serial, systematic, reference]   

It will also try and provide information on confidence and possible reasons for manual review.  

### ocr_tesseract.py   

Tesseract OCR shared by both backends. Finds the `tesseract` program (PATH, `TESSERACT_CMD`) and caches its output in a local DuckDB, `ocr_only.db` (`TESSERACT_CACHE_DB`, empty = no cache), keyed by the image file's sha256. Each image only goes through Tesseract once, also across runs. Delete and rebuild `ocr_only.db` if changing Tesseract options.   

### ocr_only.py   

Runs only the Tesseract step for all images in a zip file, in parallel, and stores the text in the same DuckDB cache that *main.py* reads (same Tesseract settings, same table). Meant for HPC: the images are read from the zip into memory and passed to Tesseract on stdin, so no image files are written. Images already in the cache are skipped, and results are stored as they finish, so an interrupted job keeps its progress.   

`python ocr_only.py -z images.zip -d ocr_only.db [-n 16]`   

To use the result, point `TESSERACT_CACHE_DB` at the database file when running *main.py*.   

### card_db.py   

With `--json_db=FILE`, *main.py* stores the card records in a DuckDB table `cards` instead of JSON files: one row per processed card, with `image_id`, `image_hash` (sha256), `vlm`, `created_at`, `error` (if the model's answer could not be parsed), one column per card field (from *catalog_card.py*; new fields get a column automatically) and the complete record in `card_json`. Re-running a card adds a new row, so earlier results are kept. The newest row per card:   

```sql
SELECT * FROM cards QUALIFY row_number() OVER (PARTITION BY image_id ORDER BY created_at DESC) = 1;
```   

### ipac_litellm.py   

Alternative route to Ollama, using an external LiteLLM API service for OCS and data extraction. No Libris matching, only JSON output.    
Add config parameters to *.env* and run as `python ipac_litellm.py <image path>`   

Please note that each card will cost two API calls (VLMOCR plus extraction). If you'd rather have one call per card, set USE_VLMOCR=false; you might also switch Tesseract back on (USE_TESSERACT=true) in that case. That's worth comparing, since a large hosted model may not need the separate VLMOCR pass.    

### libris_match.py

Matches a single extracted record (the JSON produced by `ipac_hybrid.py`) against the Libris union catalog, to check if there is an existing, corresponding bibliographic record by:

1. **`fetch_libris_candidates(title, year, n=10)`** — queries the Libris [Xsearch API](http://libris.kb.se/xsearch) live with the card's title + year (only for now, due to Xsearch limitations, see below) and gets back up to `n` candidate records (title, creator, ISBN, publisher, date, identifier).

2. **`embed_text(text)`** — turns a `"{title} {date}"` string into a 1024-dim vector using the multilingual `bge-m3` embedding model, run locally via Ollama.

3. **`ensure_cached(table, candidates)`** — embeds every *new* candidate and stores it in a local **LanceDB** table (`./libris_db/libris_candidates`), keyed by Libris identifier. Candidates already in the table (from a previous run) are skipped, so repeated matching doesn't re-fetch or re-embed the same records.   

4. **`match_card(card)`** — the main entry point. For one card record:
   - builds a query from the card's `title`/`year_of_publication`,
   - fetches + caches Libris candidates for it,
   - embeds the query and runs a vector similarity search restricted to *this card's* candidates,
   - **reranks** the vector-search results with deterministic scoring, since exact bibliographic details matter more than semantic similarity:
     - weighted blend: **60% title** fuzzy match + **25% author** (surname match or fuzzy) + **15% year** (exact or ±1),
   - classifies the best-scoring candidate as:
     - **`matched`** — score ≥ `HIGH_CONFIDENCE_SCORE` (80)
     - **`possible`** — score ≥ `MEDIUM_CONFIDENCE_SCORE` (50)
     - **`no_match`** — below that (the best candidate is still returned as `closest_candidate`, so callers can show "closest thing found, but below threshold" instead of nothing)

   Returns `{match, confidence, score, closest_candidate, alternatives}`.   

   **Note:** the Libris Xsearch is not really suitable for this task (see *Known limitations* below) and should be replaced.      
   
### download_images.py   

Helper utility for batch downloading IPAC images (jpeg) to local storage, using a given range of id:s. See the actual script for more documentation and available parameters.  

## Known limitations

* Match quality depends entirely on how clean the card's extracted data are. A short/partial title or an author field still containing OCR noise (e.g. a stray classification-code prefix) will genuinely lower the score even when the record is correct — see `main.py`'s "closest candidate, below confidence threshold" cases for examples.   

* Libris Xsearch is not really built for broad, fuzzy searching - or performance - and should be replaced by a local vectorized copy of the whole Libris db (JSON-LD) when running this full scale. OCR and Libris matching should possible be run as two separate steps.      

* The current default VLM *qwen2.5vl:7b* is a lightweight model for executing this app and testing the workflow with decent performance on a local PC. When running this full scale, recommended VLM models would probably be *qwen3-vl:30b*, *qwen3.6-35B* (more demanding) or *qwen3-vl:235b-a22b* (142 GB, best, but also require very large multi-GPU headroom).       

## CLI usage (batch)  

`python main.py [--libris_match=0|1] [--img_dir=DIR | --img_zip=FILE] [--json_output=DIR | --json_db=FILE] [--csv=FILE] [--backend=ollama|litellm]`   

* `--libris_match` — `1` matches each card against Libris, `0` runs OCR only (default: `0`)
* `--img_dir` — directory with the input card images (`*.jpeg`) (default: `IMG_DIR` from *.env*, else `img`)
* `--img_zip` — read the card images (`*.jpeg`, also in subfolders) from this zip file instead of `--img_dir`, e.g. `--img_zip=img/1_100.zip`. Each image is extracted on its own to a temp folder (`TMPDIR`) and deleted after use, so only one extra file exists at a time   
* `--json_output` — directory for the per-card JSON files (default: `./output`)
* `--json_db` — write the card records to this DuckDB file instead of one JSON file per card in `--json_output` (see *card_db.py* above)
* `--csv` — also write selected card fields (id, authors, editors, title, place_of_publication, year, edition, source, series, shelf, the card type flags as 0/1, confidence, review_reasons) to this CSV file (default: no CSV)
* `--backend` — OCR/VLM backend, `ollama` (*ipac_hybrid.py*) or `litellm` (*ipac_litellm.py*) (default: `ollama`)

Example: `python main.py --libris_match=0 --img_zip=img_tmp/1-100.zip --json_db=cards.db --csv=./output.csv --backend=litellm`   

Single cards (images) can also be OCR'd and analyzed with JSON output written to screen (no Libris matching). Good for VLM and prompt testing:       

`python ipac_hybrid.py <image_path>`  
*or*   
`python ipac_litellm.py <image_path>` 
    
## Output (file)    

`libris_results.tsv`      

The TSV (and the optional `--csv` file) is created at the start of the run and gets a row as soon as each card is processed, so it can be followed during a batch and an interrupted run keeps the rows done so far. The JSON records are stored in */output* (or the `--json_output` directory) and the Libris records are stored in a LanceDB in */libris_db*.
