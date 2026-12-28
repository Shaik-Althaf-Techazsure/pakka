"""Printable made-up bills for real phone photos: 20 to print and photograph, 10 short ones to copy by hand.

  python3 make_print_bills.py [OUTDIR]     default: data/bills_photo

Writes print_me.pdf (two bills to a page), copy_by_hand.pdf, and answers.json. Photos go in the same folder, named after
the code printed beside each bill (P01.jpg, H01.jpg, ...). Items come from the "final" list, so nothing here was used
to choose prompts or thresholds.
"""
import json
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from make_hard_bills import DEJAVU, FIELDS, LAYOUTS, ROOT, inr, make_bill

W, H = 1654, 2339  # A4 at 200 dots per inch


def font(size, bold=False):
    return ImageFont.truetype(f"{DEJAVU}Sans{'-Bold' if bold else ''}.ttf", size)


def shorten(b, n):
    b["lines"] = b["lines"][:n]
    b["taxable"], b["tax"] = (round(sum(x[k] for x in b["lines"]), 2) for k in ("taxable", "tax"))
    b["total"] = round(b["taxable"] + b["tax"], 2)
    return b


def key(code, b, case, layout):
    return dict(file=f"{code}.jpg", case=case, layout=layout, seller=b["seller"], values={f: b[f] or None for f in FIELDS},
                expected=dict.fromkeys(FIELDS, "read"), lines=b["lines"], inter_state=b["inter_state"], supplier_errors=[])


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data/bills_photo"
    out.mkdir(parents=True, exist_ok=True)
    if list(out.glob("[PH]*.jpg")):
        sys.exit(f"{out} already holds photos and their answer key; give another folder")
    items = [r for r in json.loads((ROOT / "data/items.json").read_text()) if r["split"] == "final"]
    keys, pages = [], []
    for i in range(20):
        code, layout = f"P{i + 1:02d}", ("a4", "thermal", "plain")[i % 3]
        b = make_bill(random.Random(f"photo/{i}"), items)
        if layout == "thermal":
            shorten(b, 3)
        im = LAYOUTS[layout](b).im
        if i % 2 == 0:
            pages.append(Image.new("RGB", (W, H), "white"))
            ImageDraw.Draw(pages[-1]).line([(0, H // 2), (W, H // 2)], fill=(170, 170, 170), width=2)
        k = min((W - 200) / im.width, (H // 2 - 130) / im.height)
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        g, x, y = ImageDraw.Draw(pages[-1]), (W - im.width) // 2, i % 2 * H // 2 + 60
        pages[-1].paste(im, (x, y))
        g.rectangle([x - 1, y - 1, x + im.width, y + im.height], outline=(205, 205, 205))
        g.text((W - 130, y - 40), code, font=font(34, True), fill="black")
        keys.append(key(code, b, "real_photo", layout))
    pages[0].save(out / "print_me.pdf", save_all=True, append_images=pages[1:], resolution=200)

    sheets = []
    for i in range(10):
        code = f"H{i + 1:02d}"
        b = shorten(make_bill(random.Random(f"hand/{i}"), items), 2)
        if i % 5 == 0:
            sheets.append(Image.new("RGB", (W, H), "white"))
        g, y = ImageDraw.Draw(sheets[-1]), 70 + i % 5 * 445
        d = "/".join(reversed(b["date"].split("-")))
        g.text((90, y), f"{code}   (copy everything below by hand onto plain paper)", font=font(26, True), fill="black")
        rows = [b["seller"], f"GSTIN {b['seller_gstin']}", f"Bill No {b['invoice_no']}        Date {d}", f"To {b['buyer']}   GSTIN {b['buyer_gstin']}"]
        rows += [f"{n}. {x['description']}   {x['qty']} x {inr(x['unit_price'])} = {inr(x['taxable'])}   GST {x['gst_rate']:g}%" for n, x in enumerate(b["lines"], 1)]
        rows += [f"Taxable {inr(b['taxable'])}     GST {inr(b['tax'])}     Total {inr(b['total'])}"]
        for j, r in enumerate(rows):
            g.text((130, y + 52 + j * 46), r, font=font(29), fill="black")
        keys.append(key(code, b, "handwritten", "hand"))
    sheets[0].save(out / "copy_by_hand.pdf", save_all=True, append_images=sheets[1:], resolution=200)
    (out / "answers.json").write_text(json.dumps(keys, indent=1, ensure_ascii=False))
    print(f"20 bills on {len(pages)} pages and 10 to copy on {len(sheets)} pages -> {out}")


if __name__ == "__main__":
    main()
