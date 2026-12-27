"""Read the claims pack once and keep the text, so evals can be repeated in seconds.

    python -m evals.ocr_pack PACK_FOLDER [part] [parts]
"""
import json
import sys
import time
from pathlib import Path

from app.extract import read_file

CACHE = Path("data/ocr_cache")


def pages_for(pack, claim_id, names):
    """Return (pages, seconds spent on OCR)."""
    saved = CACHE / f"{claim_id}.json"
    if not saved.exists():
        start = time.time()
        pages = [p for name in names for p in read_file(Path(pack) / "claims" / claim_id / name)]
        CACHE.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps({"pages": pages, "seconds": round(time.time() - start, 1)}))
    data = json.loads(saved.read_text())
    return data["pages"], data["seconds"]


if __name__ == "__main__":
    pack = Path(sys.argv[1])
    part, parts = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (0, 1)
    for claim in json.loads((pack / "claims_index.json").read_text())[part::parts]:
        _, seconds = pages_for(pack, claim["claim_id"], claim["files"])
        print(claim["claim_id"], seconds, flush=True)
