"""Add trained LoRA weights to a copy of Patram, so the usual server can load it.

  python3 training/merge.py MODEL_DIR LORA.safetensors OUT_DIR

Every file of MODEL_DIR is copied to OUT_DIR, with the trained layers changed.
"""
import json
import shutil
import sys
from pathlib import Path

import torch
from safetensors import safe_open
from safetensors.torch import load_file, save_file


def main(model: Path, lora: Path, out: Path):
    with safe_open(lora, "pt") as f:
        scale = float(f.metadata()["scale"])
        delta = {k[:-2]: (f.get_tensor(k), f.get_tensor(k[:-1] + "b")) for k in f.keys() if k.endswith(".a")}
    where = json.loads((model / "model.safetensors.index.json").read_text())["weight_map"]
    missing = [k for k in delta if k not in where]
    if missing:
        sys.exit(f"{len(missing)} trained layers are not in the model, e.g. {missing[0]}")
    changed = {where[k] for k in delta}
    for src in model.rglob("*"):
        rel = src.relative_to(model)
        if src.is_dir() or rel.parts[0] in (".git", ".cache") or src.name in changed:
            continue
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.unlink(missing_ok=True)
        shutil.copy2(src, dst)
    done, device = 0, "cuda" if torch.cuda.is_available() else "cpu"
    for name in sorted(changed):
        with safe_open(model / name, "pt") as f:
            meta = f.metadata()
        tensors = load_file(model / name)
        for k in [k for k in tensors if k in delta]:
            a, b = (t.to(device) for t in delta[k])
            tensors[k] = (tensors[k].to(device).float() + scale * (b @ a)).to(tensors[k].dtype).cpu()
            done += 1
        save_file(tensors, out / name, metadata=meta)
        print(f"wrote {name}", flush=True)
    if done != len(delta):
        sys.exit(f"merged {done} of {len(delta)} layers")
    print(f"merged {done} layers -> {out}")


if __name__ == "__main__":
    main(*(Path(p) for p in sys.argv[1:4]))
