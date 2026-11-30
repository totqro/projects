#!/usr/bin/env python3
"""Spread jersey-number reads along each player's broken-up tracks.

    .venv/bin/python id_propagate.py out/<id>/periodN_players.csv out/<id>/numbers_read_pN.csv \
        out/<id>/periodN_pose.npz out/<id>/pN_changes.csv out/<id>/ids_pN.csv [--max-gap 1.0]

The tracker loses players every few seconds (crossings, the broadcast camera
panning), so one skater becomes many short tracks, and only a few of them show
a readable back. This joins the pieces and lets one read name them all.

1. Segments: each tracker id is split wherever it vanishes for more than
   SPLIT s (ByteTrack sometimes revives an id minutes later on someone else).
2. Camera cuts: frames where most live segments end at once and new ones
   start; nothing is joined across a cut.
3. Links: a segment that ends and a same-team segment that starts within
   --max-gap s, near where the first one was heading, at a similar size. Each
   end and each start is used once, cheapest pairs first (cost = distance in
   box heights + gap in s).
4. Chains of linked segments take the number votes of every read on them
   (score from number_read.py). A chain is named when the leader clearly beats
   the runner-up (MARGIN). Two chains alive at the same moment cannot share a
   number: the weaker one loses it.
5. Checks. Holdout: half the read segments are hidden, the rest spread, and the
   spread names scored against the hidden reads; this is the honest measure of
   the links. Shift log (UofT only): the share of named boxes whose number was on
   the ice. It is blind to a link that jumps to a teammate on the same shift,
   so it flatters spread names (25 Nov 2026, TMU: holdout ~57% vs shift log ~90%).

Output: one row per players.csv row that is us/them: frame, sec, tid, seg,
chain, team, number, source (read = on a read segment, linked = spread).
"""
import argparse

import numpy as np
import pandas as pd

from number_read import on_ice_at, views_for

SPLIT = 0.5          # s missing that splits a tracker id
MAX_GAP = 2.0        # s between the end of one segment and the start of the next
MAX_DIST = 1.2       # box heights between end and predicted start
SIZE = 1.6           # max ratio of box heights
MIN_SCORE = 1.0      # a chain needs this much vote to be named
MARGIN = 2.0         # leader must beat the runner-up by this factor
CONFIDENT = 0.5      # vote a chain's leading read needs before it can block a link
APP_W = 2.0          # cost per unit of (1 - look-alike similarity), with --emb
SIM_MIN = 0.0        # below this similarity two segments are never joined


def segments(d):
    d = d.sort_values(["tid", "frame"]).copy()
    d["seg"] = (d.tid.diff().ne(0) | (d.sec.diff() > SPLIT)).cumsum()
    d["cx"], d["h"] = (d.x1 + d.x2) / 2, d.y2 - d.y1
    g = d.groupby("seg")
    s = g.agg(tid=("tid", "first"), team=("team", lambda x: x.mode()[0]), f0=("frame", "min"),
              f1=("frame", "max"), s0=("sec", "min"), s1=("sec", "max"), n=("sec", "size"))
    first, last = g.head(1).set_index("seg"), g.tail(1).set_index("seg")
    s["x0"], s["y0"], s["h0"] = first.cx, first.y2, first.h
    s["xe"], s["ye"], s["he"] = last.cx, last.y2, last.h
    # velocity over the last ~0.5 s, to predict where it reappears
    tail = d.groupby("seg").tail(8).groupby("seg")
    dt = (tail.sec.last() - tail.sec.first()).replace(0, np.nan)
    s["vx"] = ((tail.cx.last() - tail.cx.first()) / dt).fillna(0)
    s["vy"] = ((tail.y2.last() - tail.y2.first()) / dt).fillna(0)
    return d, s


def cuts(d, s):
    """Frames where the broadcast cut: most live segments end and most of the next frame's are new."""
    live = d.groupby("frame").seg.nunique()
    ends = s.groupby("f1").size().reindex(live.index, fill_value=0)
    starts = s.groupby("f0").size().reindex(live.index, fill_value=0)
    nxt = live.shift(-1).fillna(0)
    new_next = starts.shift(-1).fillna(0)
    c = (live >= 4) & (ends >= 0.6 * live) & (new_next >= 0.6 * nxt) & (nxt >= 2)
    return np.array(sorted(live.index[c]))


def compatible(x, y):
    """Two reads can be the same player: equal, or one digit of the other (a half-read 44 as 4)."""
    return x == y or (len(x) != len(y) and (x in y or y in x))


