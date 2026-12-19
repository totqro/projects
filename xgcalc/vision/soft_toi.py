#!/usr/bin/env python3
"""UofT time on ice from look-alike scores, not hard names: line_toi.py with soft evidence.

    .venv/bin/python soft_toi.py out/<id>/soft5h_pN.npz ... --backup BACKUP.json \
        [--changes out/<id>/pN_changes.csv ...] [--clock-dir out/<id> --periods 1 2 3] \
        [--out toi_soft_pN.csv ...] [--onice onice_soft_pN.csv ...] [--tune]

line_toi.py takes one name per chain, and a wrong name pulls the wrong player
onto the ice. Here every UofT chain keeps a spread over who it could be
(id_assign.py --soft):

  q(n) = softmax(likeness to n's look / TAU), and with a read n mixed as
  (1 - RHO) on n + RHO on the looks; a one-digit read that could be half of
  a two-digit number ("2" of 27) spreads over the candidates by look only.

A set of skaters on the ice explains a chain seen in second t with
probability EPS + sum of q over the set (plus the goalie in net), so each
second's evidence for a set is GAMMA * sum over the chains seen of
log(EPS + q mass on the set). A chain that matches nobody on the set (a
TMU player labelled ours, a misread) costs at most log(EPS).

Forwards and D are solved in turn: forwards given the D chosen last round,
then D given those forwards (D starts with each forward's mass spread evenly,
3 of the 12 on). Changes cost C0 + C1 per player swapped and the game's set
lines get LINE_B a second, as in line_toi.py.

Formations: 3F 2D, 4F 1D (power play), 2F 2D / 3F 1D (short-handed, 4v4),
2F 1D (5v3) and 4F 2D (goalie pulled) are all open every second; nothing is
forced. Without a backup (--no-strength) every formation but 3F 2D costs
ODD_C a second, so the names have to show the extra or missing skater. With
the backup's penalties (and 4v4 taps) the formations that strength plays cost
nothing and the others OFF_C.

Scored as line_toi.py (shift log, game clock); --tune fits the weights
leaving each period out in turn.
"""
import argparse
import itertools

import numpy as np
import pandas as pd

from line_toi import game_clock, lines_of, score, truth

TAU, RHO, EPS, GAMMA = 0.1, 0.3, 0.01, 0.5
C0, C1, LINE_B = 6.0, 0.5, 0.3
ROUNDS = 3
FORMS = [(3, 2), (4, 1), (2, 2), (3, 1), (2, 1), (4, 2)]   # forwards, D (4F 2D: goalie pulled)
OFF_C = 1.0          # per second, a formation the known strength does not play
ODD_C = 0.5          # per second, any formation but 3F 2D when the strength is not known (no backup)
PEN_S = {"minor": 120, "double": 240, "major": 300}


def load(path, players, hub=0.0):
    """hub: a look built from a few blurry crops is like everyone's blurry crops and soaks up their
    time, so each number's likeness loses hub x how far its mean over all chains is above average."""
    z = dict(np.load(path))
    if hub:
        m = z["sims"].mean(0)
        z["sims"] = z["sims"] - hub * (m - m.mean())
    nums = list(z["numbers"])
    P = {n: i for i, n in enumerate(players)}
    return dict(chain=z["chain"], nums=nums, col=np.array([P.get(n, -1) for n in nums]), sims=z["sims"],
                read=z["read"], alts=z["alts"], sec_chain=z["sec_chain"], sec_t=z["sec_t"])


def chain_q(z, players, tau, rho):
    """chains x players probability of who each UofT chain is."""
    S = z["sims"] / tau
    nums = z["nums"]
    ix = {n: i for i, n in enumerate(nums)}
    Q = np.zeros((len(S), len(players)))
    ok = z["col"] >= 0
    for c in range(len(S)):
        e = np.exp(S[c] - S[c].max())
        look = e / e.sum()
        r, alt = z["read"][c], z["alts"][c]
        if r and alt:
            cand = [ix[n] for n in [r, *alt.split()] if n in ix]
            m = np.zeros(len(nums))
            m[cand] = look[cand]
            q = m / m.sum() if m.sum() > 0 else look
        elif r and r in ix:
            q = rho * look
            q[ix[r]] += 1 - rho
        else:
            q = look
        Q[c, z["col"][ok]] = q[ok]
    return Q


