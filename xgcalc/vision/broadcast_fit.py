"""Calibrate a broadcast's main camera: one position, plus pan / tilt / roll / zoom per marked frame.

    FRAME_W=1920 FRAME_H=1080 [CAP=50|25|12] [FIT_K1=0|1] [FIT_END=0|1] \
        .venv/bin/python broadcast_fit.py arenas/ARENA.json out/<id>/period1_det.csv

Fits to what is painted and built, not to hand marks alone: the blue lines,
the red centre line and the neutral-zone dots (the broadcast's paint is very
washed out, so the colour thresholds are low), and the top edge of the white
boards (BOARD_H ft up; they merge with the ice in the picture). Each anchor's
"trust" marks (by index into its img / rink lists) pull too. Run with CAP
50, then 25, then 12, so it starts wide and ends tight. FIT_K1 fits a lens
bend and FIT_END an end-zone stretch; on Varsity's OUA broadcast neither was
needed (k1 ~0, end 0.96, kept at 1). The marked frames are read from FRAMES
(default arenas/<arena>_frames/f<frame>_raw.png; cut them from anchor_video).
broadcast_track.py uses this module's evidence and projection per frame."""
import os, sys, json, itertools, cv2, numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import camera, rink
from scipy.ndimage import map_coordinates
from scipy.optimize import least_squares
SP = os.environ.get("FRAMES", os.path.join(os.path.dirname(os.path.abspath(__file__)), "arenas", "varsity_oua_frames"))
CAP = float(os.environ.get("CAP", "15"))

def evidence(im, boxes=()):
    hsv = cv2.cvtColor(cv2.GaussianBlur(im, (5, 5), 0), cv2.COLOR_BGR2HSV); h, s, v = cv2.split(hsv)
    ice = ((s < 45) & (v > 165)).astype(np.uint8)
    ice = cv2.morphologyEx(ice, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    ice = cv2.morphologyEx(ice, cv2.MORPH_OPEN, np.ones((15, 15), np.uint8))
    inner = cv2.erode(ice, np.ones((9, 9), np.uint8)).astype(bool)
    def thin(m):
        n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), 8)
        ok = np.zeros(n, bool); ok[1:] = st[1:, 4] >= 30
        return ok[lab]
    blue = thin((h > 95) & (h < 135) & (s >= 7) & (s < 60) & (v > 150) & inner)
    red = thin(((h < 12) | (h > 160)) & (s >= 5) & (s < 60) & (v > 150) & inner)
    for x1, y1, x2, y2 in boxes:
        blue[max(0, y1):y2, max(0, x1):x2] = False; red[max(0, y1):y2, max(0, x1):x2] = False
    # board base: top edge of the biggest ice region, per column
    n, lab, st, _ = cv2.connectedComponentsWithStats(ice, 8)
    big = lab == (1 + np.argmax(st[1:, 4])) if n > 1 else ice.astype(bool)
    edge = np.zeros_like(big)
    cols = np.where(big.any(0))[0]
    top = np.argmax(big[:, cols], 0)
    edge[top, cols] = True
    edge[:130] = False                      # scorebug
    dts = [cv2.distanceTransform((~m).astype(np.uint8), cv2.DIST_L2, 3) for m in (blue, red, edge)]   # capped when sampled
    return dts, (blue, red, edge)

ys = np.linspace(-42, 42, 60)
BLUE = np.vstack([np.c_[np.full_like(ys, x), ys] for x in (-25, 25)])
a_ = np.linspace(0, 2 * np.pi, 10, endpoint=False)
RED = np.vstack([np.c_[np.zeros_like(ys), ys]] + [np.c_[cx + 1 * np.cos(a_), cy + 1 * np.sin(a_)] for cx in (-20, 20) for cy in (-22, 22)])
bd = rink.polylines()[0][1]
t = np.linspace(0, 1, 400); seg = np.r_[0, np.cumsum(np.hypot(*np.diff(bd, axis=0).T))]
BOARDS = np.c_[np.interp(t * seg[-1], seg, bd[:, 0]), np.interp(t * seg[-1], seg, bd[:, 1])]
BOARDS = BOARDS[BOARDS[:, 1] > -25]              # near boards hide behind the glass
BOARDS = np.c_[BOARDS, np.full(len(BOARDS), float(os.environ.get("BOARD_H", "3.5")))]   # the white boards merge with the ice: their top is the edge

def sample(dt, xy):
    ok = np.isfinite(xy).all(1) & (xy[:, 0] >= 0) & (xy[:, 0] < dt.shape[1] - 1) & (xy[:, 1] >= 0) & (xy[:, 1] < dt.shape[0] - 1)
    v = np.full(len(xy), CAP); v[ok] = np.minimum(map_coordinates(dt, [xy[ok, 1], xy[ok, 0]], order=1), CAP)
    return v, ok

MARK_W = float(os.environ.get("MARK_W", "1.0"))
FIT_K1 = os.environ.get("FIT_K1", "1") == "1"
FIT_END = os.environ.get("FIT_END", "0") == "1"
K1 = [0.0]      # lens bend, shared by all frames: r_image -> r (1 + k1 r^2), r in half-widths


END = [1.0]     # end-zone stretch: |x| > 25 maps to 25 + (|x| - 25) * END (a longer or shorter rink)


def stretch(pts):
    pts = np.array(pts, float)
    ax = np.abs(pts[:, 0])
    pts[:, 0] = np.where(ax > 25, np.sign(pts[:, 0]) * (25 + (ax - 25) * END[0]), pts[:, 0])
    return pts