def link(s, cut_frames, max_gap, votes=None, emb=None, app_w=0.0, sim_min=-1.0):
    """Join segments, cheapest pairs first. With votes, a link is refused when the two chains it
    would join already carry confident reads that cannot be the same player."""
    s = s[s.team.isin(["us", "them"])]
    lab = {}                                   # chain head -> {number: score}
    if votes is not None and len(votes):
        for seg, g in votes.groupby("seg"):
            lab[seg] = g.groupby("number").score.sum().to_dict()
    pairs = []
    by_team = {t: g.sort_values("s0") for t, g in s.groupby("team")}
    for a in s.itertuples():
        g = by_team[a.team]
        lo, hi = np.searchsorted(g.s0.values, [a.s1, a.s1 + max_gap], side="right")
        for b in g.iloc[lo:hi].itertuples():
            if b.Index == a.Index:
                continue
            # no link across a cut
            k = np.searchsorted(cut_frames, a.f1)
            if k < len(cut_frames) and cut_frames[k] < b.f0:
                continue
            gap = b.s0 - a.s1
            h = max(a.he, b.h0)
            if max(a.he, b.h0) / max(min(a.he, b.h0), 1) > SIZE:
                continue
            px, py = a.xe + a.vx * gap, a.ye + a.vy * gap
            dist = np.hypot(b.x0 - px, b.y0 - py) / h
            if dist > MAX_DIST * (1 + gap):
                continue
            cost = dist + gap
            if emb is not None and a.Index in emb and b.Index in emb:
                sim = float(emb[a.Index] @ emb[b.Index])          # look-alike (reid_train.py)
                if sim < sim_min:
                    continue
                cost += app_w * (1 - sim)
            pairs.append((cost, a.Index, b.Index))
    pairs.sort()
    nxt, used_a, used_b = {}, set(), set()
    head = {}                                  # segment -> its chain's head (union-find, path-halving)

    def find(i):
        while head.get(i, i) != i:
            head[i] = head.get(head[i], head[i])
            i = head[i]
        return i
    refused = 0
    for c, a, b in pairs:
        if a in used_a or b in used_b:
            continue
        ha, hb = find(a), find(b)
        if ha == hb:
            continue
        la, lb = lab.get(ha, {}), lab.get(hb, {})
        if la and lb:
            ta, tb = max(la, key=la.get), max(lb, key=lb.get)
            if la[ta] >= CONFIDENT and lb[tb] >= CONFIDENT and not compatible(ta, tb):
                refused += 1
                continue
        nxt[a] = b
        used_a.add(a)
        used_b.add(b)
        head[hb] = ha
        m = dict(la)
        for k, v in lb.items():
            m[k] = m.get(k, 0) + v
        if m:
            lab[ha] = m
    link.refused = refused
    chain = {}
    heads = [i for i in s.index if i not in used_b]
    for k, i in enumerate(heads):
        while i is not None:
            chain[i] = k
            i = nxt.get(i)
    return pd.Series(chain, name="chain"), len(nxt)


def attach_reads(s, reads, views):
    """A read names the segment its back views came from. Views on two segments of one
    tracker id (an id revived on someone else) make it ambiguous: dropped."""
    seg_of = []
    for v in views.itertuples():
        g = s[(s.tid == v.tid) & (s.s0 <= v.sec + 1e-6) & (s.s1 >= v.sec - 1e-6)]
        seg_of.append(g.index[0] if len(g) else -1)
    key = ["tid", "piece"] if "piece" in reads else ["tid"]     # newer reads are per piece already
    vs = views.assign(seg=seg_of).groupby(key).seg.agg(lambda x: set(x) - {-1})
    out, dropped = [], 0
    for r in reads.itertuples():
        if not isinstance(r.number, str):
            continue
        num = str(int(r.number))
        if r.team == "them" and num == "0":
            continue                     # logos / "O" misread (number_read.py bug, fixed for new runs)
        segs = set(vs.get(tuple(getattr(r, k) for k in key) if len(key) > 1 else r.tid, set()))
        if len(segs) != 1:
            dropped += 1
            continue
        out.append((segs.pop(), num, r.score, r.second))
    return pd.DataFrame(out, columns=["seg", "number", "score", "second"]), dropped


def name_chains(s, votes):
    v = votes.merge(s[["chain"]], left_on="seg", right_index=True)
    tot = v.groupby(["chain", "number"]).score.sum().reset_index()
    # a one-digit read inside a two-digit read of the same chain is a half-read of it
    for ch, g in tot.groupby("chain"):
        two = [n for n in g.number if len(n) == 2]
        for i, r in g[g.number.str.len() == 1].iterrows():
            hit = [n for n in two if r.number in n]
            if len(hit) == 1:
                tot.loc[i, "number"] = hit[0]
    tot = tot.groupby(["chain", "number"]).score.sum().reset_index().sort_values("score", ascending=False)
    out = {}
    for ch, g in tot.groupby("chain", sort=False):
        top = g.iloc[0]
        run = g.iloc[1].score if len(g) > 1 else 0.0
        if top.score >= MIN_SCORE and top.score >= MARGIN * run:
            out[ch] = (top.number, top.score)
    names = pd.DataFrame.from_dict(out, orient="index", columns=["number", "score"])
    # two chains on the ice together cannot both be the same player
    span = s.groupby("chain").agg(s0=("s0", "min"), s1=("s1", "max"), team=("team", "first"))
    names = names.join(span)
    drop = set()
    for (team, num), g in names.groupby(["team", "number"]):
        g = g.sort_values("score", ascending=False)
        kept = []
        for r in g.itertuples():
            if any(r.s0 < k.s1 and k.s0 < r.s1 for k in kept):
                drop.add(r.Index)
            else:
                kept.append(r)
    return names.drop(index=list(drop)), len(drop)


