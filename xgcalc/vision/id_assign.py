#!/usr/bin/env python3
"""Name every player segment it can: jersey reads where there are some, look-alikes elsewhere.

    .venv/bin/python id_assign.py out/<id>/periodN_players[_fixed].csv out/<id>/numbers_read2_pN.csv \
        out/<id>/periodN_pose.npz BACKUP.json out/<id>/pN_changes.csv out/<id>/reid_emb_pN.npz \
        out/<id>/ids_pN.csv [--toi out/<id>/toi_pN.csv]

1. Chains: id_propagate.py's links (read-aware, look-alike cost) join the pieces.
2. Chains with confident reads take that number (as id_propagate.py).
3. Every number with reads gets a look: the mean embedding of its read chains.
4. Each other chain is compared with the looks of the numbers it could be:
   UofT, the skaters the shift log has on the ice in its time (plus the goalies,
   who are not in the shift log); TMU, every number read. It takes the closest
   when that look is at least SIM_MIN alike and beats the next by MARGIN.
5. No number twice at once: chains are named strongest first, and a number
   already on an overlapping chain moves the next one to its next choice.

Check: holdout as in id_propagate.py: 30% of the read chains are hidden, the
looks come from the other half, and the hidden ones are named by look alone.
Printed for a few thresholds, so the trade of coverage against accuracy shows.
--toi: per UofT number, seconds seen on video against the shift log's time on
ice (the camera only shows part of the ice, so the correlation is what counts).
"""
import argparse
import json

import numpy as np
import pandas as pd

from id_propagate import attach_reads, cuts, link, name_chains, segments, MAX_GAP, APP_W, SIM_MIN as LINK_SIM
from number_read import on_ice_at, views_for

SIM_MIN = 0.5
MARGIN = 0.05
PARTIAL_M = 0.05     # a one-digit read moves to a two-digit look-alike this much closer
WINDOW = 90.0        # s: compare with a number's read chains this close in time (same lighting, camera, shift)
HUB_K = 10           # hub correction: subtract each read chain's mean similarity to its HUB_K nearest chains


def chain_table(s, emb):
    rows = {}
    for ch, g in s[s.team.isin(["us", "them"])].groupby("chain"):
        e = [emb[i] for i in g.index if i in emb]
        if not e:
            continue
        v = np.mean(e, 0)
        rows[ch] = dict(team=g.team.iloc[0], s0=g.s0.min(), s1=g.s1.max(), n=g.n.sum(), emb=v / np.linalg.norm(v))
    return pd.DataFrame.from_dict(rows, orient="index")


def looks(ct, named):
    out = {}
    for (team, num), g in named.join(ct[["emb"]], how="inner").groupby(["team", "number"]):
        v = np.mean(np.stack(g.emb.values), 0)
        out[(team, num)] = v / np.linalg.norm(v)
    return out


def score_fn(ct_all, named, look, window, hub):
    """sim(chain row, team, number): local (max over the number's read chains within window s,
    hub-corrected) when the number has reads nearby, else the period look."""
    ref = named.join(ct_all[["emb"]], how="inner")
    E = np.stack(ref.emb.values) if len(ref) else np.zeros((0, 1))
    hubv = np.zeros(len(ref))
    if hub and len(ref):
        A = np.stack(ct_all.emb.values)
        S = E @ A.T
        k = min(HUB_K, S.shape[1])
        hubv = np.sort(S, 1)[:, -k:].mean(1)
    mid = ((ref.s0 + ref.s1) / 2).values
    team, num = ref.team.values, ref.number.values

    def f(r, tm, n):
        if window:
            t = (r.s0 + r.s1) / 2
            m = (team == tm) & (num == n) & (np.abs(mid - t) <= window)
            if m.any():
                return float((E[m] @ r.emb - hubv[m] / 2).max()) + (hubv[m].mean() / 2 if hub else 0)
        return float(r.emb @ look[(tm, n)]) - look_hub.get((tm, n), 0) - (0.05 if window else 0)
    look_hub = {}
    if hub and len(ct_all):
        A = np.stack(ct_all.emb.values)
        for key, v in look.items():           # a look close to everyone (a hub) is discounted
            look_hub[key] = np.sort(A @ v)[-HUB_K:].mean() / 2
        mean_hub = np.mean(list(look_hub.values()))
        look_hub = {k: v - mean_hub for k, v in look_hub.items()}
    return f


