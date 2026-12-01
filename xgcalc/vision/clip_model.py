#!/usr/bin/env python3
"""Find shot releases from the clip summaries (clip_embed.py), trained on marked releases.

    .venv/bin/python clip_model.py            # train on two periods, test on the third, each way
    .venv/bin/python clip_model.py --game 2026-10-23_vs_TMU --pose [--labels tracker]

--game reads out/<id>/ and its out/<id>/shot_marks.json (default: the 11-13
files in out/). --pose compares the follow crop with and without the body-
movement numbers (pose_features.py), and the pose numbers alone.
--labels tracker uses the tracker's shot times (aligned, good to ~5 s) when a
game has no marks yet: positives within TRACKER_POS_S, hits within
TRACKER_MATCH. Much blurrier than marks, so only a rough first look.

A clip is a positive if its centre is within POS_S of a release marked with
marker/ (out/shot_marks.json). Features: the 512 clip numbers squeezed to
N_PCA by PCA fitted on the training periods, optionally plus the position /
camera features (shot_features.py) at that moment. Proposals are peaks of the
score at least GAP s apart; a proposal is right if a release is within
MATCH s. Reported at a few proposal counts so the precision / recall trade-off
is visible, next to random guesses with the same count.
"""
import json

import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.preprocessing import StandardScaler

POS_S, GAP, MATCH, N_PCA = 0.5, 2.0, 2.0, 64
TRACKER_POS_S, TRACKER_MATCH = 3.0, 5.0
DIR, MARKS, LABELS = "out", "out/shot_marks.json", "marks"
POSFEAT = ["cam_x", "cam_y", "cam_net_dist", "cam_speed", "zoom", "n_us", "n_them", "us_L", "them_L",
           "us_R", "them_R", "near_L", "near_R", "ice", "mapped",
           "cam_speed_max1s", "zoom_d1s", "cam_net_dist_min3s", "cam_speed_mean3s", "near_L_min1s", "near_R_min1s"]


ATTFEAT = ["cam_absx", "cam_y", "cam_net_dist", "cam_speed", "zoom", "att_n", "def_n", "near", "n_us", "n_them",
           "ice", "mapped", "cam_speed_max1s", "zoom_d1s", "cam_net_dist_min3s", "cam_speed_mean3s", "near_min1s",
           "att_n_max1s", "def_n_max1s", "att_n_mean3s", "near_min3s", "att_n_d1s", "zoom_max1s"]
FEATS = "feats"     # --att: end-neutral attacker / defender features (attack_feats.py)


def releases(p):
    if LABELS == "tracker":
        return np.sort(pd.read_csv(f"{DIR}/p{p}_shots.csv").video_s.dropna().values)
    mk = json.load(open(MARKS))["marks"]
    return np.array(sorted(v["release_s"] for v in mk.values() if v["period"] == p and v["status"] == "marked"))


def load(p, views=("clips",)):
    """views: which clip summaries to use, e.g. ("clips",) whole frame,
    ("clipsF",) crop following the skaters, or both side by side."""
    ev = [v for v in views if v != "pose"]
    zs = [np.load(f"{DIR}/period{p}_{v}.npz") for v in (ev or ["clips"])]
    sec = zs[0]["sec"]
    for z in zs[1:]:
        assert np.allclose(z["sec"], sec), "clip times differ between views"
    emb = np.hstack([z["emb"].astype(np.float32) for z in zs]) if ev else np.zeros((len(sec), 0), np.float32)
    if "pose" in views:
        z = np.load(f"{DIR}/period{p}_posef.npz")
        assert np.allclose(z["sec"], sec), "pose grid differs from clip grid"
        emb = (emb, z["feat"])
    try:          # rink positions exist only for a game with a calibrated arena
        cols = ATTFEAT if FEATS == "feats_att" else POSFEAT
        f = pd.read_csv(f"{DIR}/period{p}_{FEATS}.csv")
        pos = pd.merge_asof(pd.DataFrame({"sec": sec}), f[["sec"] + cols].sort_values("sec"),
                            on="sec", direction="nearest", tolerance=0.3)[cols].values
    except FileNotFoundError:
        pos = np.full((len(sec), len(ATTFEAT if FEATS == "feats_att" else POSFEAT)), np.nan)
    rel = releases(p)
    ps = TRACKER_POS_S if LABELS == "tracker" else POS_S
    y = (np.abs(sec[:, None] - rel[None, :]).min(axis=1) <= ps).astype(int) if len(rel) else np.zeros(len(sec), int)
    return sec, emb, pos, y, rel


