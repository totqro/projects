#!/usr/bin/env python3
"""Fit one fixed camera position to an arena's hand-marked frames.

    .venv/bin/python calibrate_camera.py arenas/ARENA.json

Writes "camera": {"pos": [x, y, z]} (rink feet) into the arena file, and
each marked frame's pan / tilt / roll / log zoom as its "camera", and prints
the fit per marked point. rink_map.py uses those camera maps (not the
hand-marked points directly) so every map it builds is one a real camera
could produce. The rest of the pipeline then only has to
find pan, tilt, roll and zoom per frame.
"""
import json
import sys

import numpy as np
from scipy.optimize import least_squares

import camera


def fit(anchors, pos0=(0, -75, 30)):
    def res(p):
        out = []
        for a, (pan, tilt, roll, lf) in zip(anchors, p[3:].reshape(-1, 4)):
            out.append((camera.project(np.array(a["rink"], float), p[:3], pan, tilt, roll, np.exp(lf))
                        - np.array(a["img"], float)).ravel())
        return np.concatenate(out)
    best = None
    for pans in ([0.2, -0.7, 0.6], [0, 0.6, -0.6]):
        p = np.r_[pos0, np.ravel([[pans[i % 3], 0.4, 0, np.log(1100)] for i in range(len(anchors))])]
        s = least_squares(res, p, loss="soft_l1")
        if best is None or s.cost < best.cost:
            best = s
    return best.x, np.hypot(*res(best.x).reshape(-1, 2).T)


def main(path):
    arena = json.load(open(path))
    x, err = fit(arena["anchors"])
    arena["camera"] = {"pos": [round(v, 4) for v in x[:3]],
                       "fit_px_rms": round(float(np.sqrt((err ** 2).mean())), 1)}
    for an, p in zip(arena["anchors"], x[3:].reshape(-1, 4)):
        an["camera"] = [round(float(v), 6) for v in p]       # pan, tilt, roll, log f
    json.dump(arena, open(path, "w"), indent=1)
    print("camera at", arena["camera"]["pos"], "ft; residual px", np.round(err, 1).tolist())


if __name__ == "__main__":
    main(sys.argv[1])