def holdout(s, cf, max_gap, votes, seed=0, **app):
    """Hide half the read segments, spread the other half, and score the spread names against the
    hidden reads (confident ones only). Linking with and without read constraints."""
    rng = np.random.default_rng(seed)
    segs = votes.seg.unique()
    hide = set(rng.choice(segs, len(segs) // 2, replace=False))
    seen, hidden = votes[~votes.seg.isin(hide)], votes[votes.seg.isin(hide)]
    truth = hidden.sort_values("score").groupby("seg").tail(1)
    truth = truth[truth.score >= 1.0].set_index("seg").number
    runs = [("plain links", None, {}), ("read-aware links", seen, {})]
    if app.get("emb") is not None:
        runs.append(("read-aware + look-alike", seen, app))
    for label, vv, kw in runs:
        ch, _ = link(s, cf, max_gap, vv, **kw)
        ss = s.join(ch)
        names, _ = name_chains(ss, seen)
        got = ss.chain.reindex(truth.index).map(names.number)
        ok = got.notna()
        print(f"holdout, {label}: {ok.sum()}/{len(truth)} hidden confident reads named by spreading, "
              f"{(got[ok] == truth[ok]).mean():.0%} correct")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("players")
    ap.add_argument("reads")
    ap.add_argument("pose")
    ap.add_argument("changes")
    ap.add_argument("out")
    ap.add_argument("--max-gap", type=float, default=MAX_GAP)
    ap.add_argument("--emb", help="out/<id>/reid_emb_pN.npz from reid_train.py")
    ap.add_argument("--app-w", type=float, default=APP_W)
    ap.add_argument("--sim-min", type=float, default=SIM_MIN)
    a = ap.parse_args()

    d, s = segments(pd.read_csv(a.players))
    cf = cuts(d, s)
    reads = pd.read_csv(a.reads, dtype={"number": str})
    z = np.load(a.pose)
    views = views_for(a.reads, z, pd.read_csv(a.players))       # the same views number_read.py read
    votes, n_amb = attach_reads(s, reads, views)
    app = {}
    if a.emb:
        z = np.load(a.emb)
        app = dict(emb=dict(zip(z["seg"].tolist(), z["emb"])), app_w=a.app_w, sim_min=a.sim_min)
    holdout(s, cf, a.max_gap, votes, **app)
    chain, n_links = link(s, cf, a.max_gap, votes, **app)
    n_ref = link.refused
    s = s.join(chain)
    names, n_clash = name_chains(s, votes)
    read_segs = set(votes.seg)

    d = d[d.team.isin(["us", "them"])].merge(s[["chain"]], left_on="seg", right_index=True)
    d = d.merge(names[["number"]], left_on="chain", right_index=True, how="left")
    d["source"] = np.where(d.number.isna(), "", np.where(d.seg.isin(read_segs), "read", "linked"))
    d[["frame", "sec", "tid", "seg", "chain", "team", "number", "source"]].to_csv(a.out, index=False)

    st = s[s.team.isin(["us", "them"])]
    print(f"{len(st)} segments, {len(cf)} camera cuts, {n_links} links -> {st.chain.nunique()} chains "
          f"(median chain {st.groupby('chain').apply(lambda g: g.s1.max() - g.s0.min()).median():.1f}s, "
          f"segment {(st.s1 - st.s0).median():.1f}s); {len(names)} chains named, {n_clash} dropped for clashing, "
          f"{n_amb} reads dropped (views on two pieces of one id), {n_ref} links refused for clashing reads")
    # conflicting reads inside a chain: how often do two read segments of one chain disagree?
    vv = votes.merge(s[["chain"]], left_on="seg", right_index=True)
    best = vv.sort_values("score").groupby("seg").tail(1)
    multi = best.groupby("chain").number.agg(["nunique", "size"])
    multi = multi[multi["size"] >= 2]
    print(f"chains with 2+ read segments: {len(multi)}, all agreeing: {(multi['nunique'] == 1).mean():.0%}")

    changes = pd.read_csv(a.changes).sort_values("video_s")
    for team, g in d.groupby("team"):
        named = g[g.number.notna()]
        line = (f"{team}: {len(named) / len(g):.0%} of boxes named "
                f"(read segment {(g.source == 'read').mean():.0%}, spread {(g.source == 'linked').mean():.0%})")
        if team == "us" and len(named):
            # one check per (chain, whole second), so long chains don't dominate
            chk = named.assign(t=named.sec.round()).drop_duplicates(["chain", "t"])
            chk = chk.sample(min(len(chk), 4000), random_state=0)
            ok = [n in on_ice_at(changes, t) for n, t in zip(chk.number, chk.sec)]
            chk["ok"] = ok
            line += f"; on the ice per the shift log: {np.mean(ok):.0%}"
            for src, h in chk.groupby("source"):
                line += f" ({src} {h.ok.mean():.0%})"
        print(line)


if __name__ == "__main__":
    main()
