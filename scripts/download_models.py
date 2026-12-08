"""Download YOLO11n weights for bus detection.

Usage:
    python scripts/download_models.py
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT_DIR / "backend" / "models"


def download_yolo11n() -> Path:
    cfg_dir = ROOT_DIR / "backend" / "data" / ".ultralytics"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("YOLO_CONFIG_DIR", str(cfg_dir))

    from ultralytics import YOLO

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / "yolo11n.pt"
    if target.exists():
        print(f"YOLO11 weights already present at: {target}")
        return target

    print("Downloading yolo11n.pt via Ultralytics...")
    model = YOLO("yolo11n.pt")
    ckpt_path = Path(model.ckpt_path) if getattr(model, "ckpt_path", None) else Path("yolo11n.pt")
    if ckpt_path.exists() and ckpt_path.resolve() != target.resolve():
        shutil.copy2(ckpt_path, target)
    print(f"Saved YOLO11 weights to: {target}")
    return target


def main() -> None:
    try:
        download_yolo11n()
    except Exception as exc:
        print(f"Model download failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
