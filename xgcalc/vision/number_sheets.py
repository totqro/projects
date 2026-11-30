#!/usr/bin/env python3
"""Contact sheets of players' backs, to judge whether jersey numbers are readable.

    .venv/bin/python number_sheets.py VIDEO out/periodN_players.csv out/periodN_pose.npz out/<id>/numbers_pN [--per 100]

From the pose keypoints, a back view is a box whose shoulders and hips are
clear but whose face is not (nose confidence low). For each track the
biggest such view is cut from shoulders to hips (padded), enlarged 3x, and
the largest PER per team are laid out 10 across, labelled with the period
second and track. Writes <prefix>_us.jpg, <prefix>_them.jpg and
<prefix>.csv (one row per crop: sec, frame, tid, team, body_px).
"""
import argparse

import cv2
import numpy as np
import pandas as pd

UP, CELL = 3, (120, 150)        # enlargement; cell width, height on the sheet


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("players")
    ap.add_argument("pose")
    ap.add_argument("prefix")
    ap.add_argument("--per", type=int, default=100)
    a = ap.parse_args()

    z = np.load(a.pose)
    kp, kc = z["kp"], z["kc"]
    back = (kc[:, 0] < 0.3) & (kc[:, [5, 6, 11, 12]].min(axis=1) > 0.6)
    sh, hip = (kp[:, 5] + kp[:, 6]) / 2, (kp[:, 11] + kp[:, 12]) / 2
    torso = np.linalg.norm(sh - hip, axis=1)
    d = pd.DataFrame({"frame": z["frame"], "tid": z["tid"], "torso": torso, "i": np.arange(len(torso))})[back]
    p = pd.read_csv(a.players)[["frame", "tid", "sec", "team"]]
    d = d.merge(p, on=["frame", "tid"])
    d = d[d.team.isin(["us", "them"])]
    d = d.loc[d.groupby("tid").torso.idxmax()]
    cap = cv2.VideoCapture(a.video)
    rows = []
    for team in ("us", "them"):
        pick = d[d.team == team].nlargest(a.per, "torso").sort_values("frame")
        cells = []
        for r in pick.itertuples():
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(r.frame))
            ok, im = cap.read()
            if not ok:
                continue
            k = kp[r.i]
            xs = k[[5, 6, 11, 12], 0]
            ys = k[[5, 6, 11, 12], 1]
            w = max(xs.max() - xs.min(), 0.6 * r.torso)
            x0, x1 = int(xs.mean() - 0.75 * w), int(xs.mean() + 0.75 * w)
            y0, y1 = int(ys.min() - 0.15 * r.torso), int(ys.max() + 0.1 * r.torso)
            c = im[max(0, y0):max(1, y1), max(0, x0):max(1, x1)]
            if c.size == 0:
                continue
            c = cv2.resize(c, None, fx=UP, fy=UP, interpolation=cv2.INTER_CUBIC)
            s = min(CELL[0] / c.shape[1], (CELL[1] - 16) / c.shape[0])
            c = cv2.resize(c, (max(1, int(c.shape[1] * s)), max(1, int(c.shape[0] * s))))
            cell = np.zeros((CELL[1], CELL[0], 3), np.uint8)
            cell[:c.shape[0], :c.shape[1]] = c
            cv2.putText(cell, f"{r.sec:.0f}s #{r.tid}", (2, CELL[1] - 4), 0, 0.38, (255, 255, 255), 1)
            cells.append(cell)
            rows.append((round(r.sec, 2), r.frame, r.tid, team, round(r.torso, 1)))
        if not cells:
            continue
        while len(cells) % 10:
            cells.append(np.zeros_like(cells[0]))
        sheet = cv2.vconcat([cv2.hconcat(cells[i:i + 10]) for i in range(0, len(cells), 10)])
        cv2.imwrite(f"{a.prefix}_{team}.jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 90])
    pd.DataFrame(rows, columns=["sec", "frame", "tid", "team", "torso_px"]).to_csv(f"{a.prefix}.csv", index=False)
    print(f"{len(rows)} back views; torso height median {np.median([r[4] for r in rows]) if rows else 0:.0f} px")


if __name__ == "__main__":
    main()
