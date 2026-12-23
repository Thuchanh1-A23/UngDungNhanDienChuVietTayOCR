"""
Đo CER/WER của model chữ viết tay trên tập test VietHTR-Line (không dùng khi train).
Chạy thẳng trên ảnh dòng, không qua phát hiện chữ -> đo riêng chất lượng bộ đọc.

    python evaluate_handwriting.py [--weights models/viethtr.pth] [--limit 200] [--baseline]
                                   [--lexicon models/vi_lexicon.json]
--baseline: đo thêm model chữ in gốc trên cùng tập để thấy mức cải thiện.
--lexicon : đo thêm kết quả SAU khi sửa dấu bằng từ điển (chế độ strict và loose) để biết có đáng bật không.
"""
import argparse
import os

from PIL import Image

import accuracy
import ocr_engine

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "viethtr")


def read_ann(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if "\t" in line:
                p, t = line.rstrip("\n").split("\t", 1)
                yield p, t


def predict_all(predictor, items):
    return [predictor.predict(Image.open(os.path.join(DATA, rel)).convert("RGB")) for rel, _ in items]


def score(hyps, items):
    ce = cd = we = wd = 0
    for hyp, (_, ref) in zip(hyps, items):
        r = accuracy.evaluate(hyp, ref)
        if r.get("evaluated"):
            ce += r["char_distance"]; cd += r["ref_chars"]; we += r["word_distance"]; wd += r["ref_words"]
    return 100 * ce / max(cd, 1), 100 * we / max(wd, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--lexicon", default=None)
    a = ap.parse_args()
    items = list(read_ann(os.path.join(DATA, "annotation_test.txt")))
    if a.limit:
        items = items[:a.limit]
    hw = ocr_engine.load_handwriting_model(a.weights)
    hyps = predict_all(hw, items)
    cer, wer = score(hyps, items)
    print(f"Chữ viết tay ({len(items)} dòng): CER = {cer:.2f}%  WER = {wer:.2f}%")
    if a.lexicon:
        from vi_postprocess import Lexicon
        lex = Lexicon.load(a.lexicon)
        for mode in ("strict", "loose"):
            fixed = [lex.correct_line(h, mode=mode) for h in hyps]
            c2, w2 = score(fixed, items)
            changed = sum(x != y for x, y in zip(hyps, fixed))
            print(f"  + sửa bằng từ điển [{mode}]: CER = {c2:.2f}%  WER = {w2:.2f}%  (đổi {changed}/{len(items)} dòng)")
    if a.baseline:
        _, printed = ocr_engine.load_models()
        cer, wer = score(predict_all(printed, items), items)
        print(f"Model chữ in gốc (đối chứng):   CER = {cer:.2f}%  WER = {wer:.2f}%")


if __name__ == "__main__":
    main()
