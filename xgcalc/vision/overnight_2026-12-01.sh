#!/bin/zsh
# 2026-12-01 overnight, HD TMU game: rink map from the broadcast (broadcast_track.py), all three
# periods side by side (~1 h), then a drawn check sheet per period. Hard stop 8:15 AM ET.
cd ~/Desktop/projects/xgcalc/vision
G=2026-10-23_vs_TMU_hd; O=out/$G; LOG=$O/run_2026-12-01.log; PY=.venv/bin/python; D=~/Movies/uoft/$G
export FRAME_W=1920 FRAME_H=1080
wait_until() { while [ "$(date +%H%M)" != "$1" ]; do sleep 20; done; }
wait_until ${START:-0200}
echo "== start $(date '+%Y-%m-%d %H:%M')" >> $LOG
( wait_until 0815; echo "== 8:15 stop" >> $LOG; pkill -f "broadcast_track.py" ) &
STOPPER=$!
PIDS=()
for p in 1 2 3; do
  ( caffeinate -i $PY broadcast_track.py $D/p$p.mp4 $O/period${p}_det.csv arenas/varsity_oua.json \
      $O/period${p}_bcam.npz > $O/bcam_p$p.log 2>&1; echo "-- P$p $(tail -1 $O/bcam_p$p.log) $(date +%H:%M)" >> $LOG ) &
  PIDS+=($!)
done
wait $PIDS        # only the periods, not the 8:15 stopper
echo "== done $(date +%H:%M)" >> $LOG
kill $STOPPER 2>/dev/null