def evidence(z, Q, t0, t1):
    """per second: the Q rows of the chains seen then."""
    row = {c: i for i, c in enumerate(z["chain"])}
    by = [[] for _ in range(t1 - t0)]
    for c, t in zip(z["sec_chain"], z["sec_t"]):
        if t0 <= t < t1 and c in row:
            by[t - t0].append(row[c])
    return [Q[r] if r else None for r in by]


def best_path(M, E, c0, c1, prior):
    """Viterbi over sets (rows of M, a states x players 0/1 matrix; sets may differ in size).
    prior is per state, or per second x state (formation costs)."""
    S = len(M)
    size = M.sum(1)
    swaps = np.maximum(size[:, None], size[None, :]) - M @ M.T
    trans = -(c0 * (swaps > 0) + c1 * swaps)
    E = E + prior
    T = len(E)
    sc = E[0].copy()
    back = np.zeros((T, S), np.int32)
    for k in range(1, T):
        cand = sc[None, :] + trans
        back[k] = cand.argmax(1)
        sc = cand[np.arange(S), back[k]] + E[k]
    path = np.zeros(T, int)
    path[-1] = sc.argmax()
    for k in range(T - 1, 0, -1):
        path[k - 1] = back[k, path[k]]
    return path


def skaters(backup, folder):
    """{period: (ours, theirs)} skater counts per second of each period cut, from the backup's
    penalties (PEN_S of game clock each, carried into the next period) and strength taps (4v4)."""
    import json
    g = json.load(open(backup))["game"]
    cuts = pd.read_csv(f"{folder}/cuts.csv").set_index("period")
    E0 = pd.read_csv(f"{folder}/clock_events.csv").E0.median()
    per = sorted(cuts.index)
    clock = {p: game_clock(backup, folder, p, 0, int(cuts.loc[p, "end"] - cuts.loc[p, "start"]) + 1) for p in per}
    box = {p: {"us": np.zeros(len(clock[p])), "them": np.zeros(len(clock[p]))} for p in per}
    for x in g["pens"]:
        left = PEN_S.get(x["kind"], 120)
        p, t = x["p"], int(x["w"] / 1000 - E0 - cuts.loc[x["p"], "start"])
        while left > 0 and p in clock:
            while t < len(clock[p]) and left > 0:
                box[p][x["team"]][max(t, 0)] += 1
                left -= clock[p][max(t, 0)]
                t += 1
            p, t = p + 1, 0
    out = {}
    for p in per:
        us = 5 - np.minimum(box[p]["us"], 2)
        them = 5 - np.minimum(box[p]["them"], 2)
        for x in sorted((o for o in g["strOps"] if o["p"] == p), key=lambda o: o["w"]):
            t = max(int(x["w"] / 1000 - E0 - cuts.loc[p, "start"]), 0)
            if x["s"] != "EV" and "v" in x["s"]:
                k = int(x["s"].split("v")[0])
                nxt = [o for o in g["strOps"] if o["p"] == p and o["w"] > x["w"]]
                t2 = int(nxt[0]["w"] / 1000 - E0 - cuts.loc[p, "start"]) if nxt else len(us)
                us[t:t2] = np.minimum(us[t:t2], k)
                them[t:t2] = np.minimum(them[t:t2], k)
        out[p] = (us, them)
    return out


def board_skaters(backup, clock_csv, t0, t1):
    """The same from an arena scoreboard: the setup file's board_pens (period clock at the call and at
    the end) on the clock path (arena_clock.py): (ours, theirs, share of each second the clock ran)."""
    import json
    c = pd.read_csv(clock_csv)
    sec = c.sec.astype(int)
    left = c.groupby(sec).clock.mean().reindex(range(t0, t1)).ffill().bfill().values
    run = c.groupby(sec).run.mean().reindex(range(t0, t1), fill_value=0).values
    us, them = np.full(t1 - t0, 5), np.full(t1 - t0, 5)
    for x in json.load(open(backup)).get("board_pens", []):
        on = (left < x["from"]) & (left >= x["to"])
        (us if x["team"] == "us" else them)[on] -= 1
    return np.maximum(us, 3), np.maximum(them, 3), run


