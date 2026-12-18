#!/bin/sh
# Rebuild the PCB from the schematic netlist.  Usage: tools/pcbgen/build_pcb.sh [place|fanout|maze|route|finish|post|all]
# pcbnew rewrites ofdm_vlc.kicad_pro on save, so the project rules are re-applied after every KiCad-python stage.
set -e
cd "$(dirname "$0")/../.."
KPY=/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/3.9/bin/python3
CLI=/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli
FR=$HOME/.kicad-mcp/freerouting.jar
W=${PCBWORK:-/tmp/ofdm_vlc_pcb}; mkdir -p "$W"
B=ofdm_vlc.kicad_pcb
q() { grep -v "assert\|traits\|memory leak" || true; }
finish() {
  # finish what the autorouter left open: maze router with rip-up, then let Freerouting re-route what was ripped
  for it in 1 2 3; do
    $CLI pcb drc $B --refill-zones -o "$W/drc_r.rpt" >/dev/null 2>&1 || true
    nopen=$(grep -c "^\[unconnected_items\]" "$W/drc_r.rpt" || true)
    echo "pass $it: $nopen open connections"
    [ "$nopen" = 0 ] && break
    $KPY tools/pcbgen/dump.py $B "$W/l.json" 2>&1 | q
    python3 tools/pcbgen/maze.py "$W/l.json" "$W/drc_r.rpt" "$W/left.json" --width 'VBUS=0.5' 'Net-(J1-SHIELD)=0.3' '+3V3=0.3' 'GND=0.3' \
        --ripup --core /MCU/ADC_CLK /MCU/PD_DC /MCU/ADC_D0 /MCU/ADC_D1 /MCU/ADC_D2 | grep -v "^routed"
    $KPY tools/pcbgen/apply.py $B "$W/left.json" 2>&1 | q; python3 tools/pcbgen/setup_project.py $B
    $KPY tools/pcbgen/route.py export $B "$W/r2.dsn" 2>&1 | q
    java -jar "$FR" -de "$W/r2.dsn" -do "$W/r2.ses" -mp 30 -mt 1 > "$W/fr2.log" 2>&1
    $KPY tools/pcbgen/route.py import $B "$W/r2.ses" 2>&1 | q; python3 tools/pcbgen/setup_project.py $B
  done
}
stage=${1:-all}
if [ "$stage" = place ] || [ "$stage" = all ]; then
  $CLI sch export netlist ofdm_vlc.kicad_sch -o tools/pcbgen/ofdm_vlc.net >/dev/null
  $KPY tools/pcbgen/make_board.py 2>&1 | q; python3 tools/pcbgen/setup_project.py $B
  cp $B "$W/place.kicad_pcb"
fi
if [ "$stage" = fanout ] || [ "$stage" = all ]; then
  cp "$W/place.kicad_pcb" $B
  $KPY tools/pcbgen/fanout.py 2>&1 | q; python3 tools/pcbgen/setup_project.py $B
  cp $B "$W/fanout.kicad_pcb"
fi
if [ "$stage" = maze ] || [ "$stage" = all ]; then
  cp "$W/fanout.kicad_pcb" $B
  $KPY tools/pcbgen/dump.py $B "$W/m.json" 2>&1 | q
  python3 tools/pcbgen/maze.py "$W/m.json" none "$W/maze.json" --pairs tools/pcbgen/prerouted.json --lock
  $KPY tools/pcbgen/apply.py $B "$W/maze.json" 2>&1 | q; python3 tools/pcbgen/setup_project.py $B
  cp $B "$W/maze.kicad_pcb"
fi
if [ "$stage" = route ] || [ "$stage" = all ]; then
  cp "$W/maze.kicad_pcb" $B
  $KPY tools/pcbgen/route.py export $B "$W/r.dsn" 2>&1 | q
  java -jar "$FR" -de "$W/r.dsn" -do "$W/r.ses" -mp ${PASSES:-60} -mt 1 > "$W/fr.log" 2>&1
  grep -E "Auto-routing stage completed" "$W/fr.log" | sed 's/.*INFO *//'
  $KPY tools/pcbgen/route.py import $B "$W/r.ses" 2>&1 | q; python3 tools/pcbgen/setup_project.py $B
  finish
  cp $B "$W/routed.kicad_pcb"
fi
if [ "$stage" = finish ]; then
  finish
  cp $B "$W/routed.kicad_pcb"
fi
if [ "$stage" = post ] || [ "$stage" = all ]; then
  cp "$W/routed.kicad_pcb" $B
  $KPY tools/pcbgen/post.py 2>&1 | q; python3 tools/pcbgen/setup_project.py $B
fi
