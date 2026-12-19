#!/usr/bin/env python3
"""Train a look-alike (re-ID) embedding on one game's own tracks, then embed every segment.

    .venv/bin/python reid_train.py out/<id> --periods 1 2 3 [--steps 3000]

No hand labels. What the tracks say for free:
  same player       two crops of one track segment
  different players two segments on screen at the same time
                    (colour team labels are NOT used: they are noisy on the
                    broadcast, and team_fix.py checks them with this model)
  unknown           everything else (could be the same skater later on): ignored
The loss pulls same-segment crops together and pushes known-different ones
apart (contrastive, only over known pairs). Jersey-number reads are NOT used
for training, only to score it: for pairs of read segments of one team, how
well does similarity separate "same number" from "different number" (AUC)?

Backbone: the Kinetics R3D-18 already in the torch cache, flattened to 2D (the
middle time slice of each kernel, which is exactly what it computes on one
frame), no max-pool, 128-d head.

Reads out/<id>/reid_pN.npz (reid_crops.py), periodN_players.csv,
numbers_read2_pN.csv, periodN_pose.npz. Writes out/<id>/reid_model.pt and
out/<id>/reid_emb_pN.npz (seg, emb: mean of the segment's crop embeddings,
unit length).
"""
import argparse
import time

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
import torchvision

from id_propagate import attach_reads, segments
from number_read import views_for

MEAN = torch.tensor([0.43216, 0.394666, 0.37645]).view(1, 3, 1, 1)
STD = torch.tensor([0.22803, 0.22145, 0.216989]).view(1, 3, 1, 1)
TAU = 0.1


