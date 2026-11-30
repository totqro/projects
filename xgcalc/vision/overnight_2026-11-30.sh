#!/bin/zsh
# 2026-11-30, 2:00-8:00 AM ET (hard stop 8:15), HD TMU game: make the player IDs work.
# 1. team_fix.py    colour decided per track piece, then checked by the look-alike model (v1)
#                   -> periodN_players_fixed2.csv, teamfix2_pN.jpg                     (~5 min)
# 2. number_read.py up to 40 back views per piece, 0.1 s apart, smaller players
#                   -> numbers_read3_pN.csv (+ _views.csv); id_propagate for coverage  (~40 min)
# 3. reid_crops.py  larger crops, 160x80 -> reid160_pN.npz                            (~6 min)
# 4. reid_train.py  look-alike v2, taught by the number reads, 3 times with one period's reads
#                   held out; each held-out period is then named by id_assign.py with the model
#                   that never saw its reads -> ids3h_pN.csv, toi3h_pN.csv (honest)    (~3 h)
# 5. reid_train.py  final v2 on every read, then id_assign -> ids3_pN.csv, toi3_pN.csv (~1 h)
cd ~/Desktop/projects/xgcalc/vision
G=2026-10-23_vs_TMU_hd; O=out/$G; LOG=$O/run_2026-11-30.log; PY=.venv/bin/python
D=~/Movies/uoft/$G
BK="$HOME/Desktop/uoft hockey/10:23 vs TMU/2026-10-23_UofT_vs_TMU_backup.json"
wait_until() { while [ "$(date +%H%M)" != "$1" ]; do sleep 20; done; }
wait_until 0200
echo "== start $(date '+%Y-%m-%d %H:%M')" >> $LOG
( wait_until 0815; echo "== 8:15 stop" >> $LOG
  pkill -f "team_fix.py|number_read.py|reid_crops.py|reid_train.py|id_propagate.py|id_assign.py" ) &
STOPPER=$!
if ! { [ -s $D/p1.mp4 ] && [ -s $D/p2.mp4 ] && [ -s $D/p3.mp4 ]; }; then
  echo "== HD period cuts missing in $D; nothing run" >> $LOG; kill $STOPPER; exit 0
fi
q() { grep -v -i warn >> $LOG; }

for p in 1 2 3; do
  echo "-- 1 teams P$p $(date +%H:%M)" >> $LOG
  $PY team_fix.py $O/period${p}_players.csv $O/reid_emb_p$p.npz $O/period${p}_players_fixed2.csv \
    --feat $O/period${p}_feat.csv --us light --ref-sat 18 --sheet $O/teamfix2_p$p.jpg --crops $O/reid_p$p.npz 2>&1 | q
done
for p in 1 2 3; do
  echo "-- 2 numbers P$p $(date +%H:%M)" >> $LOG
  caffeinate -i $PY number_read.py $D/p$p.mp4 $O/period${p}_players_fixed2.csv $O/period${p}_pose.npz "$BK" \
    $O/p${p}_changes.csv $O/numbers_read3_p$p.csv --views 40 --gap 0.1 --min-torso 35 2>&1 | q
  $PY id_propagate.py $O/period${p}_players_fixed2.csv $O/numbers_read3_p$p.csv $O/period${p}_pose.npz \
    $O/p${p}_changes.csv /dev/null 2>&1 | q
done
for p in 1 2 3; do
  [ -s $O/reid160_p$p.npz ] && continue
  echo "-- 3 crops P$p $(date +%H:%M)" >> $LOG
  caffeinate -i $PY reid_crops.py $D/p$p.mp4 $O/period${p}_players_fixed2.csv $O/reid160_p$p.npz --size 160x80 2>&1 | q
done
TR=(--crops-name reid160 --reads numbers_read3 --players players_fixed2)
for h in 3 2 1; do
  echo "-- 4 train, P$h reads held out $(date +%H:%M)" >> $LOG
  caffeinate -i $PY reid_train.py $O --hold $h --steps 5000 --tag _h$h $TR 2>&1 | q
  echo "-- 4 names P$h with the model that never saw its reads $(date +%H:%M)" >> $LOG
  $PY id_assign.py $O/period${h}_players_fixed2.csv $O/numbers_read3_p$h.csv $O/period${h}_pose.npz "$BK" \
    $O/p${h}_changes.csv $O/reid_emb_h${h}_p$h.npz $O/ids3h_p$h.csv --toi $O/toi3h_p$h.csv 2>&1 | q
done
echo "-- 5 train on every read $(date +%H:%M)" >> $LOG
caffeinate -i $PY reid_train.py $O --steps 6000 --tag _v2 $TR 2>&1 | q
for p in 1 2 3; do
  echo "-- 5 names P$p $(date +%H:%M)" >> $LOG
  $PY id_assign.py $O/period${p}_players_fixed2.csv $O/numbers_read3_p$p.csv $O/period${p}_pose.npz "$BK" \
    $O/p${p}_changes.csv $O/reid_emb_v2_p$p.npz $O/ids3_p$p.csv --toi $O/toi3_p$p.csv 2>&1 | q
done
echo "== done $(date +%H:%M)" >> $LOG
kill $STOPPER 2>/dev/null