def peaks(sec, score, n):
    order, picked = np.argsort(-score), []
    for i in order:
        if all(abs(sec[i] - sec[j]) >= GAP for j in picked):
            picked.append(i)
            if len(picked) == n:
                break
    return sec[np.array(picked, int)]


def found(props, rel):
    used = set()
    for t in props:
        m = TRACKER_MATCH if LABELS == "tracker" else MATCH
        d = [(abs(t - r), k) for k, r in enumerate(rel) if k not in used and abs(t - r) <= m]
        if d:
            used.add(min(d)[1])
    return len(used)


def random_found(sec, rel, n, reps=200, rng=np.random.default_rng(0)):
    return np.mean([found(rng.uniform(sec.min(), sec.max(), n), rel) for _ in range(reps)])


def run(train, test, use_pos, kind, views=("clips",)):
    tr = [load(p, views) for p in train]
    sec, emb, pos, y, rel = load(test, views)
    split = lambda e: e if isinstance(e, tuple) else (e, None)
    nv = len([v for v in views if v != "pose"])
    E = np.vstack([split(t[1])[0] for t in tr])
    pca = PCA(N_PCA * nv, random_state=0).fit(E) if nv else None
    def X(e, ps):
        e, pf = split(e)
        parts = [pca.transform(e)] if pca else []
        if pf is not None:
            parts.append(np.nan_to_num(pf, nan=-1))
        if use_pos:
            parts.append(np.nan_to_num(ps, nan=-1))
        return np.hstack(parts)
    Xtr = np.vstack([X(t[1], t[2]) for t in tr])
    ytr = np.concatenate([t[3] for t in tr])
    if kind == "logistic":
        sc = StandardScaler().fit(Xtr)
        m = LogisticRegression(C=0.05, class_weight="balanced", max_iter=3000).fit(sc.transform(Xtr), ytr)
        score = m.predict_proba(sc.transform(X(emb, pos)))[:, 1]
    else:
        m = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
                                           l2_regularization=1.0, class_weight="balanced", random_state=0)
        score = m.fit(Xtr, ytr).predict_proba(X(emb, pos))[:, 1]
    np.save(f"{DIR}/p{test}_clipscore_{'+'.join(views)}_{kind}{'_pos' if use_pos else ''}.npy", score)
    out = []
    for mult in (1.0, 1.5, 2.0):
        n = int(round(mult * len(rel)))
        props = peaks(sec, score, n)
        k = found(props, rel)
        out.append(f"{n:3d} proposals: {k:2d}/{len(rel)} found ({k / len(rel):.0%}), {k / n:.0%} right"
                   f" | random {random_found(sec, rel, n) / len(rel):.0%}")
    return out


NAMES = {("clips",): "whole frame", ("clipsF",): "follow crop", ("clips", "clipsF"): "whole frame + follow crop",
         ("clipsF", "pose"): "follow crop + body movement", ("pose",): "body movement alone"}


def main():
    import sys
    global DIR, MARKS, LABELS, FEATS
    a = sys.argv
    if "--game" in a:
        DIR = f"out/{a[a.index('--game') + 1]}"
        MARKS = f"{DIR}/shot_marks.json"
    if "--att" in a:
        FEATS = "feats_att"
    if "--labels" in a:
        LABELS = a[a.index("--labels") + 1]
    if LABELS == "tracker":
        print(f"(labels: tracker shot times, positives within {TRACKER_POS_S}s, hits within {TRACKER_MATCH}s)")
    if "--pose" in a:
        views_list, pos_opts, kinds = [("clipsF",), ("clipsF", "pose"), ("pose",)], (False,), ("boosted",)
    elif "--follow" in a:
        views_list, pos_opts, kinds = [("clipsF",)], (False, True), ("logistic", "boosted")
    elif "--crop" in a:
        views_list, pos_opts, kinds = [("clips",), ("clipsF",), ("clips", "clipsF")], (False, True), ("logistic", "boosted")
    else:
        views_list, pos_opts, kinds = [("clips",)], (False, True), ("logistic", "boosted")
    for views in views_list:
        for use_pos in pos_opts:
            for kind in kinds:
                tot = {1.5: [0, 0]}
                print(f"== {NAMES[views]}{' + positions' if use_pos else ''}, {kind}")
                for test in (1, 2, 3):
                    train = [p for p in (1, 2, 3) if p != test]
                    for line in run(train, test, use_pos, kind, views):
                        print(f"  P{test}  {line}")


if __name__ == "__main__":
    main()