def assign(ct, named, look, changes, goalies, sim_min, margin, score=None):
    """Number for every chain in ct not already in named. Returns {chain: (number, sim)}."""
    cand_cache = {}
    prop = []
    score = score or (lambda r, tm, n: float(r.emb @ look[(tm, n)]))
    for ch, r in ct.iterrows():
        if ch in named.index:
            continue
        if r.team == "us" and changes is None:
            cands = [n for (tm, n) in look if tm == "us"]
        elif r.team == "us":
            t = round((r.s0 + r.s1) / 2)
            if t not in cand_cache:
                cand_cache[t] = on_ice_at(changes, t) | goalies
            cands = [n for n in cand_cache[t] if ("us", n) in look]
        else:
            cands = [n for (tm, n) in look if tm == "them"]
        if not cands:
            continue
        sims = sorted(((score(r, r.team, n), n) for n in cands), reverse=True)
        prop.append((ch, r.team, r.s0, r.s1, sims))
    taken = {}           # (team, number) -> list of (s0, s1)
    for ch, r in named.iterrows():
        taken.setdefault((r.team, r.number), []).append((r.s0, r.s1))
    out = {}
    for ch, team, s0, s1, sims in sorted(prop, key=lambda p: -p[4][0][0]):
        free = [(v, n) for v, n in sims if not any(s0 < b and a < s1 for a, b in taken.get((team, n), []))]
        if not free:
            continue
        v, n = free[0]
        nxt = free[1][0] if len(free) > 1 else -1.0
        if v >= sim_min and v - nxt >= margin:
            out[ch] = (n, v)
            taken.setdefault((team, n), []).append((s0, s1))
    return out


def resolve_partials(s, ct, named, votes, roster_nums, margin=PARTIAL_M):
    """A one-digit UofT read with no two-digit read in its chain may be half of a two-digit
    number ("2" from a 27 with the 7 cut off). Such a chain goes to the two-digit number
    when its look is closer to that number's look by at least margin. Returns (named, n moved)."""
    v = votes.merge(s[["chain", "team"]], left_on="seg", right_index=True)
    has_two = set(v.chain[v.number.str.len() == 2])
    look = looks(ct, named)
    named = named.copy()
    moved = 0
    for ch, r in named[(named.team == "us") & (named.number.str.len() == 1)].iterrows():
        if ch in has_two or ch not in ct.index:
            continue
        d = r.number
        alts = [n for n in roster_nums if len(n) == 2 and d in (n[0], n[1]) and ("us", n) in look]
        if not alts or ("us", d) not in look:
            continue
        e = ct.emb[ch]
        own = float(e @ look[("us", d)])
        best = max(alts, key=lambda n: float(e @ look[("us", n)]))
        if float(e @ look[("us", best)]) >= own + margin:
            named.loc[ch, "number"] = best
            moved += 1
    return named, moved