def backbone():
    r3d = torchvision.models.video.r3d_18(weights="KINETICS400_V1").state_dict()
    net = torchvision.models.resnet18(weights=None)
    net.maxpool = nn.Identity()
    sd = {}
    for k, v in r3d.items():
        if k.startswith("fc."):
            continue
        n = k.replace("stem.0.", "conv1.").replace("stem.1.", "bn1.")
        n = n.replace("conv1.0.", "conv1.").replace("conv1.1.", "bn1.")
        n = n.replace("conv2.0.", "conv2.").replace("conv2.1.", "bn2.")
        if v.dim() == 5:
            v = v[:, :, v.shape[2] // 2]
        sd[n] = v
    missing = net.load_state_dict(sd, strict=False)
    assert not [m for m in missing.missing_keys if not m.startswith("fc.")], missing
    net.fc = nn.Linear(512, 128)
    return net


def to_tensor(imgs, dev, aug=False):
    x = torch.from_numpy(imgs[..., ::-1].copy()).permute(0, 3, 1, 2).float().div(255)   # BGR -> RGB
    if aug:
        flip = torch.rand(len(x)) < 0.5
        x[flip] = x[flip].flip(-1)
        x = x * (0.8 + 0.4 * torch.rand(len(x), 1, 1, 1))
        dx, dy = np.random.randint(-4, 5), np.random.randint(-6, 7)
        x = torch.roll(x, (dy, dx), (2, 3))
    return ((x - MEAN) / STD).to(dev)


def embed(net, imgs, dev, bs=512):
    net.eval()
    out = []
    with torch.no_grad():
        for k in range(0, len(imgs), bs):
            out.append(F.normalize(net(to_tensor(imgs[k:k + bs], dev)), dim=1).cpu())
    net.train()
    return torch.cat(out).numpy()


def load(out, p, crops_file=None, t1=None, reads_name="numbers_read2", crops_name="reid", players="players"):
    z = np.load(crops_file or f"{out}/{crops_name}_p{p}.npz", allow_pickle=True)   # our own file
    pl = pd.read_csv(f"{out}/period{p}_{players}.csv")
    _, s = segments(pl if t1 is None else pl[pl.sec <= t1])   # must match how the crops were cut
    crops = pd.DataFrame({"seg": z["seg"], "team": z["team"], "sec": z["sec"]})
    rp = f"{out}/{reads_name}_p{p}.csv"
    reads = pd.read_csv(rp, dtype={"number": str})
    views = views_for(rp, np.load(f"{out}/period{p}_pose.npz"), pl)
    votes, _ = attach_reads(s, reads, views)
    best = votes.sort_values("score").groupby("seg").tail(1)
    best = best[best.score >= 1.0].set_index("seg").number
    return z["img"], crops, s, best


def auc(emb_seg, s, best):
    """Same-team pairs of confidently read segments: same number vs different number."""
    segs = [g for g in best.index if g in emb_seg]
    e = np.stack([emb_seg[g] for g in segs])
    sim = e @ e.T
    num = np.asarray(best.loc[segs].tolist())
    team = np.asarray(s.team.reindex(segs).tolist())
    iu = np.triu_indices(len(segs), 1)
    same_team = team[iu[0]] == team[iu[1]]
    y = (num[iu[0]] == num[iu[1]])[same_team]
    x = sim[iu][same_team]
    if y.sum() == 0 or (~y).sum() == 0:
        return np.nan, 0
    from scipy.stats import rankdata
    r = rankdata(x)
    return (r[y].sum() - y.sum() * (y.sum() + 1) / 2) / (y.sum() * (~y).sum()), int(y.sum())


def seg_means(emb, crops):
    out = {}
    for g, idx in crops.groupby("seg").indices.items():
        v = emb[idx].mean(0)
        out[g] = v / np.linalg.norm(v)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--periods", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--steps", type=int, default=3000)
    ap.add_argument("--segs", type=int, default=24, help="segments per batch")
    ap.add_argument("--k", type=int, default=3, help="crops per segment per batch")
    ap.add_argument("--crops", help="test: one crops file (with --t1, as cut by reid_crops --t1)")
    ap.add_argument("--t1", type=float)
    ap.add_argument("--reads", default="numbers_read2", help="reads file stem (out/<id>/STEM_pN.csv)")
    ap.add_argument("--crops-name", default="reid", help="crops file stem (out/<id>/STEM_pN.npz)")
    ap.add_argument("--hold", type=int, help="period whose number reads are kept out of training (scored only)")
    ap.add_argument("--no-reads", action="store_true", help="v1: tracks only, no number labels")
    ap.add_argument("--players", default="players", help="players file stem, e.g. players_fixed2 (teams)")
    ap.add_argument("--tag", default="", help="suffix for the model and embedding files")
    ap.add_argument("--init", help="start from this model (.pt) instead of the Kinetics backbone")
    ap.add_argument("--hold-secs", type=float, nargs=2, metavar=("S0", "S1"),
                    help="keep the reads of this stretch out of training (a one-period game) and score naming on it")
    a = ap.parse_args()
    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    torch.manual_seed(0)
    np.random.seed(0)

    data = {p: load(a.out, p, a.crops, a.t1, a.reads, a.crops_name, a.players) for p in a.periods}
    net = backbone()
    if a.init:
        net.load_state_dict(torch.load(a.init, map_location="cpu"))
    net = net.to(dev)
    for p, (img, crops, s, best) in data.items():
        a0, n = auc(seg_means(embed(net, img, dev), crops), s, best)
        print(f"P{p} before training: same-number AUC {a0:.3f} ({n} same-number pairs)", flush=True)

    # per period: segments with >= 2 crops, their time spans, and which are alive at a given moment
    pools = {}
    for p, (img, crops, s, best) in data.items():
        idx = crops.groupby("seg").indices
        idx = {g: v for g, v in idx.items() if len(v) >= 2}
        ss = s.loc[list(idx)]
        pools[p] = (idx, ss)

    # identities from confident reads (team, number), pooled over the training periods (same game,
    # same players); --hold keeps one period's reads out entirely
    ident = {}
    if not a.no_reads:
        for p, (img, crops, s, best) in data.items():
            if p == a.hold:
                continue
            idx, ss = pools[p]
            for g, n in best.items():
                if a.hold_secs and a.hold_secs[0] <= ss_mid(s, g) < a.hold_secs[1]:
                    continue
                if g in idx:
                    ident.setdefault((ss.team[g], n), []).append((p, g))
        ident = {k: v for k, v in ident.items() if len(v) >= 2}
        print(f"identities from reads: {len(ident)} (" + ", ".join(
            f"{t} {sum(1 for k in ident if k[0] == t)}" for t in ("us", "them")) + f"), held out: P{a.hold}", flush=True)

    opt = torch.optim.AdamW(net.parameters(), lr=3e-4, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 3e-4, total_steps=a.steps, pct_start=0.1)
    t0 = time.time()
    for step in range(a.steps):
        if ident and step % 2 == 1:
            loss, info = id_step(net, data, pools, ident, dev, a)
        else:
            loss, info = track_step(net, data, pools, dev, a, step)
        opt.zero_grad()
        loss.backward()
        opt.step()
        sched.step()
        if step % 250 == 0 or step == a.steps - 1:
            print(f"step {step} loss {loss.item():.3f} ({info}) {time.time() - t0:.0f}s", flush=True)

    torch.save(net.state_dict(), f"{a.out}/reid_model{a.tag}.pt")
    for p, (img, crops, s, best) in data.items():
        e = embed(net, img, dev)
        means = seg_means(e, crops)
        a1, n = auc(means, s, best)
        held = " (reads held out)" if p == a.hold else ""
        print(f"P{p} after training: same-number AUC {a1:.3f} ({n} same-number pairs){held}", flush=True)
        if a.hold_secs:
            held_naming(means, s, best, *a.hold_secs)
        segs = np.array(sorted(means))
        np.savez(f"{a.out}/reid_emb{a.tag}_p{p}.npz", seg=segs, emb=np.stack([means[g] for g in segs]))


