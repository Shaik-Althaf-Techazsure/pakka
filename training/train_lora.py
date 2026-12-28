"""Teach Patram 1.5 to copy GST bills more exactly: a LoRA on its language model, on one 24 GB GPU.

  python3 training/train_lora.py MODEL_DIR DATA_DIR OUT.safetensors [--rank 16] [--lr 1e-4] [--limit N]

The picture encoder stays as it is, and only the attention and feed-forward layers of the language model get small add-on
weights. The LoRA is written out here in a few lines, so nothing beyond torch and transformers is needed. training/train.sh
runs this in a suitable container, and training/merge.py then adds the result to the model's own weights.
"""
import argparse
import json
import math
import random
import time
from pathlib import Path

import torch
import torch.nn.functional as F
from PIL import Image
from safetensors.torch import save_file
from torch import nn

PARTS = ("qkv_proj", "o_proj", "up_gate_proj", "down_proj")


class LoRA(nn.Module):
    def __init__(self, base: nn.Linear, rank: int, scale: float):
        super().__init__()
        self.base, self.scale = base, scale
        self.a = nn.Parameter(torch.empty(rank, base.in_features, device=base.weight.device, dtype=torch.float32))
        self.b = nn.Parameter(torch.zeros(base.out_features, rank, device=base.weight.device, dtype=torch.float32))
        nn.init.kaiming_uniform_(self.a, a=math.sqrt(5))

    def forward(self, x):
        return self.base(x) + (F.linear(F.linear(x, self.a.to(x.dtype)), self.b.to(x.dtype)) * self.scale)


def add_lora(model, rank: int, scale: float) -> dict[str, LoRA]:
    """Wrap the language model's linear layers. Returns weight name in the checkpoint -> layer."""
    model.requires_grad_(False)
    out = {}
    for name, layer in list(model.named_modules()):
        if ".language_model.layers." in f".{name}" and name.rsplit(".", 1)[-1] in PARTS and isinstance(layer, nn.Linear):
            parent, child = name.rsplit(".", 1)
            wrapped = LoRA(layer, rank, scale)
            setattr(model.get_submodule(parent), child, wrapped)
            out[f"{name}.weight"] = wrapped
    if not out:
        raise SystemExit("found no language-model layers to train; the model code has changed")
    return out


def example(processor, folder: Path, row: dict, prompt: str, device) -> tuple[dict, torch.Tensor]:
    """Exactly what the server sends (picture first, then the prompt), followed by the right answer."""
    im = Image.open(folder / row["file"]).convert("RGB")
    chat = [{"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": prompt}]}]
    x = processor.apply_chat_template(chat, tokenize=True, add_generation_prompt=True, return_tensors="pt", return_dict=True)
    target = processor.tokenizer(row["answer"] + "<|im_end|>", return_tensors="pt", add_special_tokens=False)["input_ids"]
    x["input_ids"] = torch.cat([x["input_ids"], target], 1)
    x["attention_mask"] = torch.cat([x["attention_mask"], torch.ones_like(target)], 1)
    x["token_type_ids"] = torch.cat([x["token_type_ids"], torch.zeros_like(target)], 1)
    return {k: v.to(device) for k, v in x.items()}, target.to(device)


def loss_of(model, x: dict, target: torch.Tensor) -> torch.Tensor:
    hidden = model.model(**x, use_cache=False).last_hidden_state
    logits = model.lm_head(hidden[:, -target.shape[1] - 1:-1])  # only the positions that predict the answer
    return F.cross_entropy(logits.float().flatten(0, 1), target.flatten())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model"), ap.add_argument("data", type=Path), ap.add_argument("out", type=Path)
    ap.add_argument("--prompt", type=Path, default=Path(__file__).resolve().parent.parent / "prompts/gst.txt")
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--batch", type=int, default=4, help="bills per update; they are read one at a time")
    ap.add_argument("--limit", type=int, default=0, help="use only this many bills, for a quick trial")
    ap.add_argument("--hold", type=int, default=21, help="bills kept aside to watch the loss")
    a = ap.parse_args()
    from transformers import AutoModelForImageTextToText, AutoProcessor
    torch.manual_seed(25)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    processor = AutoProcessor.from_pretrained(a.model, trust_remote_code=True)
    model = AutoModelForImageTextToText.from_pretrained(a.model, trust_remote_code=True, dtype=torch.bfloat16, attn_implementation="sdpa").to(device)
    layers = add_lora(model, a.rank, scale=2.0)
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    params = [p for p in model.parameters() if p.requires_grad]
    print(f"{len(layers)} layers, {sum(p.numel() for p in params) / 1e6:.1f} M trainable weights", flush=True)

    rows = [json.loads(line) for line in (a.data / "train.jsonl").read_text().splitlines()]
    held, rows = rows[-a.hold:], rows[:-a.hold]
    rows = rows[:a.limit] if a.limit else rows
    prompt = a.prompt.read_text().strip()
    steps = math.ceil(len(rows) / a.batch) * a.epochs
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.01)
    warm = max(1, steps // 20)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min((s + 1) / warm, 0.05 + 0.95 * (1 + math.cos(math.pi * s / steps)) / 2))

    def watch():
        model.eval()
        with torch.no_grad():
            return sum(loss_of(model, *example(processor, a.data, r, prompt, device)).item() for r in held) / len(held)

    def save():
        a.out.parent.mkdir(parents=True, exist_ok=True)
        save_file({f"{n}.{k}": getattr(m, k).detach().half().cpu().contiguous() for n, m in layers.items() for k in "ab"}, a.out,
                  metadata={"scale": "2.0", "rank": str(a.rank), "base": "bharatgenai/Patram1.5-7B"})

    print(f"before: held-out loss {watch():.4f}", flush=True)
    start, step, seen = time.time(), 0, 0
    for epoch in range(a.epochs):
        order = random.Random(epoch).sample(rows, len(rows))
        for i in range(0, len(order), a.batch):
            model.train()
            batch, total = order[i:i + a.batch], 0.0
            for r in batch:
                loss = loss_of(model, *example(processor, a.data, r, prompt, device)) / len(batch)
                loss.backward()
                total += loss.item()
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step(), sched.step(), opt.zero_grad(set_to_none=True)
            step, seen = step + 1, seen + len(batch)
            if step % 5 == 0 or step == steps:
                memory = f", {torch.cuda.max_memory_allocated() / 2**30:.1f} GB" if device == "cuda" else ""
                print(f"step {step}/{steps}  loss {total:.4f}  {(time.time() - start) / seen:.1f} s a bill{memory}", flush=True)
            if step % 50 == 0:
                save()
    save()
    print(f"after: held-out loss {watch():.4f}\nsaved {a.out}", flush=True)


if __name__ == "__main__":
    main()
