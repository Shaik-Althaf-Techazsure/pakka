"""Bills for teaching Patram to copy GST bills more exactly, each with the reply it should give.

  python3 training/make_data.py OUTDIR [--rounds 42]        42 rounds of 21 bills = 882

Drawn by make_hard_bills.py from its practice items, with seeds that no test page uses, more fonts and more sizes.
The answers keep Patram's own reply format: every value as printed, null if it is not on the bill, "unreadable" if the
damage hides it, "conflict" if it was changed by hand. No public bill and no test page is used for training.
"""
import argparse
import json
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import make_hard_bills as mh  # noqa: E402
from PIL import Image  # noqa: E402

URW = "/usr/share/fonts/opentype/urw-base35/"
SANS = [(mh.FONT, mh.BOLD), (URW + "NimbusSans-Regular.otf", URW + "NimbusSans-Bold.otf"), (URW + "P052-Roman.otf", URW + "P052-Bold.otf"),
        (URW + "C059-Roman.otf", URW + "C059-Bold.otf"), (URW + "NimbusSansNarrow-Regular.otf", URW + "NimbusSansNarrow-Bold.otf")]
MONO = [mh.MONO, URW + "NimbusMonoPS-Bold.otf", URW + "NimbusMonoPS-Regular.otf"]
HARD_TO_READ = ("tiny_forward", "photocopy", "shaken_photo", "out_of_focus", "faded")  # shrinking these too would teach it to guess
DATES = {"a4": "%d-%m-%Y", "thermal": "%d/%m/%y", "plain": "%d %b %Y"}
KEYS = ["seller_gstin", "buyer_gstin", "invoice_no", "date", "taxable", "cgst", "sgst", "igst", "total_gst", "round_off", "total"]


def answer(key: dict) -> str:
    """The reply a careful reader would give, in the words of prompts/gst.txt."""
    v, layout, rupee = key["values"], key["layout"], "₹ " if key["layout"] == "plain" else ""
    out = dict.fromkeys(KEYS)
    out.update({f: v[f] for f in ("seller_gstin", "buyer_gstin", "invoice_no")})
    out["date"] = date.fromisoformat(v["date"]).strftime(DATES[layout])
    out.update({f: rupee + mh.inr(v[f]) for f in ("taxable", "total")})
    if layout != "thermal":
        out["total_gst"] = rupee + mh.inr(v["tax"])
    elif key["inter_state"]:
        out["igst"] = mh.inr(v["tax"])
    else:
        out["cgst"] = out["sgst"] = mh.inr(v["tax"] / 2)
    for f, what in key["expected"].items():
        if what != "read":
            out[f] = None if what == "absent" else what
    return json.dumps(out, ensure_ascii=False)


def one(job):
    r, k, out = job
    case, layouts = mh.CASES[k]
    rng = random.Random(f"train/{r}/{k}")
    mh.FONT, mh.BOLD = rng.choice(SANS)
    mh.MONO = rng.choice(MONO)
    items = [i for i in json.loads((ROOT / "data/items.json").read_text()) if i["split"] == "practice"]
    im, key, quality = mh.build(case, layouts[r % len(layouts)], items, rng)
    if case not in HARD_TO_READ and rng.random() < 0.5:
        s = rng.uniform(0.6, 1.0)
        im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    name = f"train_{r:03d}_{k:02d}.jpg"
    im.save(out / name, quality=quality)
    return dict(file=name, case=case, answer=answer(key))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--rounds", type=int, default=42)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(r, k, a.out) for r in range(a.rounds) for k in range(len(mh.CASES))]
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(one, jobs, chunksize=8))
    (a.out / "train.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    print(f"{len(rows)} training bills -> {a.out}")


if __name__ == "__main__":
    main()