def ss_mid(s, g):
    return (s.s0[g] + s.s1[g]) / 2


def held_naming(means, s, best, lo, hi):
    """UofT pieces read inside the held-out stretch, named by look alone from the looks outside it."""
    us = [g for g in best.index if g in means and s.team[g] == "us"]
    held = [g for g in us if lo <= ss_mid(s, g) < hi]
    look = {}
    for g in us:
        if g not in held:
            look.setdefault(best[g], []).append(means[g])
    nums = sorted(look)
    L = np.stack([np.mean(look[n], 0) / np.linalg.norm(np.mean(look[n], 0)) for n in nums])
    held = [g for g in held if best[g] in look]
    if not held:
        return
    S = np.stack([means[g] for g in held]) @ L.T
    top = np.argsort(-S, 1)
    t = [best[g] for g in held]
    r1 = np.mean([nums[k[0]] == x for k, x in zip(top, t)])
    r3 = np.mean([x in [nums[j] for j in k[:3]] for k, x in zip(top, t)])
    print(f"held-out stretch {lo:.0f}-{hi:.0f} s: {len(held)} UofT read pieces named by look alone among "
          f"{len(nums)} numbers: right {r1:.0%}, in the top 3 {r3:.0%}", flush=True)


def contrast(net, img_rows, lab, neg, dev):
    pos = (lab[:, None] == lab[None, :])
    neg = neg & ~pos
    pos.fill_diagonal_(False)
    pos, neg = pos.to(dev), neg.to(dev)
    e = F.normalize(net(img_rows), dim=1)
    sim = e @ e.T / TAU
    exp_neg = (sim.exp() * neg).sum(1, keepdim=True)
    lp = sim - torch.log(sim.exp() + exp_neg)
    return -(lp * pos).sum() / pos.sum().clamp(min=1), int(neg.sum().item() // 2)


def id_step(net, data, pools, ident, dev, a, n_id=8, n_seg=3, k=2):
    """Teammates with confident reads: same number = same player, different number = different."""
    team = "us" if np.random.rand() < 0.6 else "them"
    keys = [x for x in ident if x[0] == team] or list(ident)
    keys = [keys[i] for i in np.random.choice(len(keys), min(n_id, len(keys)), replace=False)]
    xs, lab = [], []
    for j, key in enumerate(keys):
        segs = ident[key]
        for i in np.random.choice(len(segs), min(n_seg, len(segs)), replace=False):
            p, g = segs[i]
            idx = pools[p][0][g]
            rows = np.random.choice(idx, k, replace=len(idx) < k)
            xs.append(to_tensor(data[p][0][rows], dev, aug=True))
            lab += [j] * k
    lab = torch.tensor(lab)
    neg = torch.ones(len(lab), len(lab), dtype=torch.bool)
    loss, nn_ = contrast(net, torch.cat(xs), lab, neg, dev)
    return loss, f"ids {len(keys)} {team}"


def track_step(net, data, pools, dev, a, step):
    """Same segment = same player; segments on screen together = different players."""
    if True:
        p = a.periods[step % len(a.periods)]
        img = data[p][0]
        idx, ss = pools[p]
        t = np.random.uniform(ss.s0.min(), ss.s1.max())
        alive = ss[(ss.s0 <= t) & (ss.s1 >= t)].index.tolist()
        np.random.shuffle(alive)
        pick = alive[:a.segs]
        if len(pick) < a.segs:             # fill with segments from elsewhere (pairs with them mostly unknown)
            rest = np.random.choice(ss.index, a.segs - len(pick), replace=False).tolist()
            pick += [g for g in rest if g not in pick]
        rows, lab = [], []
        for j, g in enumerate(pick):
            rows += np.random.choice(idx[g], a.k, replace=len(idx[g]) < a.k).tolist()
            lab += [j] * a.k
        lab = torch.tensor(lab)
        sp = ss.loc[pick]
        s0, s1 = torch.tensor(sp.s0.values), torch.tensor(sp.s1.values)
        overlap = (s0[:, None] < s1[None, :]) & (s0[None, :] < s1[:, None])
        loss, n_neg = contrast(net, to_tensor(img[rows], dev, aug=True), lab, overlap[lab][:, lab], dev)
        return loss, f"{len(alive)} alive, {n_neg} neg pairs"


if __name__ == "__main__":
    main()
