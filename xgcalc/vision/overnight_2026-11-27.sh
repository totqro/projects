#!/bin/zsh
# 2026-11-27 from 2:00 AM ET, HD TMU game. Hard stop 11:55.
# 1. reid_crops.py   player + ref crops per track segment, all periods (~5 min)
# 2. reid_train.py   look-alike model on the game's own tracks, 3000 steps on the GPU (~20-30 min)
# 3. team_fix.py     us / them / ref re-checked per segment -> periodN_players_fixed.csv, teamfix_pN.jpg
# 4. id_propagate.py link settings sweep with the look-alike (holdout scores in the log)
# 5. id_assign.py    names from reads + look-alikes within shifts -> ids2_pN.csv, toi_pN.csv
# 6. shot model again with the fixed teams, in out/2026-10-23_vs_TMU_hd_fixed (originals untouched)
# Uses the HD cuts in ~/Movies/uoft/2026-10-23_vs_TMU_hd.
cd ~/Desktop/projects/xgcalc/vision
G=2026-10-23_vs_TMU_hd; O=out/$G; F=out/${G}_fixed; LOG=$O/reid.log; PY=.venv/bin/python
D=~/Movies/uoft/$G
BK="$HOME/Desktop/uoft hockey/10:23 vs TMU/2026-10-23_UofT_vs_TMU_backup.json"
wait_until() { while [ "$(date +%H%M)" != "$1" ]; do sleep 20; done; }
wait_until 0200
echo "== start $(date '+%Y-%m-%d %H:%M')" >> $LOG
( wait_until 1155; echo "== 11:55 stop" >> $LOG
  pkill -f "reid_crops.py|reid_train.py|team_fix.py|id_propagate.py|id_assign.py|pose_features.py|clip_model.py" ) &
STOPPER=$!
if ! { [ -s $D/p1.mp4 ] && [ -s $D/p2.mp4 ] && [ -s $D/p3.mp4 ]; }; then
  echo "== HD period cuts missing in $D; nothing run" >> $LOG; kill $STOPPER; exit 0
fi
for p in 1 2 3; do
  [ -s $O/reid_p$p.npz ] && continue
  echo "-- crops P$p $(date +%H:%M)" >> $LOG
  caffeinate -i $PY reid_crops.py $D/p$p.mp4 $O/period${p}_players.csv $O/reid_p$p.npz >> $LOG 2>&1
done
echo "-- train $(date +%H:%M)" >> $LOG
caffeinate -i $PY reid_train.py $O --periods 1 2 3 --steps 3000 2>&1 | grep -v -i warn >> $LOG
for p in 1 2 3; do
  echo "-- teams P$p $(date +%H:%M)" >> $LOG
  $PY team_fix.py $O/period${p}_players.csv $O/reid_emb_p$p.npz $O/period${p}_players_fixed.csv \
    --sheet $O/teamfix_p$p.jpg --crops $O/reid_p$p.npz 2>&1 | grep -v -i warn >> $LOG
done
for p in 1 2 3; do
  for g in 2 4; do for w in 0 2 5; do for m in -1 0.3 0.5; do
    echo "-- links P$p gap $g app_w $w sim_min $m" >> $LOG
    $PY id_propagate.py $O/period${p}_players_fixed.csv $O/numbers_read2_p$p.csv $O/period${p}_pose.npz $O/p${p}_changes.csv \
      /dev/null --emb $O/reid_emb_p$p.npz --max-gap $g --app-w $w --sim-min $m 2>&1 | grep -v -i warn >> $LOG
  done; done; done
done
for p in 1 2 3; do
  echo "-- names P$p $(date +%H:%M)" >> $LOG
  $PY id_assign.py $O/period${p}_players_fixed.csv $O/numbers_read2_p$p.csv $O/period${p}_pose.npz "$BK" \
    $O/p${p}_changes.csv $O/reid_emb_p$p.npz $O/ids2_p$p.csv --toi $O/toi_p$p.csv 2>&1 | grep -v -i warn >> $LOG
done
echo "-- shot model with fixed teams $(date +%H:%M)" >> $LOG
mkdir -p $F
for p in 1 2 3; do
  for f in period${p}_clips.npz period${p}_clipsF.npz period${p}_pose.npz p${p}_shots.csv; do
    ln -sf $PWD/$O/$f $F/$f
  done
  cp $O/period${p}_players_fixed.csv $F/period${p}_players.csv
  $PY -W ignore pose_features.py $F/period${p}_pose.npz $F/period${p}_players.csv $F/period${p}_clips.npz \
    $F/period${p}_posef.npz >> $LOG 2>&1
done
$PY -W ignore clip_model.py --game ${G}_fixed --pose --labels tracker > $F/clip_results_pose_tracker.txt 2>&1
echo "   (results in $F/clip_results_pose_tracker.txt; before: $O/clip_results_pose_tracker.txt)" >> $LOG
echo "== done $(date +%H:%M)" >> $LOG
kill $STOPPER 2>/dev/null
