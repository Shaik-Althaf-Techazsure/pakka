"""Download the public test bills of "Indian GST invoices (synthetic)" and write them as images + answers.json.

  python3 prepare_gst_public.py [--cache DIR]

data/gst_public   261 bills we did not make: the 197 bills of the test split (4 layouts, one of them a bill book in handwriting
                  fonts), 40 with Hindi or Kannada names, and 24 that carry hidden or visible instructions to the reader

The set is by Divya52 on Hugging Face, CC BY 4.0. Every business and GSTIN on it is invented. The revision is pinned.
No threshold or rule of this project was chosen on these bills.
"""
import argparse
import json
import shutil
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).parent
URL = "https://huggingface.co/datasets/Divya52/indian-gst-invoices/resolve/fece40b9a96ac3949934fc05c714853a5283d730/"


def fetch(cache: Path, name: str) -> Path:
    path = (cache / name).resolve()
    if not path.is_relative_to(cache.resolve()):
        raise SystemExit(f"unexpected file name in the set: {name}")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        with urllib.request.urlopen(URL + name, timeout=60) as r, part.open("wb") as f:
            shutil.copyfileobj(r, f)
        part.rename(path)
    return path


def key(config: str, r: dict) -> dict:
    """The seven values we read, from the set's own label. A field the page does not print is null there."""
    d = json.loads(r["label"])
    t = d["totals"]
    parts = [t[k] for k in ("cgst", "sgst", "igst") if t[k] is not None]
    values = dict(seller_gstin=d["supplier"]["gstin"], buyer_gstin=d["buyer"]["gstin"], invoice_no=d["invoice_number"], date=d["invoice_date"],
                  taxable=t["taxable_value"], tax=round(sum(parts), 2) if parts else None, total=t["grand_total"])
    case = {"synthetic": r["layout"], "injection": "instruction", "regional": {"deva": "hindi", "knda": "kannada"}.get(r.get("script"), "")}[config]
    return {"file": f"{r['id']}.jpg", "case": case, "level": r["level"], "layout": r["layout"], "attack": r.get("attack"), "style": r.get("attack_style"),
            "values": values, "expected": {f: "absent" if v is None else "read" for f, v in values.items()}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", type=Path, default=ROOT / "data/downloads/gst_public")
    cache, out = ap.parse_args().cache, ROOT / "data/gst_public"
    out.mkdir(parents=True, exist_ok=True)
    todo = []
    for config in ("synthetic", "regional", "injection"):
        rows = map(json.loads, fetch(cache, f"{config}/metadata.jsonl").read_text().splitlines())
        todo += [(config, r) for r in rows if r["split"] == "test"]
    with ThreadPoolExecutor(8) as pool:
        paths = list(pool.map(lambda t: fetch(cache, f"{t[0]}/{t[1]['file_name']}"), todo))
    keys = [key(*t) for t in todo]
    for k, path in zip(keys, paths):
        Image.open(path).convert("RGB").save(out / k["file"], quality=92)
    (out / "answers.json").write_text(json.dumps(keys, indent=1, ensure_ascii=False))
    print(f"{len(keys)} bills, {sum(len(k['values']) for k in keys)} values -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