def project(pts, pos, pan, tilt, roll, f, k1=None):
    xy = camera.project(stretch(pts), pos, pan, tilt, roll, f)
    k1 = K1[0] if k1 is None else k1
    if k1:
        c = np.array([camera.W / 2, camera.H / 2])
        u = (xy - c) / (camera.W / 2)
        xy = c + u * (1 + k1 * (u ** 2).sum(1))[:, None] * (camera.W / 2)
    return xy
MARKS = []      # per frame: (rink Nx2, img Nx2) trusted marks


def frame_res(dts, pos, p, wb=1.0, k=None):
    f = np.exp(p[3]); out = []
    if k is not None and len(MARKS[k][0]):
        out.append(MARK_W * (project(MARKS[k][0], pos, *p[:3], f) - MARKS[k][1]).ravel())
    for pts, dt, w in ((BLUE, dts[0], 1.0), (RED, dts[1], 0.7), (BOARDS, dts[2], wb)):
        xy = project(pts, pos, *p[:3], f)
        # behind the camera -> cap
        v, ok = sample(dt, xy)
        out.append(w * v)
    return np.concatenate(out)

def visible_cost(dts, pos, p, k=None):
    f = np.exp(p[3]); tot, nvis = 0.0, 0
    if k is not None and len(MARKS[k][0]):
        tot += MARK_W * np.abs(project(MARKS[k][0], pos, *p[:3], f) - MARKS[k][1]).sum()
    for pts, dt in ((BLUE, dts[0]), (RED, dts[1]), (BOARDS, dts[2])):
        v, ok = sample(dt, project(pts, pos, *p[:3], f))
        tot += v[ok].sum() + CAP * (~ok).sum(); nvis += ok.sum()
    return tot, nvis

if __name__ == "__main__":
    arena_path, det = sys.argv[1], sys.argv[2]
    a = json.load(open(arena_path)); d = pd.read_csv(det)
    E = []
    for an in a["anchors"]:
        im = cv2.imread(f"{SP}/f{an['frame']}_raw.png")
        b = d[d.frame == an["frame"]][["x1", "y1", "x2", "y2"]].astype(int).values
        E.append(evidence(im, b)[0])
    for an in a["anchors"]:
        t = an.get("trust", [])
        MARKS.append((np.array(an["rink"], float)[t].reshape(-1, 2), np.array(an["img"], float)[t].reshape(-1, 2)))
    pos = np.array(a["camera"]["pos"], float)
    P = [np.array(an["camera"], float) for an in a["anchors"]]
    # coarse search per frame around its start (pan +-0.5, tilt +-0.15, zoom x0.7-1.4)
    for k in range(len(P)):
        best = (visible_cost(E[k], pos, P[k], k)[0], P[k])
        for dp, dtl, dz in itertools.product(np.linspace(-0.5, 0.5, 21), np.linspace(-0.15, 0.15, 7), np.log([0.7, 0.85, 1, 1.2, 1.4])):
            q = P[k] + [dp, dtl, 0, dz]
            c = visible_cost(E[k], pos, q, k)[0]
            if c < best[0]:
                best = (c, q)
        P[k] = best[1]
        print("frame", a["anchors"][k]["frame"], "coarse start", np.round(P[k], 3))
    K1[0] = a["camera"].get("k1", 0.0)
    nk = 1 if FIT_K1 else 0
    ne = 1 if FIT_END else 0
    END[0] = a["camera"].get("end", 1.0)
    def res(x):
        if nk:
            K1[0] = x[3 + 4 * len(P)]
        if ne:
            END[0] = x[3 + 4 * len(P) + nk]
        return np.concatenate([frame_res(E[k], x[:3], x[3 + 4 * k: 7 + 4 * k], k=k) for k in range(len(P))])
    x0 = np.r_[pos, np.ravel(P), [K1[0]] * nk, [END[0]] * ne]
    s = least_squares(res, x0, diff_step=1e-4, loss="soft_l1", f_scale=5.0, max_nfev=800)
    res(s.x)
    print("k1", round(K1[0], 4), "end stretch", round(END[0], 3), "pos", np.round(s.x[:3], 2), "cost", round(float((res(x0) ** 2).sum()), 0), "->", round(float((res(s.x) ** 2).sum()), 0))
    for k, an in enumerate(a["anchors"]):
        p = s.x[3 + 4 * k: 7 + 4 * k]
        for name, pts, dt in (("blue", BLUE, E[k][0]), ("red", RED, E[k][1]), ("boards", BOARDS, E[k][2])):
            v, ok = sample(dt, project(pts, s.x[:3], *p[:3], np.exp(p[3])))
            print(f"  {an['frame']} {name}: {ok.sum()} visible, median {np.median(v[ok]) if ok.any() else float('nan'):.1f}px")
        an["camera"] = [round(float(v), 6) for v in p]
    a["camera"]["pos"] = [round(float(v), 4) for v in s.x[:3]]
    a["camera"]["k1"] = round(float(K1[0]), 5)
    a["camera"]["end"] = round(float(END[0]), 4)
    for k, an in enumerate(a["anchors"]):
        r = np.array(an["rink"], float); p = an["camera"]
        e = np.hypot(*(project(r, s.x[:3], *p[:3], np.exp(p[3])) - np.array(an["img"], float)).T)
        print(f"  {an['frame']} marks px: " + " ".join(f"{'*' if i in an.get('trust', []) else ''}{v:.0f}" for i, v in enumerate(e)))
    json.dump(a, open(arena_path, "w"), indent=1)
