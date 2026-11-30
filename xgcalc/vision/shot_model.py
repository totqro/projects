#!/usr/bin/env python3
"""Learn where shots are from tracked periods, and propose shots in others.

    .venv/bin/python shot_model.py --train 1 2 --test 3        # needs out/pN_feats.csv + out/pN_shots.csv
    .venv/bin/python shot_model.py --cv 1                      # one period, 5 contiguous folds

A moment is a positive if a tracked shot (any team, any result) is logged
within LAG_BEFORE seconds after it or LAG_AFTER before it: taps trail the
play, and the tracker-to-video alignment is good to about +-5 s. With --exact
the labels are the release moments marked with marker/ (shots marked "not
visible" are left out), positives are +-1 s around them and a proposal must be
within 2 s of a release. Proposals
are peaks of the predicted score at least GAP seconds apart. A proposal is a
hit if a tracked shot is within MATCH seconds of it; each shot counts once.
"""
import argparse

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

LAG_BEFORE, LAG_AFTER, GAP, MATCH = 6.0, 1.0, 4.0, 7.0
EXACT = False          # --exact: use the release times marked in out/shot_marks.json
TAP_SHIFT = 2.0        # tracker taps trail the release by about this much
DROP = {"frame", "sec", "label"}


def load(p):
    f = pd.read_csv(f"out/period{p}_feats.csv")
    s = pd.read_csv(f"out/p{p}_shots.csv")
    if EXACT:
        import json
        mk = json.load(open("out/shot_marks.json"))["marks"]
        rel = [mk.get(f"{p}-{i}", {}).get("release_s") for i in range(len(s))]
        s = s.assign(video_s=rel).dropna(subset=["video_s"])
    lab = np.zeros(len(f), int)
    for t in s.video_s:
        lab[(f.sec >= t - LAG_BEFORE) & (f.sec <= t + LAG_AFTER)] = 1
    f = f.copy()
    f["label"] = lab
    return f, s


def peaks(sec, score, thr):
    order = np.argsort(-score)
    picked = []
    for i in order:
        if score[i] < thr:
            break
        if all(abs(sec[i] - sec[j]) >= GAP for j in picked):
            picked.append(i)
    return np.array(sorted(picked), int)


def score_props(prop_t, shot_t):
    used, hits = set(), 0
    for t in prop_t:
        d = [(abs(t - s), k) for k, s in enumerate(shot_t) if k not in used and abs(t - s) <= MATCH]
        if d:
            used.add(min(d)[1])
            hits += 1
    return hits, len(prop_t), len(used), len(shot_t)


def usable(df, cols):
    """Columns with at least two distinct values in the training rows."""
    return [c for c in cols if df[c].nunique(dropna=True) >= 2]


def model():
    return HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,
                                          l2_regularization=1.0, class_weight="balanced", random_state=0)


def report(name, sec, score, shots):
    print(f"{name}:")
    for thr in (0.5, 0.6, 0.7, 0.8, 0.9):
        idx = peaks(sec, score, thr)
        h, n, found, total = score_props(sec[idx] + TAP_SHIFT, shots)
        print(f"  threshold {thr:.1f}: {n:3d} proposals, {h:3d} right ({h / max(n, 1):.0%}), "
              f"found {found}/{total} of your shots ({found / max(total, 1):.0%})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", nargs="*", type=int, default=[])
    ap.add_argument("--test", type=int)
    ap.add_argument("--cv", type=int)
    ap.add_argument("--exact", action="store_true", help="labels = your marked release times")
    a = ap.parse_args()
    global EXACT, LAG_BEFORE, LAG_AFTER, GAP, MATCH, TAP_SHIFT
    if a.exact:
        EXACT, LAG_BEFORE, LAG_AFTER, GAP, MATCH, TAP_SHIFT = True, 1.0, 1.0, 2.0, 2.0, 0.0
    if a.cv:
        f, s = load(a.cv)
        X = f[usable(f, [c for c in f.columns if c not in DROP])].values
        fold = np.minimum((np.arange(len(f)) * 5) // len(f), 4)
        score = np.zeros(len(f))
        for k in range(5):
            m = model().fit(X[fold != k], f.label.values[fold != k])
            score[fold == k] = m.predict_proba(X[fold == k])[:, 1]
        report(f"period {a.cv}, 5-fold by time", f.sec.values, score, s.video_s.values)
        np.save(f"out/p{a.cv}_cvscore.npy", score)
    if a.test:
        tr = [load(p)[0] for p in a.train]
        T = pd.concat(tr)
        f, s = load(a.test)
        cols = usable(T, [c for c in T.columns if c not in DROP])
        m = model().fit(T[cols].values, T.label.values)
        score = m.predict_proba(f[cols].values)[:, 1]
        report(f"trained on {a.train}, tested on {a.test}", f.sec.values, score, s.video_s.values)
        np.save(f"out/p{a.test}_score.npy", score)


if __name__ == "__main__":
    main()
