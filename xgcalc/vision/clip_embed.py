#!/usr/bin/env python3
"""Summarise every half second of a period with a pretrained video model.

    .venv/bin/python clip_embed.py VIDEO out/periodN_clips.npz [--every 0.5]

Each sample is a 0.8-second clip (8 frames, every 3rd frame, centred on the
moment), shrunk to 112 x 200 (optionally after cropping, e.g. --crop
384,256,512,288 for the middle of the picture, where the camera keeps the
play: players come out 2.5x bigger; or --follow out/periodN_players.csv to
centre the crop on the skaters instead, since in wide end-zone views the play
is near the net, not mid-picture), run through R3D-18 pretrained on
Kinetics-400 human actions. The 512 numbers before its final layer describe
the motion in the clip; a small classifier on top (clip_model.py) learns which
of them look like a shot. Output: sec (clip centres), emb (N x 512).
"""
import argparse
import time

import cv2
import numpy as np
import torch
from torchvision.models.video import R3D_18_Weights, r3d_18

T, STRIDE, H, W, BATCH = 8, 3, 112, 200, 32


CW, CH = 512, 288          # follow-crop size: 2.5x magnification at 112 x 200


def follow_centres(players):
    """Frame -> (x, y) the crop is centred on: the middle of the skaters on the
    ice (players bunch around the puck), smoothed over about a second."""
    import pandas as pd
    p = pd.read_csv(players)
    p = p[p.team != "ref"]
    p["cy"] = (p.y1 + p.y2) / 2
    # weight toward the densest bunch: median, not mean, of skater positions
    c = p.groupby("frame").agg(x=("fx", "median"), y=("cy", "median"))
    full = c.reindex(range(int(c.index.max()) + 1))
    sm = full.rolling(31, center=True, min_periods=1).median().ffill().bfill()
    return {int(f): (float(x), float(y)) for f, (x, y) in zip(sm.index, sm.values)}


def follow_box(centre, f, fw, fh):
    x, y = centre.get(f, (fw / 2, fh / 2))
    x0 = int(min(max(x - CW / 2, 0), fw - CW))
    y0 = int(min(max(y - CH / 2, 0), fh - CH))
    return x0, y0, CW, CH


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("out")
    ap.add_argument("--every", type=float, default=0.5)
    ap.add_argument("--crop", help="x,y,w,h in source pixels; default is the whole frame")
    ap.add_argument("--follow", help="out/periodN_players.csv: centre a CW x CH crop on the skaters")
    a = ap.parse_args()
    crop = tuple(int(v) for v in a.crop.split(",")) if a.crop else None
    centre = follow_centres(a.follow) if a.follow else None
    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    w = R3D_18_Weights.KINETICS400_V1
    model = r3d_18(weights=w)
    model.fc = torch.nn.Identity()
    model.eval().to(dev)
    mean = torch.tensor([0.43216, 0.394666, 0.37645], device=dev).view(1, 3, 1, 1, 1)
    std = torch.tensor([0.22803, 0.22145, 0.216989], device=dev).view(1, 3, 1, 1, 1)

    cap = cv2.VideoCapture(a.video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    every = max(STRIDE, int(round(a.every * fps / STRIDE)) * STRIDE)   # centres on kept frames
    half = T * STRIDE // 2                      # frames either side of the centre
    buf, centres, embs, batch, bsec = {}, [], [], [], []
    i, t0 = 0, time.time()

    def flush():
        if not batch:
            return
        x = torch.from_numpy(np.stack(batch)).to(dev).float().div_(255)   # B T H W C
        x = x.permute(0, 4, 1, 2, 3)                                        # B C T H W
        with torch.no_grad():
            e = model((x - mean) / std).cpu().numpy()
        embs.append(e.astype(np.float16))
        centres.extend(bsec)
        batch.clear()
        bsec.clear()

    while True:
        ok = cap.grab()
        if not ok:
            break
        if i % STRIDE == 0:
            ok, fr = cap.retrieve()
            if ok:
                if centre is not None:
                    x, y, cw, ch = follow_box(centre, i, fr.shape[1], fr.shape[0])
                    fr = fr[y:y + ch, x:x + cw]
                elif crop:
                    x, y, cw, ch = crop
                    fr = fr[y:y + ch, x:x + cw]
                buf[i] = cv2.cvtColor(cv2.resize(fr, (W, H), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        c = i - half + STRIDE                           # centre whose clip just completed
        if c >= half and c % every == 0 and i % STRIDE == 0:
            idx = [c - half + k * STRIDE for k in range(T)]       # last one is frame i
            if all(j in buf for j in idx):
                batch.append(np.stack([buf[j] for j in idx]))
                bsec.append(c / fps)
                if len(batch) == BATCH:
                    flush()
        old = i - 2 * half - STRIDE
        if old in buf:
            del buf[old]
        i += 1
        if i % (fps * 120) == 0:
            print(f"{i / fps / 60:5.1f} min  {i / (time.time() - t0):.0f} frames/s", flush=True)
    flush()
    np.savez(a.out, sec=np.array(centres), emb=np.concatenate(embs))
    print(f"{len(centres)} clips in {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
