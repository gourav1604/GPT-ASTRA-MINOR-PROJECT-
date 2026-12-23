from __future__ import annotations

import hashlib
import os
from collections import OrderedDict
from pathlib import Path
from typing import List

import numpy as np

from app.config import settings
from app.services.tracker import TRACK_LOW_THRESHOLD, DetectionBox


class ModelWeightsMissingError(RuntimeError):
    """Raised explicitly when YOLO11 weights are required but missing on disk."""


class YOLO11BusDetector:
    """YOLO11 detector filtering COCO bus class (5) on CPU/GPU."""

    BUS_CLASS_ID = 5

    def __init__(self, weights_path: Path, conf_threshold: float = 0.35) -> None:
        self.weights_path = Path(weights_path)
        if not self.weights_path.exists() or not self.weights_path.is_file():
            raise ModelWeightsMissingError(
                f"YOLO11 weights not found at '{self.weights_path}'. "
                "Run 'python scripts/download_models.py' first."
            )

        cfg_dir = settings.data_path / ".ultralytics"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        os.environ["YOLO_CONFIG_DIR"] = str(cfg_dir)
        from ultralytics import YOLO

        self.model = YOLO(str(self.weights_path))
        self.conf_threshold = conf_threshold
        self._recorded_boxes: OrderedDict[tuple, List[DetectionBox]] = OrderedDict()

    def detect_recorded(self, frame_bgr: np.ndarray) -> List[DetectionBox]:
        """Reuse only predictions for identical inputs to this model on replays."""
        key = (frame_bgr.shape, hashlib.sha256(frame_bgr).digest())
        if key in self._recorded_boxes:
            self._recorded_boxes.move_to_end(key)
            return self._recorded_boxes[key]
        boxes = self.detect(frame_bgr)
        self._recorded_boxes[key] = boxes
        if len(self._recorded_boxes) > 4096:
            self._recorded_boxes.popitem(last=False)
        return boxes

    def detect(self, frame_bgr: np.ndarray) -> List[DetectionBox]:
        results = self.model.predict(
            source=frame_bgr,
            classes=[self.BUS_CLASS_ID],
            # ByteTrack needs these lower-confidence candidates for its
            # second matching pass when a bus is partially obscured.
            conf=min(self.conf_threshold, TRACK_LOW_THRESHOLD),
            verbose=False,
        )
        boxes_out: List[DetectionBox] = []
        if not results:
            return boxes_out
        boxes = results[0].boxes
        if boxes is None or len(boxes) == 0:
            return boxes_out

        xyxy_arr = boxes.xyxy.cpu().numpy()
        conf_arr = boxes.conf.cpu().numpy()
        cls_arr = boxes.cls.cpu().numpy()
        for (x1, y1, x2, y2), conf, cls_id in zip(xyxy_arr, conf_arr, cls_arr):
            boxes_out.append(
                DetectionBox(
                    x1=float(x1),
                    y1=float(y1),
                    x2=float(x2),
                    y2=float(y2),
                    conf=float(conf),
                    cls_id=int(cls_id),
                )
            )
        return boxes_out
