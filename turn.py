"""Finds the right way up for a photo taken sideways or upside down.

  python3 turn.py FOLDER FIELDS.jsonl OUT.jsonl [--url http://localhost:8000/v1] [--all]

A phone often saves a photo of a bill on a table sideways, and Patram then misreads many of its GSTINs. So when Patram is not
sure of a page, the page is turned and read the three other ways, and the way it reads with the most certainty is kept.
Certainty is the average probability of the tokens it wrote. We also tried keeping the way that proves the most values, but
on the practice bills that let 3 wrong values through: with four readings to pick from, a wrong one can add up by luck.
--all reads every page all ways (used on the practice bills to choose SURE).
"""
import argparse
import io
import json
import math
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from read_bills import ask, call

WAYS = (90, 180, 270)  # degrees, against the clock
SURE = 0.97  # a page read with at least this certainty is not turned
PROMPT = Path(__file__).with_name("prompts") / "gst.txt"


def turned(path: Path, degrees: int) -> bytes:
    if not degrees:
        return path.read_bytes()
    from PIL import Image  # here, so that evaluate.py needs nothing but Python
    b = io.BytesIO()
    Image.open(path).convert("RGB").rotate(degrees, expand=True).save(b, "JPEG", quality=95)
    return b.getvalue()


def certainty(row: dict) -> float:
    """The (geometric) average probability of the tokens in a reading."""
    return math.exp(sum(p for _, p in row["tokens"]) / max(1, len(row["tokens"])))


def right_way(first: dict, others: list[dict]) -> dict:
    """The reading to use: the first if Patram was sure enough of it, or else the one it was most certain of."""
    return first if certainty(first) >= SURE else max([first, *others], key=certainty)


def read_turned(url: str, model: str, path: Path, degrees: int) -> dict:
    with tempfile.TemporaryDirectory() as d:
        page = Path(d) / path.name
        page.write_bytes(turned(path, degrees))
        return {**ask(url, model, page, PROMPT.read_text().strip(), 400), "turn": degrees}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("fields", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--url", default="http://localhost:8000/v1")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    first = [json.loads(x) for x in a.fields.read_text().splitlines()]
    done = {(r["file"], r["turn"]) for r in map(json.loads, a.out.read_text().splitlines())} if a.out.exists() else set()
    todo = [(r["file"], w) for r in first if a.all or certainty(r) < SURE for w in WAYS if (r["file"], w) not in done]
    model = call(f"{a.url}/models", timeout=15)["data"][0]["id"]
    print(f"{len({f for f, _ in todo})} of {len(first)} pages to turn and read again, {len(done)} readings already done", flush=True)
    failed = 0

    def one(job):
        try:
            return read_turned(a.url, model, a.folder / job[0], job[1])
        except (OSError, KeyError, ValueError) as e:
            return f"{job[0]} turned {job[1]}: FAILED {e}"
    with a.out.open("a") as f, ThreadPoolExecutor(4) as pool:
        for r in pool.map(one, todo):
            if isinstance(r, str):
                failed += 1
                print(" ", r)
            else:
                f.write(json.dumps({**r, "model": model}, ensure_ascii=False) + "\n")
                f.flush()
    if failed:
        sys.exit(f"{failed} failed; run the same command again to retry them")


if __name__ == "__main__":
    main()
