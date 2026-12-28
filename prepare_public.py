"""Download the two public receipt sets and write them as images + answers.json.

  python3 prepare_public.py [--cache DIR]

data/sroie_test       all 361 SROIE test receipts (Malaysia): company, date, total
data/sroie_practice   120 SROIE training receipts, used only to choose thresholds
data/cord_test        all 100 CORD test receipts (Indonesia): subtotal, discount, service, tax, total, cash, change
data/cord_practice    the 100 CORD validation receipts, used only to choose thresholds

Both sets are CC BY 4.0 (SROIE: ICDAR 2019; CORD: Naver Clova). Revisions are pinned so everyone gets the same files.
SROIE's address field is left out: its answer key has too many typing slips to judge a long string fairly.
"""
import argparse
import io
import json
import random
import shutil
import urllib.request
from pathlib import Path

import pyarrow.parquet as pq
from PIL import Image

ROOT = Path(__file__).parent
HF = "https://huggingface.co/datasets/{}/resolve/{}/data/{}"
SROIE = ("jsdnrs/ICDAR2019-SROIE", "bffe40c26759f3376ec2b3ae9031dbba54cd587c")
CORD = ("naver-clova-ix/cord-v2", "7f0115a4b758a71d6473b8d085751692da2fef98")
SOURCES = {  # name in the cache -> where it comes from
    "sroie_test.parquet": (*SROIE, "test-00000-of-00001.parquet"),
    "sroie_train.parquet": (*SROIE, "train-00000-of-00001.parquet"),
    "cord_test.parquet": (*CORD, "test-00000-of-00001-9c204eb3f4e11791.parquet"),
    "cord_val.parquet": (*CORD, "validation-00000-of-00001-cc3c5779fe22e8ca.parquet")}
MAX_SIDE = 2200  # a few scans are 5,000 pixels wide, far beyond what the model is shown


def fetch(cache: Path, name: str) -> Path:
    path = cache / name
    if not path.exists():
        print(f"downloading {name}", flush=True)
        part = path.with_suffix(".part")
        with urllib.request.urlopen(HF.format(*SOURCES[name]), timeout=60) as r, part.open("wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        part.rename(path)
    return path


def sroie_key(row) -> dict:
    return {k: row["entities"][k] for k in ("company", "date", "total")}


def cord_key(row) -> dict:
    g = json.loads(row["ground_truth"])["gt_parse"]
    sub, tot = (g[k] if isinstance(g.get(k), dict) else {} for k in ("sub_total", "total"))
    values = dict(subtotal=sub.get("subtotal_price"), discount=sub.get("discount_price"), service=sub.get("service_price"),
                  tax=sub.get("tax_price"), total=tot.get("total_price"), cash=tot.get("cashprice"), change=tot.get("changeprice"))
    return {k: v for k, v in values.items() if isinstance(v, str)}  # a few have two values for one field: not judged


def write(cache: Path, source: str, out: str, key, name, sample: int | None = None):
    rows = pq.read_table(fetch(cache, source)).to_pylist()
    picked = sorted(random.Random(25).sample(range(len(rows)), sample)) if sample else range(len(rows))
    folder = ROOT / "data" / out
    folder.mkdir(parents=True, exist_ok=True)
    keys = []
    for i in picked:
        im = Image.open(io.BytesIO(rows[i]["image"]["bytes"])).convert("RGB")
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        values, file = key(rows[i]), name(i, rows[i])
        im.save(folder / file, quality=92)
        keys.append({"file": file, "case": out.split("_")[0], "values": values, "expected": {k: "read" for k in values}})
    (folder / "answers.json").write_text(json.dumps(keys, indent=1, ensure_ascii=False))
    print(f"{len(keys)} receipts, {sum(len(k['values']) for k in keys)} values -> {folder.relative_to(ROOT)}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", type=Path, default=ROOT / "data/downloads")
    cache = ap.parse_args().cache
    cache.mkdir(parents=True, exist_ok=True)
    by_key, by_row = (lambda i, r: f"{r['key']}.jpg"), (lambda i, r: f"cord_{i:03d}.jpg")
    write(cache, "sroie_test.parquet", "sroie_test", sroie_key, by_key)
    write(cache, "cord_test.parquet", "cord_test", cord_key, by_row)
    write(cache, "cord_val.parquet", "cord_practice", cord_key, by_row)
    write(cache, "sroie_train.parquet", "sroie_practice", sroie_key, by_key, sample=120)


if __name__ == "__main__":
    main()
