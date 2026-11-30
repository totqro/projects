#!/usr/bin/env python3
"""UofT time on ice from the video: who is on, every second, from the names seen.

    .venv/bin/python line_toi.py out/<id>/ids3h_pN.csv BACKUP.json out/<id>/toi_lines_pN.csv \
        [--changes out/<id>/pN_changes.csv] [--onice out/<id>/onice_pN.csv]

The camera shows part of the ice and the bench not at all, so time seen is not
time on ice. Instead each second gets a set of 3 forwards and 2 D (two
separate chains, forwards from the lines' forwards, D from their D), chosen
with Viterbi:

- seen: a number named in that second (id_assign.py, by read or look-alike)
  adds G_READ / G_LOOK to every set holding it. Not seeing a player says
  nothing (off camera).
- change: moving from one set to another costs C0 + C1 per player swapped, so
  sets last a shift unless the names say otherwise.
- lines: a set that is one of the game's lines (setup.lines in the backup)
  gets LINE_B a second, since that is what the coach sends out most.

With --clock-dir only game-clock time counts (TOI as on a scoresheet): each
second is weighted by how much of it the clock ran, from the tracker's
run/pause taps. Scores then cover running seconds only.

With --changes the result is scored against the shift log: share of seconds
each group is exactly right, per player on/off accuracy, and TOI per player
(correlation and mean error). --tune searches the weights on the given
periods, leaving each out in turn (no period is scored with weights fit on it).
"""
import argparse
import ast
import itertools
import json

import numpy as np
import pandas as pd

G_READ, G_LOOK = 2.0, 0.5
C0, C1 = 6.0, 0.5
LINE_B = 0.3


def lines_of(backup):
    L = json.load(open(backup))["setup"]["lines"]
    L = ast.literal_eval(L) if isinstance(L, str) else L
    fl = [frozenset(v) for k, v in L.items() if k.startswith("f") and v]
    dl = [frozenset(v) for k, v in L.items() if k.startswith("d") and v]
    return fl, dl


def seen_table(ids, t0, t1):
    """seconds x number -> best source weight class (2 read, 1 look)."""
    u = ids[(ids.team == "us") & ids.number.notna() & (ids.number != "")].copy()
    u["t"] = u.sec.astype(int)
    u["w"] = np.where(u.source == "read", 2, 1)
    return u[(u.t >= t0) & (u.t < t1)].groupby(["t", "number"]).w.max()


def viterbi(players, size, lines, seen, t0, t1, g_read, g_look, c0, c1, line_b):
    states = [frozenset(c) for c in itertools.combinations(sorted(players), size)]
    S = len(states)
    M = np.array([[n in s for n in sorted(players)] for s in states], float)   # S x P
    idx = {n: i for i, n in enumerate(sorted(players))}
    swaps = size - M @ M.T                                                         # players differing
    trans = -(c0 * (swaps > 0) + c1 * swaps)
    prior = np.array([line_b if s in lines else 0.0 for s in states])
    T = t1 - t0
    E = np.tile(prior, (T, 1))
    for (t, n), w in seen.items():
        if n in idx:
            E[t - t0] += M[:, idx[n]] * (g_read if w == 2 else g_look)
    score = E[0].copy()
    back = np.zeros((T, S), np.int32)
    for k in range(1, T):
        cand = score[None, :] + trans            # [to, from]
        back[k] = cand.argmax(1)
        score = cand[np.arange(S), back[k]] + E[k]
    path = np.zeros(T, int)
    path[-1] = score.argmax()
    for k in range(T - 1, 0, -1):
        path[k - 1] = back[k, path[k]]
    return [states[i] for i in path]


def truth(changes, t0, t1):
    on, out, rows = set(), [], changes.sort_values("video_s").itertuples()
    cur = next(rows, None)
    for t in range(t0, t1):
        while cur is not None and cur.video_s <= t:
            off = set(str(cur.off).split()) if isinstance(cur.off, str) else set()
            new = set(str(cur.on).split()) if isinstance(cur.on, str) else set()
            on = (on - off) | new
            cur = next(rows, None)
        out.append(frozenset(on))
    return out


def run(ids, fl, dl, t0, t1, w):
    F, D = set().union(*fl), set().union(*dl)
    seen = seen_table(ids, t0, t1)
    pf = viterbi(F, 3, set(fl), seen, t0, t1, *w)
    pd_ = viterbi(D, 2, set(dl), seen, t0, t1, *w)
    return pf, pd_, F, D


def game_clock(backup, folder, period, t0, t1):
    """Share of each second [t, t+1) of the period cut that the game clock runs, from the
    tracker's run/pause taps: video s = wall - E0 - cut start (clock_events.csv, cuts.csv)."""
    g = json.load(open(backup))["game"]
    E0 = pd.read_csv(f"{folder}/clock_events.csv").E0.median()
    start = pd.read_csv(f"{folder}/cuts.csv").set_index("period").loc[period, "start"]
    iv, run_w, p = [], None, None
    for e in g["clock"]:
        w = e["w"] / 1000
        if e["k"] == "set":
            if run_w is not None and not e.get("sync"):
                iv.append((p, run_w, w))
                run_w = None
            p = e["p"]
        elif e["k"] == "run" and run_w is None:
            run_w = w
        elif e["k"] == "pause" and run_w is not None:
            iv.append((p, run_w, w))
            run_w = None
    sec = np.arange(t0, t1, dtype=float)
    out = np.zeros(len(sec))
    for q, a, b in iv:
        if q == period:
            a, b = a - E0 - start, b - E0 - start
            out += np.clip(np.minimum(sec + 1, b) - np.maximum(sec, a), 0, 1)
    return out


