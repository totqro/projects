#!/usr/bin/env python3
"""Cut small player images for the look-alike (re-ID) model, a few per track segment.

    .venv/bin/python reid_crops.py VIDEO out/<id>/periodN_players.csv out/<id>/reid_pN.npz \
        [--per-seg 8] [--t0 S --t1 S]

Segments are the same as id_propagate.py's (tracker ids split at gaps), so the
segment numbers line up. Per segment up to PER_SEG boxes spread over its
length, skaters and refs (their colour labels are what team_fix.py checks), boxes at least MIN_H px tall. Each crop is the
box with a little margin, resized to H x W. Saved: img (N,H,W,3 uint8, BGR),
seg, frame, sec, team.
"""
import argparse
import time
from collections import defaultdict

import cv2
import numpy as np
import pandas as pd

from id_propagate import segments

H, W = 128, 64
PER_SEG = 8
MIN_H = 60


def pick(d, per_seg):
    d = d[d.team.isin(["us", "them", "ref"]) & (d.h >= MIN_H)]
    out = []
    for _, g in d.groupby("seg"):
        if len(g) <= per_seg:
            out.append(g)
        else:
            out.append(g.iloc[np.linspace(0, len(g) - 1, per_seg).round().astype(int)])
    return pd.concat(out)


def cut(im, r, size=(W, H)):
    pw, ph = 0.08 * (r.x2 - r.x1), 0.04 * (r.y2 - r.y1)
    x0, x1 = int(max(0, r.x1 - pw)), int(min(im.shape[1], r.x2 + pw))
    y0, y1 = int(max(0, r.y1 - ph)), int(min(im.shape[0], r.y2 + ph))
    c = im[y0:y1, x0:x1]
    return None if c.size == 0 else cv2.resize(c, size, interpolation=cv2.INTER_AREA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("players")
    ap.add_argument("out")
    ap.add_argument("--per-seg", type=int, default=PER_SEG)
    ap.add_argument("--t0", type=float, default=0)
    ap.add_argument("--t1", type=float, default=1e9)
    ap.add_argument("--size", default=f"{H}x{W}", help="crop height x width, e.g. 160x80")
    a = ap.parse_args()
    h, w = (int(v) for v in a.size.split("x"))
    size = (w, h)
    pl = pd.read_csv(a.players)
    pl = pl[(pl.sec >= a.t0) & (pl.sec <= a.t1)]
    d, _ = segments(pl)
    sel = pick(d, a.per_seg)
    by = defaultdict(list)
    for r in sel.itertuples():
        by[int(r.frame)].append(r)
    print(f"{len(sel)} crops from {sel.seg.nunique()} segments over {len(by)} frames", flush=True)

    cap = cv2.VideoCapture(a.video)
    imgs, meta, pos, t = [], [], -1, time.time()
    for k, f in enumerate(sorted(by)):
        if f - pos > 90 or f <= pos:
            cap.set(cv2.CAP_PROP_POS_FRAMES, f)
            pos = f - 1
        while pos < f - 1:
            cap.grab()
            pos += 1
        ok, im = cap.read()
        pos += 1
        if not ok:
            break
        for r in by[f]:
            c = cut(im, r, size)
            if c is not None:
                imgs.append(c)
                meta.append((r.seg, r.frame, r.sec, r.team))
        if k % 5000 == 0:
            print(f"  {k}/{len(by)} frames, {time.time() - t:.0f}s", flush=True)
    m = pd.DataFrame(meta, columns=["seg", "frame", "sec", "team"])
    np.savez(a.out, img=np.stack(imgs), seg=m.seg.to_numpy(np.int64), frame=m.frame.to_numpy(np.int64), sec=m.sec.to_numpy(np.float64),
             team=np.asarray(m.team.tolist(), dtype="U4"))
    print(f"saved {len(imgs)} crops in {time.time() - t:.0f}s", flush=True)


if __name__ == "__main__":
    main()
