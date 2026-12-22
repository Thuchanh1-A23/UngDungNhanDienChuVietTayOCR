"""
Tinh chỉnh VietOCR (vgg_transformer) trên VietHTR-Line -> models/viethtr.pth

    python tools/prepare_viethtr.py
    python train_handwriting.py            :: nên chạy trên GPU (Colab/Kaggle/máy có NVIDIA); CPU gần như không khả thi
    python train_handwriting.py --resume   :: tiếp tục từ checkpoint

Cấu hình: models/config/handwriting.yml (ghi đè lên base.yml + vgg-transformer.yml).
"""
import argparse
import os

import yaml

BASE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(BASE, "models", "config")


def deep_update(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            deep_update(a[k], v)
        else:
            a[k] = v
    return a


def load_cfg():
    out = {}
    for name in ("base.yml", "vgg-transformer.yml", "handwriting.yml"):
        with open(os.path.join(CFG, name), encoding="utf-8") as f:
            deep_update(out, yaml.safe_load(f))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--device", default=None)
    ap.add_argument("--init", default=None, help="đường dẫn trọng số để huấn luyện TIẾP (vd viethtr.pth cũ), thay vì từ model in gốc")
    args = ap.parse_args()

    from vietocr.tool.config import Cfg
    from vietocr.model.trainer import Trainer

    cfg = load_cfg()
    local = os.path.join(BASE, "models", "vgg_transformer.pth")
    if os.path.isfile(local):          # dùng model in sẵn có làm điểm xuất phát, khỏi tải lại
        cfg["pretrain"] = local
    if args.init:
        cfg["pretrain"] = os.path.abspath(args.init)
    if args.device:
        cfg["device"] = args.device
    else:
        import torch
        cfg["device"] = "cuda:0" if torch.cuda.is_available() else "cpu"
    os.makedirs(os.path.dirname(os.path.join(BASE, cfg["trainer"]["export"])), exist_ok=True)

    config = Cfg(cfg)
    config["cnn"]["pretrained"] = True
    trainer = Trainer(config, pretrained=True)
    if args.resume and os.path.isfile(cfg["trainer"]["checkpoint"]):
        trainer.load_checkpoint(cfg["trainer"]["checkpoint"])
    trainer.train()
    print("Xong. Trọng số:", cfg["trainer"]["export"])


if __name__ == "__main__":
    main()
