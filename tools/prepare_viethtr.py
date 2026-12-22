"""
Chuyển VietHTR-Line (Hugging Face, gated) sang định dạng huấn luyện của VietOCR.

Cần trước: được duyệt quyền truy cập + `hf auth login` (hoặc đặt biến HF_TOKEN).

    pip install -U datasets huggingface_hub pillow
    python tools/prepare_viethtr.py                    :: ghi vào data/viethtr/
    python tools/prepare_viethtr.py --val-ratio 0.02

Kết quả:
    data/viethtr/img/train/000001.png ...   (ảnh dòng chữ)
    annotation_train.txt / annotation_val.txt / annotation_test.txt   (mỗi dòng:  đường_dẫn<TAB>văn_bản)

Lưu ý: tập `test` (1.000 dòng) của tác giả tách theo trang nguồn -> chỉ dùng để ĐO, tuyệt đối không đưa vào train.
Tập val được cắt từ train; vì các dòng cùng một trang có thể rơi vào cả train lẫn val nên con số val
sẽ lạc quan hơn thực tế. Hãy tin số đo trên tập test hơn.
"""
import argparse
import os
import random
import sys
import unicodedata
from collections import Counter

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def vocab_set():
    with open(os.path.join(ROOT, "models", "config", "base.yml"), encoding="utf-8") as f:
        return set(yaml.safe_load(f)["vocab"])


# Ký hiệu không có trong bộ ký tự của VietOCR -> dạng ASCII tương đương (để KHÔNG phải bỏ cả dòng)
SYMBOL_MAP = str.maketrans({
    "…": "...", "–": "-", "—": "-", "‑": "-", "−": "-",
    "“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "‚": "'",
})


def clean(text, vocab, rejected=None):
    """NFC + đổi ký hiệu về ASCII + gộp khoảng trắng.
    Trả None nếu rỗng hoặc còn ký tự ngoài bộ ký tự của VietOCR (ghi lại các ký tự đó vào `rejected`)."""
    t = " ".join(unicodedata.normalize("NFC", str(text or "")).translate(SYMBOL_MAP).split())
    if not t:
        return None
    bad = [ch for ch in t if ch not in vocab]
    if bad:
        if rejected is not None:
            rejected.update(set(bad))
        return None
    return t


def dump_split(ds, name, out_dir, vocab, keep_idx=None, rejected=None):
    img_dir = os.path.join(out_dir, "img", name)
    os.makedirs(img_dir, exist_ok=True)
    rows, skipped = [], 0
    for i, ex in enumerate(ds):
        if keep_idx is not None and i not in keep_idx:
            continue
        text = clean(ex["text"], vocab, rejected)
        if text is None:
            skipped += 1
            continue
        rel = f"img/{name}/{i:06d}.png"
        ex["image"].convert("RGB").save(os.path.join(out_dir, rel))
        rows.append(f"{rel}\t{text}")
    return rows, skipped


def write_ann(path, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "viethtr"))
    ap.add_argument("--val-ratio", type=float, default=0.02)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--revision", default=None, help="ghim phiên bản dataset để tái lập (nên ghi lại khi báo cáo)")
    args = ap.parse_args()

    from datasets import load_dataset
    try:
        ds = load_dataset("5CD-AI/VietHTR-Line", token=True, revision=args.revision)
    except Exception as e:
        sys.exit(f"Không tải được dataset: {e}\nKiểm tra: đã được duyệt quyền chưa? đã chạy `hf auth login` chưa?")

    vocab = vocab_set()
    os.makedirs(args.out, exist_ok=True)
    n = len(ds["train"])
    idx = list(range(n))
    random.Random(args.seed).shuffle(idx)
    n_val = max(200, int(n * args.val_ratio))
    val_idx, train_idx = set(idx[:n_val]), set(idx[n_val:])

    rejected = Counter()
    tr, s1 = dump_split(ds["train"], "train", args.out, vocab, train_idx, rejected)
    va, s2 = dump_split(ds["train"], "val", args.out, vocab, val_idx, rejected)
    te, s3 = dump_split(ds["test"], "test", args.out, vocab, None, rejected)
    write_ann(os.path.join(args.out, "annotation_train.txt"), tr)
    write_ann(os.path.join(args.out, "annotation_val.txt"), va)
    write_ann(os.path.join(args.out, "annotation_test.txt"), te)
    print(f"train={len(tr)} val={len(va)} test={len(te)}  (bỏ qua vì ký tự lạ/rỗng: {s1 + s2 + s3})")
    if rejected:
        print("Ký tự làm dòng bị loại (model KHÔNG xuất được; số = số dòng bị ảnh hưởng):")
        for ch, n in rejected.most_common(25):
            print(f"  {ch!r:8} U+{ord(ch):04X} {unicodedata.name(ch, '?'):40} {n}")


if __name__ == "__main__":
    main()
