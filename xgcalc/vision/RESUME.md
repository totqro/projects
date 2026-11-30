# Video tracking: where it stands (2026-11-17, ~6:10 PM ET)

Game: 2026-11-13 UofT at Lakehead. Videos are on the Desktop (all three periods);
tracker backup is in `~/Desktop/uoft hockey/11:13 @ Lakehead/`.

## Done, all three periods
- detection + tracking (`out/periodN_det.csv`), teams (`out/periodN_players.csv`)
- tracker aligned to video by faceoffs (`out/pN_shots.csv`, ~+-5 s; P3 only 9/25 faceoffs matched)
- rink map snapped to the calibrated camera (`out/periodN_cam.npz`): ~90% of frames, median 1-2 px
  off a real camera. End-zone views can still be a few feet off the paint (calibration from 16 hand marks).
- shot features (`out/periodN_feats.csv`) and the cross-period shot test (`shot_model.py`)

## Phase 1 result: positions + camera aim are not enough to find shots
Train on two periods, test on the third (threshold 0.6), vs random guesses with the same count:

| test | found (model / random) | proposals right (model / random) |
|---|---|---|
| P1 | 54% / 36% | 20% / 13% |
| P2 | 39% / 33% | 22% / 19% |
| P3 | 69% / 44% | 29% / 19% |

Better than chance, nowhere near usable. The map does say which end play is in
(camera on the shot's side for 19/22 P1 and 32/32 P2 shots), but nothing in
player positions marks *when* a shot happens within a spell of pressure.

## Phase 1b (2026-11-19): clip model on the user's 78 marked releases
`clip_embed.py` (R3D-18, Kinetics-400) every 0.5 s, `clip_model.py --crop`.
Found at 1.5 proposals per shot, all three periods (random ~8%):
best follow-crop + boosted 30/78 (38%); whole frame + positions 26/78 (33%);
whole frame alone 23/78 (29%). Two-thirds of releases score in the top 10%
of clips. Below the 50% bar; the 12 variants are within each other's noise
(a few shots either way per period), so one game cannot rank them. Full
table in `out/clip_results.txt`. Next lever is more games.

## Next (earlier plan, before the clip model)
1. Exact shot times: mark the release moment of each of the 86 shots on the video.
   Page built: `.venv/bin/python marker/serve_marks.py`, open http://localhost:8765.
   Marks save to `out/shot_marks.json` on every change (key "period-index" into
   `out/pN_shots.csv`; `release_s` is seconds into that period's video).
2. Learn the shot moment from the pixels: short clips around candidate moments
   through a pretrained video model, classifier on top, trained on the exact labels.
3. More tracked games with video.

## Bugs fixed this session (for context)
- `rink_map.py` reused `pos` (camera position) as the frame counter; read reference frames
  from the wrong period's video; references were bent hand-mark maps. All fixed.
- `camera_solve.py` solves pan/tilt/roll/zoom per frame directly (no warm start).

## Facts
- Fort William Gardens is 190 x 85; neutral zone is standard, the short part is at the ends.
- Camera fixed at about (-7, -72, 28) ft, rink-centre origin (`arenas/...json`).
- Tracker x sign matches the video's x (UofT shoots left in P1, right in P2).

## Adding games (2026-11-19)
Settings files for the four other tracked games are in `games/`. Videos go in
`~/Movies/uoft/<id>/p1.mp4`, `p2.mp4`, `p3.mp4` (Movies is not iCloud-synced).
1. `caffeinate -i .venv/bin/python run_game.py games/<id>.json > out/<id>.log 2>&1 &`
   (~2 h per game unattended; resumable; skips the rink map until the arena is calibrated)
2. `.venv/bin/python marker/serve_marks.py --game games/<id>.json` and mark releases.
3. Home games (Varsity Arena) need an arena calibration (`arenas/varsity.json`, hand marks
   on three wide frames + `calibrate_camera.py`) and a check that UofT is in white.
4. Then extend `clip_model.py` to train across games (it still reads the 11-13 files in `out/`).

## Alignment at Varsity (2026-11-20)
Varsity's camera never zooms in for faceoffs (median box height stays under ~110 px),
so the zoom-out match found 3/19 and 4/26 faceoffs on TMU, contradicting each other.
`align_tracker.py` now also takes `cam.npz`: skater speed on the rink, (1) lined up
against the tracker's run/stop pattern in 3-minute windows for a rough lag, then
(2) each faceoff pinned to the burst out of the draw near that lag. TMU P1: 12/19
matched, steady +4 to +10 s. Lakehead still matches mostly by zoom-outs. The tracker's
taps are treated as approximate: no single tap is trusted, and the marking page
window is now 20 s before to 10 s after the aligned tap. `run_game.py` now maps the
rink before aligning. `out/2026-10-23_vs_TMU/redo_align.sh` redoes TMU's alignment
when the 2026-11-20 run ends.

## Overnight 2026-11-21, 1:00-9:00 AM (`overnight_2026-11-21.sh`, log `out/2026-10-23_vs_TMU/overnight.log`)
- On-ice check now uses the rink map (`assign_teams.py --cam --arena`): feet inside the
  boards and box height 0.65-1.45x a 5.5 ft skater there; frame-bottom boxes and near-side
  tracks that never move are dropped. The colour check had kept 0-13% of near-board skaters
  (dark ice behind the glass) and counted the far bench.
- Refs at Varsity read "dark": torso saturation (`box_features.py` `sat`) splits them from
  TMU blue (`ref_sat` 18 in the home-game settings). Some UofT whites in shadow still go to ref.
- New: `pose_period.py` (YOLO11s-pose on each player crop, ~18 min/period),
  `pose_features.py` (wrist speed vs shoulders, reach, windup, crouch, turn, on the clip grid),
  `number_sheets.py` (biggest back views per track, to judge jersey numbers).
- `clip_model.py --game ID --pose [--labels tracker]`; tracker labels until TMU is marked.
- Evening's outputs kept in `out/2026-10-23_vs_TMU/before_1121/`.
- Lakehead 11-13 videos are no longer on this Mac (Desktop copies were replaced by TMU).
