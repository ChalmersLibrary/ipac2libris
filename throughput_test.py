"""Measures how the LiteLLM server's throughput scales with the number of parallel requests.

Sends the same cards at each concurrency level (default 1, 2, 4, 8 requests at a time) through the normal
litellm_ocr() with the settings in .env, and reports cards per minute, time per card and errors per level.
Nothing is written to the output files or databases of the pipeline.

    python throughput_test.py [--img_dir img_tmp] [--cards 24] [--concurrency 1,2,4,8]

If the server is shared, load from other users can skew a level; run it twice if a result looks odd.
"""

import argparse
import glob
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import ipac_litellm
from ocr_tesseract import tesseract_ocr


def run_card(image_path):
    t = time.time()
    try:
        # no redirect_stdout here: it swaps sys.stdout for the whole process, so threads would restore each
        # other's buffers and the table would end up printed into one of them
        result = ipac_litellm.litellm_ocr(image_path)
        error = result.get("error")
    except Exception as e:
        error = type(e).__name__
    return time.time() - t, error


def main():
    parser = argparse.ArgumentParser(description="Measure LiteLLM throughput at different numbers of parallel requests.")
    parser.add_argument("--img_dir", default="img_tmp", help="Directory with card images (*.jpeg) (default: img_tmp)")
    parser.add_argument("--cards", type=int, default=24, help="Cards per concurrency level (default: 24)")
    parser.add_argument("--concurrency", default="1,2,4,8", help="Comma-separated concurrency levels (default: 1,2,4,8)")
    args = parser.parse_args()

    image_paths = sorted(glob.glob(os.path.join(args.img_dir, "*.jpeg")))[:args.cards]
    levels = [int(c) for c in args.concurrency.split(",")]
    print(f"Model: {ipac_litellm.vlm_model} | VLMOCR: {ipac_litellm.use_vlmocr} | Tesseract: {ipac_litellm.use_tesseract} "
          f"| {len(image_paths)} cards per level")

    if ipac_litellm.use_tesseract:
        # Tesseract once per card up front, in this thread: keeps its CPU time out of the measurement, and the
        # cache's DuckDB connection mustn't be used from several threads
        print("Running Tesseract on the cards first...")
        texts = {path: tesseract_ocr(path) for path in image_paths}
        ipac_litellm.cached_tesseract_ocr = texts.__getitem__

    print("Warm-up call...")
    run_card(image_paths[0])

    print(f"\n{'parallel':>8} {'cards/min':>9} {'speedup':>7} {'s/card median':>13} {'s/card max':>10} {'errors':>6}")
    baseline = None
    for level in levels:
        t = time.time()
        with ThreadPoolExecutor(max_workers=level) as pool:
            results = list(pool.map(run_card, image_paths))
        wall = time.time() - t
        per_minute = len(image_paths) / wall * 60
        baseline = baseline or per_minute
        latencies = [r[0] for r in results]
        errors = [r[1] for r in results if r[1]]
        print(f"{level:>8} {per_minute:>9.1f} {per_minute / baseline:>6.1f}x {statistics.median(latencies):>13.1f} "
              f"{max(latencies):>10.1f} {len(errors):>6}" + (f"  {sorted(set(errors))}" if errors else ""), flush=True)


if __name__ == "__main__":
    main()
