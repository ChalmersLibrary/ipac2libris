"""Download catalog card images from the Chalmers IPAC server.

Loops over a range of ids, fetching each image and saving it as
"{id}.jpeg" in the output folder. Existing files are skipped, so the
script can safely be re-run to resume an interrupted download.
"""

import argparse
import time
from pathlib import Path

import requests

URL_TEMPLATE = "https://ipac.lib.chalmers.se/chalmers-kat65/image?scale=1.0&catId=1&pos={pos}&altMedia=false"


def download_images(start: int, end: int, out_dir: Path, delay: float, retries: int) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    for pos in range(start, end + 1):
        out_path = out_dir / f"{pos}.jpeg"
        if out_path.exists():
            continue

        url = URL_TEMPLATE.format(pos=pos)
        for attempt in range(1, retries + 1):
            try:
                response = session.get(url, timeout=30)
                response.raise_for_status()
                out_path.write_bytes(response.content)
                print(f"Saved {out_path.name} ({len(response.content)} bytes)")
                break
            except requests.RequestException as exc:
                print(f"[{pos}] attempt {attempt}/{retries} failed: {exc}")
                if attempt == retries:
                    print(f"[{pos}] giving up")
                else:
                    time.sleep(delay)

        time.sleep(delay)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download IPAC catalog card images by id.")
    parser.add_argument("--start", type=int, default=1, help="First id to download (default: 1)")
    parser.add_argument("--end", type=int, default=130000, help="Last id to download, inclusive (default: 130000)")
    parser.add_argument("--out-dir", type=Path, default=Path("./cth_cards"), help="Folder to save images in (default: ./cth_cards)")
    parser.add_argument("--delay", type=float, default=0.2, help="Delay in seconds between requests (default: 0.2)")
    parser.add_argument("--retries", type=int, default=3, help="Retries per id on failure (default: 3)")
    args = parser.parse_args()

    download_images(args.start, args.end, args.out_dir, args.delay, args.retries)


if __name__ == "__main__":
    main()