def form_cost(us, them, off_c):
    """seconds x FORMS cost, all finite (nothing is forced): 0 for the formations the known
    strength plays, off_c for the rest (a penalty ends early on a goal, a late tap, an empty net)."""
    C = np.full((len(us), len(FORMS)), off_c)
    for i, (f, d) in enumerate(FORMS):
        C[us == f + d, i] = 0.0
    C[:, FORMS.index((4, 1))] += np.where(us > them, 0.0, off_c)   # 4F 1D is a power-play unit
    C[:, FORMS.index((4, 2))] = off_c                               # empty net: never known ahead
    return C


def flat_cost(T, odd_c):
    """No backup: strength unknown, so every formation but 3F 2D costs the same odd_c a second."""
    C = np.full((T, len(FORMS)), odd_c)
    C[:, FORMS.index((3, 2))] = 0.0
    return C


def solve(ev, players, F, D, G, fl, dl, w, fc=None):
    tau, rho, eps, gamma, c0, c1, line_b = w[:7]
    T = len(ev)
    fc = np.zeros((T, len(FORMS))) if fc is None else fc
    pi = {n: i for i, n in enumerate(players)}
    Fl, Dl = sorted(F, key=int), sorted(D, key=int)
    fsz, dsz = sorted({f for f, d in FORMS}), sorted({d for f, d in FORMS})
    fs = [frozenset(c) for k in fsz for c in itertools.combinations(Fl, k)]
    ds = [frozenset(c) for k in dsz for c in itertools.combinations(Dl, k)]
    MF = np.array([[n in s for n in Fl] for s in fs], float)        # states x F players
    MD = np.array([[n in s for n in Dl] for s in ds], float)
    fn, dn = MF.sum(1).astype(int), MD.sum(1).astype(int)
    fi, di, gi = [pi[n] for n in Fl], [pi[n] for n in Dl], [pi[n] for n in G if n in pi]
    pf_prior = np.array([line_b if s in fl else 0.0 for s in fs])
    pd_prior = np.array([line_b if s in dl else 0.0 for s in ds])
    INV = 1e6
    # cost[t, f, d] of a formation
    cost = np.full((T, 5, 3), INV)
    for i, (f, d) in enumerate(FORMS):
        cost[:, f, d] = fc[:, i]
    d_path = None
    for _ in range(ROUNDS):
        E = np.zeros((T, len(fs)))
        if d_path is None:
            fcost = cost.min(2)[:, fn]                                  # best D size for each F size
        else:
            fcost = cost[np.arange(T)[:, None], fn[None, :], dn[d_path][:, None]]
        for t, q in enumerate(ev):
            if q is None:
                continue
            base = q[:, gi].sum(1)
            base = base + (q[:, di] @ MD[d_path[t]] if d_path is not None else q[:, di].sum(1) * 2 / len(Dl))
            E[t] = gamma * np.log(eps + base[:, None] + q[:, fi] @ MF.T).sum(0)
        f_path = best_path(MF, E, c0, c1, pf_prior[None, :] - fcost)
        E = np.zeros((T, len(ds)))
        dcost = cost[np.arange(T)[:, None], fn[f_path][:, None], dn[None, :]]
        for t, q in enumerate(ev):
            if q is None:
                continue
            base = q[:, gi].sum(1) + q[:, fi] @ MF[f_path[t]]
            E[t] = gamma * np.log(eps + base[:, None] + q[:, di] @ MD.T).sum(0)
        d_path = best_path(MD, E, c0, c1, pd_prior[None, :] - dcost)
    return [fs[i] for i in f_path], [ds[i] for i in d_path]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("soft", nargs="+")
    ap.add_argument("--backup", required=True)
    ap.add_argument("--changes", nargs="*")
    ap.add_argument("--clock-dir")
    ap.add_argument("--periods", type=int, nargs="*")
    ap.add_argument("--clock-csv", nargs="*", help="per soft file: arena scoreboard clock path (game without a tracker backup)")
    ap.add_argument("--out", nargs="*")
    ap.add_argument("--onice", nargs="*")
    ap.add_argument("--tune", action="store_true")
    ap.add_argument("--no-strength", action="store_true",
                    help="ignore the backup's penalties (as on a game with no backup): every formation open, ODD_C a second")
    ap.add_argument("--hub", type=float, default=0.0, help="discount for looks that are like everybody (0 off, 1 full)")
    ap.add_argument("--off-c", type=float, default=OFF_C)
    ap.add_argument("--odd-c", type=float, default=ODD_C)
    ap.add_argument("--w", type=float, nargs=7, default=[TAU, RHO, EPS, GAMMA, C0, C1, LINE_B],
                    metavar=("TAU", "RHO", "EPS", "GAMMA", "C0", "C1", "LINE_B"))
    a = ap.parse_args()
    import json
    fl, dl = lines_of(a.backup)
    F, D = set().union(*fl), set().union(*dl)
    g = json.load(open(a.backup))
    goalies = {str(r["num"]) for r in g["setup"]["roster"] if str(r.get("pos", "")).upper().startswith("G")}
    G = {n for c in g["game"]["changes"] for n in c["on"]} & goalies or goalies
    players = sorted(F | D | G, key=int)

    data = []
    for k, f in enumerate(a.soft):
        z = load(f, players, a.hub)
        t0, t1 = int(z["sec_t"].min()), int(z["sec_t"].max()) + 1
        tr = truth(pd.read_csv(a.changes[k]), t0, t1) if a.changes else None
        wt = game_clock(a.backup, a.clock_dir, a.periods[k], t0, t1) if a.clock_dir else None
        if a.clock_csv:
            us, them, wt = board_skaters(a.backup, a.clock_csv[k], t0, t1)
            fc = flat_cost(t1 - t0, a.odd_c) if a.no_strength else form_cost(us, them, a.off_c)
        elif a.clock_dir and not a.no_strength:
            us, them = skaters(a.backup, a.clock_dir)[a.periods[k]]
            fc = form_cost(us[t0:t1], them[t0:t1], a.off_c)
        else:
            fc = flat_cost(t1 - t0, a.odd_c)
        data.append((f, z, t0, t1, tr, wt, fc))

    def run(z, t0, t1, w, fc):
        Q = chain_q(z, players, w[0], w[1])
        return solve(evidence(z, Q, t0, t1), players, F, D, G, set(fl), set(dl), w, fc)

    if a.tune:
        grid = list(itertools.product([0.05, 0.1], [0.3], [0.01, 0.05], [0.5, 1.0],
                                      [6.0, 12.0], [0.5], [0.3]))
        res = {}
        for w in grid:
            res[w] = [score(*run(z, t0, t1, w, fc), tr, F, D, wt)[0]["player_acc"] for f, z, t0, t1, tr, wt, fc in data]
        for k, (f, *_) in enumerate(data):
            best = max(grid, key=lambda w: np.mean([v for j, v in enumerate(res[w]) if j != k]))
            print(f"{f}: weights fit on the others {best} -> player on/off right {res[best][k]:.1%} "
                  f"(best possible here {max(r[k] for r in res.values()):.1%})")
        overall = max(grid, key=lambda w: np.mean(res[w]))
        print(f"best on all: {overall} ({np.mean(res[overall]):.1%})")
        return

    for k, (f, z, t0, t1, tr, wt, fc) in enumerate(data):
        pf, pd_ = run(z, t0, t1, a.w, fc)
        if a.onice:
            pd.DataFrame({"sec": range(t0, t1), "fwd": [" ".join(sorted(s, key=int)) for s in pf],
                          "d": [" ".join(sorted(s, key=int)) for s in pd_]}).to_csv(a.onice[k], index=False)
        w_ = np.ones(t1 - t0) if wt is None else wt
        est = {n: float(sum(x for p_, q_, x in zip(pf, pd_, w_) if n in p_ or n in q_)) for n in sorted(F | D, key=int)}
        real = None
        if tr is not None:
            sc, est, real = score(pf, pd_, tr, F, D, wt)
            print(f"{f}: forwards exactly right {sc['fwd_exact']:.0%} of seconds, D {sc['d_exact']:.0%}; "
                  f"player on/off right {sc['player_acc']:.1%}; TOI corr {sc['toi_corr']:.2f}, "
                  f"mean error {sc['toi_mae']:.0f} s (mean TOI {sc['toi_real_mean']:.0f} s)")
        if a.out:
            o = pd.DataFrame({"video_toi_s": pd.Series(est).round(0)})
            if real is not None:
                o["shift_log_s"] = pd.Series(real).round(0)
            o.to_csv(a.out[k], index_label="number")


if __name__ == "__main__":
    main()
