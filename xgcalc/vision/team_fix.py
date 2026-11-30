#!/usr/bin/env python3
"""Re-check every segment's team (us / them / ref) with the look-alike embeddings.

    .venv/bin/python team_fix.py out/<id>/periodN_players.csv out/<id>/reid_emb_pN.npz \
        out/<id>/periodN_players_fixed.csv [--sheet out/<id>/teamfix_pN.jpg --crops out/<id>/reid_pN.npz]

assign_teams.py gives a team per tracker id from torso colour. On the broadcast
that mixes: refs' stripes read as one of the teams (median 0 refs a frame),
and an id revived on another player keeps the first player's team. Here the
labels are re-learned per segment (id_propagate.py's pieces) from what the
players look like:

1. A logistic model on segment embeddings (reid_train.py), trained on the
   colour labels themselves, scored out-of-fold (5 folds by time block, so a
   segment is never judged by a model that saw its neighbours).
2. A segment is relabelled when the model gives another team at least FLIP
   probability. Segments without an embedding (boxes too small) keep theirs.

The colour labels are noisy but mostly right, so the model learns the right
looks and outvotes the minority that is wrong. Checks printed: how many
segments flip, which way, refs per frame and us/them per frame before/after.
--sheet draws sample crops of each kind of flip, to look at.
"""
import argparse

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from id_propagate import segments

FLIP = 0.8
FOLDS = 5
TEAMS = ["us", "them", "ref"]


def colour_teams(d, feat, us, ref_sat):
    """assign_teams.py's colour rule, applied per segment instead of per tracker id."""
    f = d[["frame", "tid", "seg"]].merge(feat, on=["frame", "tid"])
    t = f.groupby("seg")[["white", "dark", "colour", "sat"]].median()
    light, dark = ("them", "us") if us == "dark" else ("us", "them")
    t["team"] = "ref"
    t.loc[t.white >= 0.2, "team"] = light
    t.loc[t.dark >= 0.55, "team"] = dark
    t.loc[(t.colour >= 0.15) & (t.white < 0.35), "team"] = dark
    if ref_sat is not None:
        t.loc[(t.team == dark) & (t.sat < ref_sat), "team"] = "ref"
    return t.team


def per_frame(d):
    c = d.groupby(["frame", "team"]).size().unstack(fill_value=0).reindex(columns=TEAMS, fill_value=0)
    return {t: (c[t].median(), c[t].quantile(.9)) for t in TEAMS}


def sheet(path, crops, segs_by_kind, n=10):
    import cv2
    z = np.load(crops, allow_pickle=True)
    idx = pd.Series(np.arange(len(z["seg"]))).groupby(z["seg"]).first()
    rows = []
    for kind, segs in segs_by_kind.items():
        segs = [g for g in segs if g in idx.index][:n]
        if not segs:
            continue
        ims = [z["img"][idx[g]] for g in segs] + [np.zeros_like(z["img"][0])] * (n - len(segs))
        row = np.hstack(ims)
        bar = np.zeros((18, row.shape[1], 3), np.uint8)
        cv2.putText(bar, kind, (3, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
        rows.append(np.vstack([bar, row]))
    if rows:
        cv2.imwrite(path, cv2.resize(np.vstack(rows), None, fx=1.5, fy=1.5))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("players")
    ap.add_argument("emb")
    ap.add_argument("out")
    ap.add_argument("--flip", type=float, default=FLIP)
    ap.add_argument("--sheet")
    ap.add_argument("--crops")
    ap.add_argument("--feat", help="periodN_feat.csv: decide colour per segment first (assign_teams rule)")
    ap.add_argument("--us", default="dark", help="UofT's jersey: dark or light (as the game's us_jersey)")
    ap.add_argument("--ref-sat", type=float)
    a = ap.parse_args()
    raw = pd.read_csv(a.players)
    d, s = segments(raw)
    d["team_tid"] = d.team
    if a.feat:
        ct = colour_teams(d, pd.read_csv(a.feat), a.us, a.ref_sat)
        changed = s.index.isin(ct.index) & (ct.reindex(s.index).values != s.team.values)
        print(f"colour per segment: {changed.sum()} of {len(s)} segments change team "
              f"({s.n[changed].sum()} boxes) against the per-tracker-id colour")
        s.loc[ct.index.intersection(s.index), "team"] = ct.reindex(s.index).dropna()
        d["team"] = d.seg.map(s.team).fillna(d.team)
    z = np.load(a.emb)
    has = pd.Series(np.arange(len(z["seg"])), index=z["seg"])
    s = s[s.index.isin(has.index) & s.team.isin(TEAMS)]
    X = z["emb"][has[s.index].values]
    y = np.array([TEAMS.index(t) for t in s.team])
    block = (s.s0.rank(pct=True) * FOLDS).clip(upper=FOLDS - 1e-9).astype(int).values
    P = np.zeros((len(s), len(TEAMS)))
    for k in range(FOLDS):
        tr, te = block != k, block == k
        m = LogisticRegression(C=1.0, max_iter=2000, class_weight="balanced").fit(X[tr], y[tr])
        P[np.ix_(te, m.classes_)] = m.predict_proba(X[te])
    best = P.argmax(1)
    flip = (best != y) & (P.max(1) >= a.flip)
    new = s.team.copy()
    new[flip] = [TEAMS[i] for i in best[flip]]
    print(f"{len(s)} segments with embeddings; out-of-fold agreement with colour {np.mean(best == y):.0%}; "
          f"{flip.sum()} relabelled (p >= {a.flip}):")
    kinds = {}
    for (o, n_), g in pd.DataFrame({"old": s.team[flip], "new": new[flip]}).groupby(["old", "new"]):
        print(f"  {o} -> {n_}: {len(g)} segments ({s.loc[g.index].n.sum()} boxes)")
        kinds[f"{o} -> {n_}"] = list(g.index)
    seg_team = new.to_dict()
    d["team"] = [seg_team.get(g, t) for g, t in zip(d.seg, d.team)]
    for label, col in (("assign_teams (per id)", "team_tid"), ("after", "team")):
        pf = per_frame(d.assign(team=d[col]))
        print(f"  per frame {label}: " + ", ".join(f"{t} median {m:.0f} p90 {q:.0f}" for t, (m, q) in pf.items()))
    out = d.sort_values(["frame", "tid"])[raw.columns]
    out.to_csv(a.out, index=False)
    if a.sheet and a.crops:
        # a few unchanged ones of each team too, for comparison
        for t in TEAMS:
            kinds[f"kept {t}"] = list(s.index[(~flip) & (s.team == t)][::97])
        sheet(a.sheet, a.crops, kinds)


if __name__ == "__main__":
    main()
