#!/usr/bin/env python3
"""Detect and track people through a whole video and save every box.

    .venv/bin/python detect_period.py VIDEO out/period1_det.csv [--every 2] [--start S --length S]
    .venv/bin/python detect_period.py VIDEO out/period3_det.csv --resume     # carry on an interrupted run

One row per box per processed frame: frame, second, track id, box, confidence,
the torso's median lightness and colour (for sorting into teams afterwards),
the row where the ice starts and the frame's ice share. Frames that are not
a view of the ice (scoreboard, crowd) are skipped and break the tracks.
Nothing is decided here; teams, rink position and shots are worked out from
this file, so the slow pass over the video only has to run once.
"""
import argparse
import csv
import time

import cv2
import numpy as np
from ultralytics import YOLO
import os

# ice = low colour and brighter than this (0-255). Lakehead's ice clears 165; Varsity's
# stream is greyer and needs ~130. run_game.py sets it from the game's "ice_v".
ICE_V = int(os.environ.get("ICE_V", "165"))

MIN_ICE = 0.30


def ice_mask(frame):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    return (hsv[..., 1] < 45) & (hsv[..., 2] > ICE_V)


def torso(frame, box):
    x1, y1, x2, y2 = box
    h, w = y2 - y1, x2 - x1
    t = frame[int(y1 + 0.22 * h):int(y1 + 0.50 * h), int(x1 + 0.30 * w):int(x2 - 0.30 * w)]
    if t.size == 0:
        return None
    lab = cv2.cvtColor(t, cv2.COLOR_BGR2LAB).reshape(-1, 3)
    return np.median(lab, axis=0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("out")
    ap.add_argument("--every", type=int, default=2)
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--length", type=float)
    ap.add_argument("--resume", action="store_true",
                    help="drop the last (possibly partial) frame in OUT and append from there; "
                         "track ids continue above the old ones")
    a = ap.parse_args()
    tid_offset, mode = 0, "w"
    if a.resume:
        import pandas as pd
        old = pd.read_csv(a.out)
        last = int(old.frame.max())
        old[old.frame < last].to_csv(a.out, index=False)
        a.start, tid_offset, mode = last / 30.0, int(old.tid.max()) + 1, "a"
        print(f"resuming at frame {last} ({last / 30 / 60:.1f} min), track ids from {tid_offset}", flush=True)

    model = YOLO("yolo11m.pt")
    cap = cv2.VideoCapture(a.video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    first = int(round(a.start * fps))
    last = min(total, first + int(a.length * fps)) if a.length else total
    cap.set(cv2.CAP_PROP_POS_FRAMES, first)
    t0, done = time.time(), 0
    with open(a.out, mode, newline="") as f:
        w = csv.writer(f)
        if mode == "w":
            w.writerow("frame sec tid x1 y1 x2 y2 conf L A B ice_top ice".split())
        for i in range(first, last):
            if not cap.grab():
                break
            if (i - first) % a.every:
                continue
            ok, frame = cap.retrieve()
            if not ok:
                continue
            mask = ice_mask(cv2.resize(frame, (320, 180)))
            ice = float(mask.mean())
            if ice < MIN_ICE:
                model.predictor and model.predictor.trackers[0].reset()
                continue
            rows = np.where(mask.mean(axis=1) > 0.5)[0]
            top = int(rows[0] * 4) if len(rows) else 0
            r = model.track(frame, persist=True, classes=[0], conf=0.2, imgsz=1280,
                            tracker="bytetrack.yaml", device="mps", verbose=False)[0]
            done += 1
            if r.boxes.id is not None:
                for box, tid, c in zip(r.boxes.xyxy.cpu().numpy(), r.boxes.id.int().tolist(),
                                       r.boxes.conf.tolist()):
                    if box[3] < top:              # feet above the ice: crowd, bench
                        continue
                    lab = torso(frame, box)
                    if lab is None:
                        continue
                    w.writerow([i, round(i / fps, 2), tid + tid_offset, *(int(v) for v in box), round(c, 2),
                                *(int(v) for v in lab), top, round(ice, 2)])
            if done % 500 == 0:
                rate = done / (time.time() - t0)
                print(f"{i / fps / 60:5.1f} min of video  {rate:.1f} frames/s", flush=True)
                f.flush()
    print("done", flush=True)


if __name__ == "__main__":
    main()
