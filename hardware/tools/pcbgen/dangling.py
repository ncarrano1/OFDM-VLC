"""Remove the copper a KiCad DRC flags as dangling (track_dangling, via_dangling), by uuid, editing the
.kicad_pcb text (removing many tracks through pcbnew can crash). Repeats DRC -> remove until nothing dangles,
because removing one stub can leave the next segment of a dead-end chain dangling.
Run:  python3 tools/pcbgen/dangling.py [board.kicad_pcb]"""
import json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = '/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli'
KINDS = ('track_dangling', 'via_dangling')


def drc(board):
    out = os.path.join(tempfile.mkdtemp(), 'drc.json')
    subprocess.run([CLI, 'pcb', 'drc', '--format', 'json', '--severity-all', '--refill-zones', '-o', out, board],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return json.load(open(out))


def remove_uuids(board, uuids):
    s = open(board).read(); out = []; i = 0; n = 0
    while True:
        ks = [x for x in (s.find('\n\t(segment', i), s.find('\n\t(via', i), s.find('\n\t(arc', i)) if x >= 0]
        if not ks:
            out.append(s[i:]); break
        k = min(ks); e = s.find('\n\t)', k + 1) + 3
        blk = s[k:e]; out.append(s[i:k])
        m = re.search(r'\(uuid "([^"]+)"\)', blk)
        if m and m.group(1) in uuids:
            n += 1
        else:
            out.append(blk)
        i = e
    open(board, 'w').write(''.join(out))
    return n


def main(board):
    total = 0
    for _ in range(20):
        d = drc(board)
        uu = {it['uuid'] for v in d.get('violations', []) if v['type'] in KINDS for it in v['items']
              if it['description'].startswith(('Track', 'Via', 'Arc'))}
        if not uu:
            break
        n = remove_uuids(board, uu)
        total += n
        print(f'removed {n} dangling items')
        if n == 0:
            break
    print(f'dangling cleanup done: {total} removed')
    return total


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', '..', 'ofdm_vlc.kicad_pcb'))