def holdout(s, ct, votes, changes, goalies, seed=0):
    named, _ = name_chains(s, votes)
    named = named[named.index.isin(ct.index)]
    rng = np.random.default_rng(seed)
    hide = set(rng.choice(named.index, int(len(named) * 0.3), replace=False))
    seen = named[~named.index.isin(hide)]
    truth = named[named.index.isin(hide)]
    look = looks(ct, seen)
    print(f"holdout: {len(truth)} hidden read chains (UofT {int((truth.team == 'us').sum())})")
    for mode, window, hub in (("period look", 0, False), ("period look + hub", 0, True),
                              ("local", WINDOW, False), ("local + hub", WINDOW, True)):
      sc = score_fn(ct, seen, look, window, hub)
      for sim_min in (-1.0, 0.5):
        for margin in (0.0, 0.05):
            got = assign(ct[ct.index.isin(truth.index)], seen, look, changes, goalies, sim_min, margin, sc)
            res = []
            for team in ("us", "them"):
                tt = truth[truth.team == team]
                hit = [ch for ch in tt.index if ch in got]
                ok = np.mean([got[ch][0] == tt.number[ch] for ch in hit]) if hit else np.nan
                res.append(f"{team} {len(hit)}/{len(tt)} named, {ok:.0%} right")
            print(f"  {mode}, sim >= {sim_min}, margin {margin}: " + "; ".join(res))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("players")
    ap.add_argument("reads")
    ap.add_argument("pose")
    ap.add_argument("backup")
    ap.add_argument("changes")
    ap.add_argument("emb")
    ap.add_argument("out")
    ap.add_argument("--sim-min", type=float, default=SIM_MIN)
    ap.add_argument("--margin", type=float, default=MARGIN)
    ap.add_argument("--toi")
    ap.add_argument("--no-shift-log", action="store_true",
                    help="name look-alikes from every UofT number, not just the shift log's on-ice ones "
                         "(as on a game nobody tracked; the shift log is then only used to score)")
    ap.add_argument("--partial-m", type=float, default=PARTIAL_M)
    ap.add_argument("--soft", help="npz of every UofT chain's look-alike scores and reads, for line_toi.py --soft")
    a = ap.parse_args()

    pl = pd.read_csv(a.players)
    d, s = segments(pl)
    z = np.load(a.emb)
    emb = dict(zip(z["seg"].tolist(), z["emb"]))
    reads = pd.read_csv(a.reads, dtype={"number": str})
    views = views_for(a.reads, np.load(a.pose), pl)
    votes, _ = attach_reads(s, reads, views)
    roster = json.load(open(a.backup))["setup"]["roster"]
    goalies = {str(r["num"]) for r in roster if str(r.get("pos", "")).upper().startswith("G")}
    # only the goalie(s) the tracker put in net: the backup sits on the bench, so any chain
    # named for him is a skater (a misread or a look-alike miss)
    played = {n for c in json.load(open(a.backup))["game"]["changes"] for n in c["on"]} & goalies
    if played:
        bench = goalies - played
        goalies = played
        us_seg = set(s.index[s.team == "us"])
        drop = votes.number.isin(bench) & votes.seg.isin(us_seg)
        print(f"goalie in net: {', '.join(sorted(played))}; {drop.sum()} reads of the backup "
              f"({', '.join(sorted(bench))}) dropped")
        votes = votes[~drop]
    chain, _ = link(s, cuts(d, s), MAX_GAP, votes, emb=emb, app_w=APP_W, sim_min=LINK_SIM)
    s = s.join(chain)
    changes = pd.read_csv(a.changes).sort_values("video_s")
    ct = chain_table(s, emb)

    cand_changes = None if a.no_shift_log else changes
    holdout(s, ct, votes, cand_changes, goalies)

    named, _ = name_chains(s, votes)
    named, moved = resolve_partials(s, ct, named, votes, [str(r["num"]) for r in roster], a.partial_m)
    print(f"one-digit reads moved to a two-digit look-alike: {moved}")
    look = looks(ct, named)
    got = assign(ct, named, look, cand_changes, goalies, a.sim_min, a.margin, score_fn(ct, named, look, WINDOW, True))
    lab = {ch: (r.number, "read") for ch, r in named.iterrows()}
    lab.update({ch: (n, "look") for ch, (n, v) in got.items()})
    d = d[d.team.isin(["us", "them"])].merge(s[["chain"]], left_on="seg", right_index=True)
    d["number"] = d.chain.map(lambda c: lab.get(c, ("", ""))[0])
    d["source"] = d.chain.map(lambda c: lab.get(c, ("", ""))[1])
    d[["frame", "sec", "tid", "seg", "chain", "team", "number", "source"]].to_csv(a.out, index=False)
    if a.soft:
        # every UofT chain's likeness to every UofT number, plus its read, for line_toi.py to weigh
        # against who else is on the ice (instead of trusting one hard name per chain)
        nums = sorted((n for (tm, n) in look if tm == "us"), key=int)
        L = np.stack([look[("us", n)] for n in nums])
        uc = ct[ct.team == "us"]
        sims = np.stack(uc.emb.values) @ L.T if len(uc) else np.zeros((0, len(nums)))
        v = votes.merge(s[["chain"]], left_on="seg", right_index=True)
        has_two = set(v.chain[v.number.str.len() == 2])
        rn = [str(r["num"]) for r in roster]
        read, alts = [], []
        for ch in uc.index:
            n = named.number.get(ch, "") if ch in named.index else ""
            read.append(n)
            alt = [m for m in rn if len(m) == 2 and len(n) == 1 and n in (m[0], m[1])]
            alts.append(" ".join(alt) if alt and ch not in has_two else "")
        u = d[(d.team == "us") & d.chain.isin(uc.index)]
        cs = u.assign(t=u.sec.astype(int))[["chain", "t"]].drop_duplicates()
        np.savez(a.soft, chain=uc.index.to_numpy(np.int64), numbers=np.array(nums), sims=sims.astype(np.float32),
                 read=np.array(read, dtype="U3"), alts=np.array(alts, dtype="U32"),
                 sec_chain=cs.chain.to_numpy(np.int64), sec_t=cs.t.to_numpy(np.int64))
        print(f"soft: {len(uc)} UofT chains x {len(nums)} numbers, {len(cs)} chain-seconds -> {a.soft}")
    for team, g in d.groupby("team"):
        print(f"{team}: {(g.number != '').mean():.0%} of boxes named "
              f"(read {(g.source == 'read').mean():.0%}, look-alike {(g.source == 'look').mean():.0%})")

    if a.toi:
        # shift-log time on ice per number over the period's video span
        t0, t1 = d.sec.min(), d.sec.max()
        on, last, toi = set(), t0, {}
        for r in changes.itertuples():
            t = min(max(r.video_s, t0), t1)
            for n in on:
                toi[n] = toi.get(n, 0) + t - last
            last = t
            on = (on - (set(str(r.off).split()) if isinstance(r.off, str) else set())) | \
                 (set(str(r.on).split()) if isinstance(r.on, str) else set())
        for n in on:
            toi[n] = toi.get(n, 0) + t1 - last
        us = d[(d.team == "us") & (d.number != "")]
        seen = us.assign(t=us.sec.round()).drop_duplicates(["number", "t"]).groupby("number").size()
        names = {str(r["num"]): r["name"] for r in roster}
        out = pd.DataFrame({"shift_log_s": pd.Series(toi), "seen_s": seen}).fillna(0)
        out["name"] = out.index.map(lambda n: names.get(n, ""))
        out.sort_values("shift_log_s", ascending=False).round(0).to_csv(a.toi, index_label="number")
        sk = out[out.shift_log_s > 0]
        print(f"time seen on video vs shift-log TOI, {len(sk)} skaters: correlation {sk.seen_s.corr(sk.shift_log_s):.2f}")


if __name__ == "__main__":
    main()
