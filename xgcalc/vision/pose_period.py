#!/usr/bin/env python3
"""Body pose (17 keypoints) for every on-ice player box, top-down.

    .venv/bin/python -W ignore pose_period.py VIDEO out/periodN_players.csv out/periodN_pose.npz [--every 2] [--start S --length S]

Players are 60-120 px tall in this footage, too small for a whole-frame pose
pass, so each player box (padded) is cut out, scaled up and run through
YOLO11s-pose on its own; the pose whose box best covers the middle of the
crop is kept and mapped back to frame pixels. --every N uses every Nth frame
of players.csv (whose frames are already every 2nd video frame).

Output npz: frame, tid (one row per box), kp (N,17,2) frame pixels,
kc (N,17) keypoint confidence. COCO order: 0 nose, 5/6 shoulders,
7/8 elbows, 9/10 wrists, 11/12 hips, 13/14 knees, 15/16 ankles.
"""
import argparse
import time

import cv2
import numpy as np
import pandas as pd
from ultralytics import YOLO

PAD, SIDE, BATCH = 0.25, 256, 64


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("players")
    ap.add_argument("out")
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--length", type=float)
    a = ap.parse_args()

    p = pd.read_csv(a.players)
    p = p[p.sec >= a.start]
    if a.length:
        p = p[p.sec < a.start + a.length]
    frames = np.sort(p.frame.unique())[::a.every]
    p = p[p.frame.isin(frames)]
    model = YOLO("yolo11s-pose.pt")
    cap = cv2.VideoCapture(a.video)
    H, W = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))

    out_f, out_t, out_kp, out_kc = [], [], [], []
    crops, meta = [], []

    def flush():
        if not crops:
            return
        rs = model.predict(crops, imgsz=SIDE, conf=0.15, device="mps", verbose=False)
        for r, (f, tid, x0, y0, sc) in zip(rs, meta):
            kp, kc = np.full((17, 2), np.nan, np.float32), np.zeros(17, np.float32)
            if r.keypoints is not None and len(r.boxes):
                b = r.boxes.xyxy.cpu().numpy()
                cx, cy = SIDE / 2, SIDE / 2
                # the pose whose box contains the crop centre and is biggest
                inside = (b[:, 0] < cx) & (b[:, 2] > cx) & (b[:, 1] < cy) & (b[:, 3] > cy)
                area = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1]) * np.where(inside, 1, 0.1)
                k = int(area.argmax())
                kp = r.keypoints.xy[k].cpu().numpy() / sc + [x0, y0]
                kc = r.keypoints.conf[k].cpu().numpy() if r.keypoints.conf is not None else np.ones(17)
            out_f.append(f)
            out_t.append(tid)
            out_kp.append(kp.astype(np.float32))
            out_kc.append(np.asarray(kc, np.float32))
        crops.clear()
        meta.clear()

    by = {f: g for f, g in p.groupby("frame")}
    vpos, t0 = -10, time.time()
    for i, f in enumerate(frames):
        if f - vpos > 60 or f < vpos:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(f))
            vpos = f - 1
        while vpos < f - 1:
            cap.grab()
            vpos += 1
        ok, im = cap.read()
        vpos += 1
        if not ok:
            break
        for r in by[f].itertuples():
            bw, bh = r.x2 - r.x1, r.y2 - r.y1
            s = max(bw, bh) * (1 + 2 * PAD)
            cx, cy = (r.x1 + r.x2) / 2, (r.y1 + r.y2) / 2
            x0, y0 = int(cx - s / 2), int(cy - s / 2)
            x1, y1 = x0 + int(s), y0 + int(s)
            crop = np.zeros((int(s), int(s), 3), np.uint8)
            sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
            crop[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = im[sy0:sy1, sx0:sx1]
            sc = SIDE / int(s)
            crops.append(cv2.resize(crop, (SIDE, SIDE)))
            meta.append((f, r.tid, x0, y0, sc))
            if len(crops) >= BATCH:
                flush()
        if i % 1500 == 0:
            print(f"{f / 30 / 60:5.1f} min  {len(out_f)} poses  {i / max(1e-6, time.time() - t0):.0f} frames/s", flush=True)
    flush()
    np.savez(a.out, frame=np.array(out_f), tid=np.array(out_t), kp=np.array(out_kp), kc=np.array(out_kc))
    print(f"done: {len(out_f)} poses from {len(frames)} frames in {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
