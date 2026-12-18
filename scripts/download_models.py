"""Download YOLO11n weights for bus detection.

Usage:
    python scripts/download_models.py
"""
from __future__ import annotations

from hashlib import sha256
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT_DIR = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT_DIR / "backend" / "models"
URL = "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt"
DIGEST = "0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1"


def download_yolo11n() -> Path:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / "yolo11n.pt"
    if target.exists():
        if sha256(target.read_bytes()).hexdigest() != DIGEST:
            raise ValueError("Unexpected YOLO11n checksum. Move the existing weights aside before retrying.")
        print(f"YOLO11 weights already present at: {target}")
        return target

    print("Downloading YOLO11n from Ultralytics...")
    with urlopen(URL, timeout=90) as response:
        data = response.read(8 * 1024 * 1024)
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("Incomplete or unexpected YOLO11n weights.")
    with target.open("xb") as file:
        file.write(data)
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
