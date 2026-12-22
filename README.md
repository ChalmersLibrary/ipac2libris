# ipac2libris   

App for extracting structured quality data from previously scanned library cards in [Chalmers IPAC](https://ipac.lib.chalmers.se/chalmers-kat65/index.jsf) for matching with existing records in the Swedish national library catalog [Libris](https://libris.kb.se/en). The actual matching against Libris will be done in a secondary step, using [matching-tool-rs](https://github.com/ub-digit/matching-tool-rs).       

## Requirements      

* Python (>3.9) with required packages (see below)      
* [Ollama LLM](https://ollama.com/) (latest version, installed and running locally or boxed). Mainly for running this app on a local PC.     
*or*  
* Access to a **vLLM** or a similair API service, such as [LiteLLM API Chatbot](https://docs.litellm.ai/docs/).            
* VLM models, tested with [qwen2.5vl:7b](https://ollama.com/library/qwen2.5vl:7b) (locally, using Ollama) and [gemma-4-31B-it-NVFP4](https://huggingface.co/RedHatAI/gemma-4-31B-it-NVFP4) (HPC, LiteLLM) and [olmocr2:7b-q8](https://ollama.com/richardyoung/olmocr2:7b-q8) (for enhanced OCR)    
* [Tesseract OCR Engine](https://github.com/tesseract-ocr/tesseract) (optional, see more below)    
* A decent PC (preferrably Mac or Linux) with at least 8 GB RAM and quadcore CPU *or* access to an API Chatbot (see below)    
* [Apptainer](https://apptainer.org/) portable container (if running in an HPC cluster, see below)    

## Installation

Install Ollama (if needed, latest version for your o/s)   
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
pip install ollama dotenv lancedb pyarrow rapidfuzz typing pydantic duckdb openpyxl    
```   
Install Tesseract OCR Engine       
[download and installation instructions](https://tesseract-ocr.github.io/tessdoc/Installation.html)    

The Swedish language data (`swe`) is required; check with `tesseract --list-langs`. On Windows, use the [UB Mannheim installer](https://github.com/UB-Mannheim/tesseract/wiki) and tick Swedish under additional language data. The installer doesn't add Tesseract to PATH: the default install folders (`C:\Program Files\Tesseract-OCR` and, for a per-user install, `%LOCALAPPDATA%\Tesseract-OCR` or `%LOCALAPPDATA%\Programs\Tesseract-OCR`) are found automatically, otherwise set `TESSERACT_CMD` in *.env* to the full path of `tesseract.exe`.    

Test Ollama
``` 
ollama run qwen2.5vl:7b "Please print Hello world! to the screen"
```  

## Configuration   

Copy *env_examples* to *.env* if you want to configure some of the runtime variables (or use the default values in the scripts).   

| Variable | Description | Default |
|---|---|---|
| `VLM_MODEL` | VLM used with the Ollama backend | `qwen2.5vl:7b` |
| `VLM_TEMPERATURE` | Ollama temperature; `0` is recommended, to avoid guessing and make runs repeatable | `0` |
| `USE_TESSERACT` | `true` to run Tesseract OCR before the VLM step. Can help smaller models (e.g. *qwen2.5vl:7b*), but larger models (e.g. *gemma-4-31B*) could perform better without it, as the OCR text can mix up the card layout | `false` |
| `TESSERACT_CMD` | Full path to the Tesseract executable, if it is not found automatically. Without quotes, e.g. `C:\Program Files\Tesseract-OCR\tesseract.exe` | *(found automatically)* |
| `TESSERACT_CACHE_DB` | Tesseract OCR cache database (incl. path). Empty disables the cache | `ocr_only.db` |
| `USE_VLMOCR` | `true` to add an alternative/extra VLM OCR step. Please note that larger LLM:s might work better with this set to *false*! | `false` |
| `VLMOCR_MODEL` | VLM OCR model for the Ollama backend | `richardyoung/olmocr2:7b-q8` |
| `IMG_DIR` | Directory with the card images (overridden by `--img_dir` / `--img_zip`) | `img` |
| `VLLM_BASE_URL` | vLLM API endpoint URL | `http://localhost:4000` |
| `VLLM_API_KEY` | vLLM API key | *(empty)* |
| `VLLM_VLM_MODEL` | VLM used with the vLLM backend | `gpt-4o` |
| `VLLM_VLMOCR_MODEL` | VLM OCR model for the vLLM backend | same as `VLLM_VLM_MODEL` |
| `VLLM_RESPONSE_FORMAT` | `json_schema`, `json_object` or `none`; normally `json_schema` | `json_schema` |
| `VLLM_TIMEOUT` | Seconds to wait for an API response before skipping the card | `60` |
| `VLLM_TEMPERATURE` | vLLM temperature; `0` is recommended, to avoid guessing and make runs repeatable | `0` |
| `VLLM_MAX_TOKENS` | Cap on the answer length; a cut-off answer is retried once. `0` = no cap | `2000` |
| `VLLM_ENABLE_THINKING` | `true` to let thinking models (e.g. Qwen3.x) think first; much slower | `false` |
| `BATCH_PAUSE_EVERY` | Pause the batch after every *n* cards. `0` disables the pause | `100` |
| `BATCH_PAUSE_SECONDS` | Length of the pause in seconds | `30` |
| `LIBRIS_ENH_HOLDING_LOOKUP` | `true` to look up possible existing Z* holdings of matched records (`match_stat` *Single*/*Multiple*) in Libris (`_findhold`) and add it to the output from *utils/enhance_outfile.py*. NOTE: the actual holding library sigel(s) must be configured in the script. | `false` |    
| `LIBRIS_EP` | Libris API endpoint | `https://libris-stg.kb.se` |    
| `LIBRIS_TOKEN_URL` | Libris API authorization URL | `https://login-stg.libris.kb.se/oauth/token` |    
| `LIBRIS_USER_AGENT` | Default user agent to use in header when calling Libris API. | `ipac-test/1.0` |    
| `LIBRIS_SIGEL` | Default Libris sigel for newly created holdings. | `Zipa` |    
| `LIBRIS_UID` | Libris user ID |  |    
| `LIBRIS_PW` | Libris user password |  |    
   
## Overview   

The app will look for scanned IPAC cards (images) in */img* and batch process them in two steps, using:   

### catalog_card.py   

Contain the pre-defined static `IpacCatalogCard` model, also including the *prompt* variables for each extracted field.    

### ipac_hybrid.py   

Reads a scanned IPAC library card (jpeg) and transforms the extracted content into the JSON model. To achieve the best results, this is done in two steps:    

1. OCR anchor pass(es) - a dedicated OCR transcription is produced ahead of the main VLM call and included in its prompt as an authoritative reference. Two independent, optional sources can be used, controlled via `.env`:
   - **`tesseract_ocr(image_path)`** - the TYPED text on the card, extracted by [Tesseract](https://github.com/tesseract-ocr/tesseract). Disabled by default; enable with `USE_TESSERACT=true` (mainly useful for smaller models). See *ocr_tesseract.py* below.
   - **`vlm_ocr(image_data)`** - a vision-based OCR model (default [olmocr2:7b](https://ollama.com/richardyoung/olmocr2)) that transcribes both typed and handwritten text. Disabled by default (`USE_VLMOCR=false`); enable with `USE_VLMOCR=true` and optionally override the model with `VLMOCR_MODEL`. Could provide better results, but also makes the processing significantly slower.    

   Both can be enabled together, either alone, or neither (falling back to the image alone).

2. **`ollama_ocr(image_path)`** - the card is then analysed, using Ollama with a selected VLM model (currently *qwen2.5vl:7b*), using both the image and the previously extracted content together with a customized *prompt* (included in the JSON model).   
It will attempt to extract the following fields and create a JSON record, used for matching in the next step (see *catalog_card.py* for exact fields, definitions and prompts). Fields in **bold** are used for the Libris matching.     

- **title**   
- remainder_of_title   
- **author(s)**   
- editor(s)   
- place_of_publication    
- **place_of_publication_compact_string**     
- country_of_publication (iso)
- year   
- **year_of_publication_compact_string**   
- language (iso 632-2 code)   
- format   
- edition   
- extent   
- series   
- source (publication)   
- classification code   
- shelf   
- shelf_heading   
- shelf_label  
- serial_holdings   
- series_notes  
- reference  
- items  
- is_dissertation   
- notes     
- type of card [monograph, serial, systematic, reference, offprint, article, multipart]   

It will also list the fields it could not read with certainty (`uncertain_fields`) and the fields that are handwritten on the card (`handwritten_fields`); `needs_review` is set when `uncertain_fields` is not empty. `tokens_sent` and `tokens_received` is reported for vLLM stats.    

### ipac_vllm.py   

Alternative (recommended) route to Ollama, using *vLLM* or an external LiteLLM or other API service for OCR and data extraction. Same in- and output as above, only different method.    
Add config parameters to *.env* and run as `python ipac_vllm.py <image path>`   

Please note that each card require two API calls (VLMOCR plus extraction). If you'd rather have one call per card, set USE_VLMOCR=false; you might also switch Tesseract back on (USE_TESSERACT=true) in that case. That's worth comparing, since a large hosted model may not need the separate VLMOCR pass (it might actually render more errors due to OCR vs LLM confusion).    

### utils/ocr_tesseract.py   

Tesseract OCR shared by both backends. Finds the `tesseract` program (PATH, `TESSERACT_CMD`) and caches its output in a local DuckDB, `ocr_only.db` (`TESSERACT_CACHE_DB`, empty = no cache), keyed by the image file's sha256. Each image only goes through Tesseract once, also across runs. Delete and rebuild `ocr_only.db` if changing Tesseract options.   

### utils/ocr_only.py   

Runs only the Tesseract step for all images in a zip file, in parallel, and stores the text in the same DuckDB cache that *main.py* reads (same Tesseract settings, same table). Meant for HPC: the images are read from the zip into memory and passed to Tesseract on stdin, so no image files are written. Images already in the cache are skipped, and results are stored as they finish, so an interrupted job keeps its progress.   

`python ocr_only.py -z images.zip -d ocr_only.db [-n 16]`   

To use the result, point `TESSERACT_CACHE_DB` at the database file when running *main.py*.   

### card_db.py   

With `--json_db=FILE`, *main.py* stores the card records in a DuckDB table `cards` (in addition to the JSON files if `--json_output` is also given): one row per processed card, with `image_id`, `image_hash` (sha256), `vlm`, `created_at`, `error` (if the model's answer could not be parsed), one column per card field (from *catalog_card.py*; new fields get a column automatically) and the complete record in `card_json`. Re-running a card adds a new row, so earlier results are kept. The newest row per card:   

```sql
SELECT * FROM cards QUALIFY row_number() OVER (PARTITION BY image_id ORDER BY created_at DESC) = 1;
```   
    
### utils/throughput_test.py   

Measures how the vLLM server's throughput scales with the number of parallel requests, using the normal `vllm_ocr()` and the settings in *.env*, without writing any pipeline output. Use this to help choosing  `--workers`. See script for doc and options.       
      
 `python throughput_test.py [--img_dir img_tmp] [--cards 24] [--concurrency 1,2,4,8]`.     
    
### utils/enhance_outfile.py   

Adds additional card data (inclusing Shelf and card types) from a *main.py* CSV (`--csv`) to a Libris match file, generated by [matching-tool-rs](https://github.com/ub-digit/matching-tool-rs) and writes the result as a new CSV and/or Excel file.   
Also performs a lookup of existing Libris holdings, using Libris API service. This is enabled by `LIBRIS_ENH_HOLDING_LOOKUP=true` in *.env*.    
Rows are matched on the xlsx `card` (id) column and the CSV `id`. The xlsx `id` column (the Libris link) is renamed `libris_id`. Requires `openpyxl`.   
A `safe_match` is added: 1 for a *Single* match, or the *Multiple* match with the highest `similarity` for the card, if that `similarity` is at least 0.6 (`zscore` is not currently used here). See script for more doc and options.   
A `shelf_label` is added after `shelf_heading`: the shelf arrangement used in the library, built from `shelf` (or `classification` if the card has no shelf) and `shelf_heading` by the local shelving rules (see `shelf_label()`).   

`python utils/enhance_outfile.py --xlsx-input ./libris_outfiles/outputfile_test.xlsx --csv_data ./output/1-100_xxx.csv --output-csv ./output/1-100_enhanced.csv --output-xlsx ./output/1-100_enhanced.xlsx`   

### utils/safe_matches.py    

Will try and compile the reasonably safe Libris matches from the *_enhanced.csv files (written by enhance_outfile.py) into an Excel file: a Summary sheet and one sheet per tier, with all original columns plus check_score, check_notes and reason, including a separate sheet of records selected for suggested updates in Libris. Also produces a much more readable output for the manual review.     

`python utils/safe_matches.py matched_data/10619180 --output-xlsx safe_matches_10619180_261105.xlsx`   

### utils/libris_update.py   

Helper utility for batch creating (new) local holdings records in Libris, using pre-prepared data from and in the same format as the output files (xxxxx_enhanced.csv). Writes output to the specified *log* and *error* log files. Configured in *.env*. Format of holding JSON-LD in *libris/libris-holding-example.json*.         

`python utils/libris_update.py --csv libris_data/holdings-test.csv --outdir libris_data --output-log libris_data/holdings-test-log.csv --error-log libris_data/holdings-test-errors.csv --dry-run`   

### utils/download_images.py   

Helper utility for batch downloading IPAC images (jpeg) to local storage, using a given range of id:s. See the actual script for more documentation and available parameters.   

### utils/manual_check_matches.py    

Tool to manually (and visually) compare and verify OCR:ed card data with suggested matchings in Libris. Require *tkinter* and local access to the card JPEGs and output files. See code for other requirements and documentation.      

## CLI usage (batch)  

`python main.py [--img_dir=DIR | --img_zip=FILE] [--json_output=DIR|FILE.zip] [--json_db=FILE] [--csv=FILE] [--workers=N] [--backend=ollama|vllm]`   

* `--img_dir` — directory with the input card images (`*.jpeg`) (default: `IMG_DIR` from *.env*, else `img`)
* `--img_zip` — read the card images (`*.jpeg`, also in subfolders) from this zip file instead of `--img_dir`, e.g. `--img_zip=img/1_100.zip`. Each image is extracted on its own to a temp folder (`TMPDIR`) and deleted after use, so only one extra file exists at a time   
* `--json_output` — directory for the per-card JSON files, or a zip file (path ending in `.zip`, e.g. `./outfiles/1-100.zip`) that each card's JSON file is added to as it finishes. An existin g zip is added to, not overwritten, and the cards already in it are skipped, so an interrupted batch is resumed by rerunning the same command. The zip stays readable even if the run is killed. Cards whose OCR output couldn't be parsed are not added to the zip, so they are retried on a rerun. Can be combined with `--json_db` (default: `./output`, or none if `--json_db` is given)
* `--json_db` — write the complete card records to this DuckDB file (see *card_db.py* above); without `--json_output`, no JSON files are written
* `--csv` — also write selected card fields (id, authors, editors, title, place_of_publication, year, edition, source, series, shelf, the card type flags as 0/1, needs_review, uncertain_fields, handwritten_fields, and last tokens_sent and tokens_received: the prompt and completion tokens of all LLM requests for the card) to this CSV file (default: no CSV)
* `--workers` — number of cards sent to the OCR/VLM backend in parallel (default: `1`). Only the API calls run in parallel; results are written by one thread. (use *throughput_test.py* to determine this)   
* `--backend` — OCR/VLM backend, `ollama` (*ipac_hybrid.py*) or `vllm` (*ipac_vllm.py*) (default: `ollama`)  
* `--error_log`- path and name of error log file   

Example: `python main.py --img_zip=img_tmp/1-100.zip --workers 4 --json_db=cards.db --csv=./output.csv --json_output ./outfiles/test.zip --backend=vllm --error_log error.log`   

Single cards (images) can also be OCR'd and analyzed with JSON output written to screen. Good for VLM and prompt testing:       

`python ipac_hybrid.py <image_path>`  
*or*   
`python ipac_vllm.py <image_path>`  


## Apptainer (HPC)   

This app can be run in a portable [Apptainer](https://apptainer.org/) container (highly recommended if using an HPC environment). The container can be configured and built by using the *ocr_container.def* definition file, like:    
`apptainer build i2l_container.sif i2l_container.def`   
and executed as:     
`apptainer exec i2l.sif python main.py --img_zip=img/img_test.zip --backend=vllm --json_db=cards.db --csv=test.csv`
