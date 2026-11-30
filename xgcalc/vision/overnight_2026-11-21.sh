#!/bin/zsh
# Overnight run, 2026-11-21 1:00-9:00 AM ET (TMU game, out/2026-10-23_vs_TMU/):
#  1. keep the evening's outputs that change in before_1121/ for comparison
#  2. rebuild them: torso saturation, on-ice from the rink map (near boards in,
#     fans and benches out), refs by saturation, alignment, skater-following clips
#  3. new: body pose for every on-ice player, movement numbers, jersey-number sheets
#  4. compare old and new player counts; shot test with and without body movement
#     (tracker shot times as labels until the game is marked)
# Everything stops at 8:55 AM whatever state it is in; run_game.py resumes cleanly.
cd ~/Desktop/projects/xgcalc/vision
O=out/2026-10-23_vs_TMU
LOG=$O/overnight.log
PY=.venv/bin/python

wait_until() { while [ "$(date +%H%M)" != "$1" ]; do sleep 20; done; }
wait_until 0100
echo "== overnight start $(date '+%Y-%m-%d %H:%M')" >> $LOG

# hard stop at 8:55
( wait_until 0855; echo "== 8:55 stop $(date '+%H:%M')" >> $LOG; pkill -f "run_game.py games/2026-10-23_vs_TMU.json"; \
  pkill -f "clip_embed.py|pose_period.py|clip_model.py" ) &
STOPPER=$!

mkdir -p $O/before_1121
for p in 1 2 3; do
  for f in period${p}_feat.csv period${p}_players.csv period${p}_clipsF.npz period${p}_clipsF.log period${p}_feats.csv \
           p${p}_align.csv p${p}_shots.csv p${p}_poss.csv p${p}_changes.csv; do
    [ -e $O/$f ] && mv $O/$f $O/before_1121/
  done
done

$PY run_game.py games/2026-10-23_vs_TMU.json >> $LOG 2>&1

$PY - >> $LOG 2>&1 <<'EOF'
import pandas as pd, numpy as np
O = "out/2026-10-23_vs_TMU"
print("== players before / after (median per frame, p10-p90)")
for p in (1, 2, 3):
    for tag, path in (("before", f"{O}/before_1121/period{p}_players.csv"), ("after ", f"{O}/period{p}_players.csv")):
        try:
            d = pd.read_csv(path)
        except FileNotFoundError:
            continue
        per = d.groupby(["frame", "team"]).size().unstack(fill_value=0)
        s = "  ".join(f"{k} {per[k].median():.0f} ({per[k].quantile(.1):.0f}-{per[k].quantile(.9):.0f})" for k in per)
        near = f", near-board share {(d.Y < -30).mean():.0%}" if "Y" in d else ""
        print(f"P{p} {tag}: {len(d)} boxes, {d.tid.nunique()} tracks; {s}{near}")
EOF

echo "== shot test, tracker labels $(date '+%H:%M')" >> $LOG
$PY -W ignore clip_model.py --game 2026-10-23_vs_TMU --pose --labels tracker > $O/clip_results_pose_tracker.txt 2>&1
cat $O/clip_results_pose_tracker.txt >> $LOG
echo "== overnight done $(date '+%H:%M')" >> $LOG
kill $STOPPER 2>/dev/null
