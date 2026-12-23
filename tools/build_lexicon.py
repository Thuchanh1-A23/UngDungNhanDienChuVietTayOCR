"""
Dựng từ điển âm tiết từ văn bản huấn luyện -> models/vi_lexicon.json

    python tools/build_lexicon.py                      (đọc data/viethtr/annotation_train.txt)
Chỉ dùng tập TRAIN để khi đo trên tập test không bị "lộ đáp án".
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from vi_postprocess import Lexicon  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ann", default=os.path.join(ROOT, "data", "viethtr", "annotation_train.txt"))
    ap.add_argument("--out", default=os.path.join(ROOT, "models", "vi_lexicon.json"))
    a = ap.parse_args()
    with open(a.ann, encoding="utf-8") as f:
        lines = [l.rstrip("\n").split("\t", 1)[1] for l in f if "\t" in l]
    lex = Lexicon.build(lines)
    lex.save(a.out)
    print(f"{len(lines)} dòng -> {len(lex.uni)} âm tiết, {len(lex.bi)} cặp. Đã ghi {a.out}")


if __name__ == "__main__":
    main()