def score(pf, pd_, tr, F, D, wt=None):
    wt = np.ones(len(tr)) if wt is None else wt
    tf = [s & F for s in tr]
    td = [s & D for s in tr]
    run = wt > 0.5
    ok_f = np.mean([a == b for a, b, r in zip(pf, tf, run) if r])
    ok_d = np.mean([a == b for a, b, r in zip(pd_, td, run) if r])
    P = sorted(F | D)
    est = {n: float(sum(x for a, b, x in zip(pf, pd_, wt) if n in a or n in b)) for n in P}
    real = {n: float(sum(x for s, x in zip(tr, wt) if n in s)) for n in P}
    acc = np.mean([(n in a or n in b) == (n in s) for a, b, s, r in zip(pf, pd_, tr, run) if r for n in P])
    e, r = np.array([est[n] for n in P], float), np.array([real[n] for n in P], float)
    keep = r > 0
    return dict(fwd_exact=ok_f, d_exact=ok_d, player_acc=acc,
                toi_corr=np.corrcoef(e[keep], r[keep])[0, 1], toi_mae=np.abs(e - r)[keep].mean(),
                toi_real_mean=r[keep].mean()), est, real


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="+", help="ids csv(s); with --tune one per period, with --changes paired")
    ap.add_argument("--backup", required=True)
    ap.add_argument("--changes", nargs="*")
    ap.add_argument("--out", nargs="*", help="toi csv per ids file")
    ap.add_argument("--onice", nargs="*", help="per-second on-ice csv per ids file")
    ap.add_argument("--tune", action="store_true")
    ap.add_argument("--clock-dir", help="out/<id> with clock_events.csv + cuts.csv: count only game-clock time")
    ap.add_argument("--periods", type=int, nargs="*", help="period of each ids file (with --clock-dir)")
    ap.add_argument("--w", type=float, nargs=5, default=[G_READ, G_LOOK, C0, C1, LINE_B],
                    metavar=("G_READ", "G_LOOK", "C0", "C1", "LINE_B"))
    a = ap.parse_args()
    fl, dl = lines_of(a.backup)
    data = []
    for k, f in enumerate(a.ids):
        ids = pd.read_csv(f, dtype={"number": str}, usecols=["sec", "team", "number", "source"])
        t0, t1 = int(ids.sec.min()), int(ids.sec.max()) + 1
        tr = truth(pd.read_csv(a.changes[k]), t0, t1) if a.changes else None
        wt = game_clock(a.backup, a.clock_dir, a.periods[k], t0, t1) if a.clock_dir else None
        data.append((f, ids, t0, t1, tr, wt))

    if a.tune:
        grid = list(itertools.product([2.0, 4.0, 8.0], [0.5, 1.0, 2.0], [2.0, 6.0, 15.0], [0.5, 2.0], [0.0, 0.3, 1.0]))
        res = {}
        for w in grid:
            res[w] = []
            for f, ids, t0, t1, tr, wt in data:
                pf, pd_, F, D = run(ids, fl, dl, t0, t1, w)
                res[w].append(score(pf, pd_, tr, F, D, wt)[0]["player_acc"])
        for k, (f, *_) in enumerate(data):
            best = max(grid, key=lambda w: np.mean([v for j, v in enumerate(res[w]) if j != k]))
            print(f"{f}: weights fit on the others {best} -> player on/off right {res[best][k]:.1%} "
                  f"(best possible here {max(r[k] for r in res.values()):.1%})")
        overall = max(grid, key=lambda w: np.mean(res[w]))
        print(f"best on all: {overall} ({np.mean(res[overall]):.1%})")
        return

    for k, (f, ids, t0, t1, tr, wt) in enumerate(data):
        pf, pd_, F, D = run(ids, fl, dl, t0, t1, a.w)
        if a.onice:
            pd.DataFrame({"sec": range(t0, t1), "fwd": [" ".join(sorted(s, key=int)) for s in pf],
                          "d": [" ".join(sorted(s, key=int)) for s in pd_]}).to_csv(a.onice[k], index=False)
        w_ = np.ones(t1 - t0) if wt is None else wt
        est = {n: float(sum(x for p_, q_, x in zip(pf, pd_, w_) if n in p_ or n in q_)) for n in sorted(F | D, key=int)}
        if tr is not None:
            sc, est, real = score(pf, pd_, tr, F, D, wt)
            print(f"{f}: forwards exactly right {sc['fwd_exact']:.0%} of seconds, D {sc['d_exact']:.0%}; "
                  f"player on/off right {sc['player_acc']:.1%}; TOI corr {sc['toi_corr']:.2f}, "
                  f"mean error {sc['toi_mae']:.0f} s (mean TOI {sc['toi_real_mean']:.0f} s)")
        if a.out:
            o = pd.DataFrame({"video_toi_s": pd.Series(est).round(0)})
            if tr is not None:
                o["shift_log_s"] = pd.Series(real).round(0)
            o.to_csv(a.out[k], index_label="number")


if __name__ == "__main__":
    main()
