#!/bin/bash
# End-to-end check of the vim keys and the Files tab, on throwaway sessions only.
cd "$(dirname "$0")/.."; D=tools/drive.sh
rows() { $D cap | cut -c1-40 | grep -o "ZZFIXTURE [0-9]*" | tr -d 'A-Z ' | tr '\n' ' '; echo; }
foot() { $D cap | tail -2 | head -1 | cut -c1-40; }
ex() { $D type ":$1"; WAIT=${2:-2} $D keys Enter; }
rm -f /tmp/adtest-state.json; tools/fixtures.sh clean; tools/fixtures.sh make 12
$D start >/dev/null; $D keys /; $D type zzfix; $D keys Enter
echo "start:            $(rows)"
$D keys 3 j; WAIT=2 $D keys d d;          echo "3j dd  (-4):      $(rows) | $(foot)"
$D keys u;                                echo "u:                $(rows) | $(foot)"
$D keys g g; WAIT=2 $D keys 2 d d;        echo "gg 2dd (-1,2):    $(rows)"
$D keys G; WAIT=2 $D keys d k;            echo "G dk (-11,12):    $(rows)"
$D keys g g; $D keys V; $D keys j; echo "visual:           $(foot)"; WAIT=2 $D keys d; echo "V j d (-3,4):     $(rows)"
ex "2,3d";                                echo ":2,3d (-6,7):     $(rows)"
ex "g/fixture 9/d";                       echo ":g/fixture 9/d:   $(rows)"
$D keys g g; ex "d 2";                    echo ":d 2 (-5,8):      $(rows)"
$D keys m; $D keys r; $D keys C-u; $D type "ZZFIXTURE 77 renamed"; $D keys Enter; echo "m + r:            $(rows) | $($D cap | cut -c1-40 | grep -c '★')"
$D keys y y;                              echo "yy:               $(tmux -L adtest show-buffer | cut -c1-70)"
$D keys q;                                echo "q:                $(foot)"
ex "bogus" 1;                             echo ":bogus:           $(foot)"
$D keys Enter; sleep 1;                   echo "Enter opens:      $($D panes | grep -c 'key=claude:0000')"
$D keys M-0; ex "qa" 1;                   echo ":qa:              $(foot)"
ex "close 1" 1; ex "only" 1;              echo ":close 1 :only:   $($D panes | grep -c slot=) window(s), busy=$($D panes | grep -c 'key=[a-z]')"
$D keys C-w; $D keys v;                   echo "^W v:             $($D panes | grep -c slot=) windows"
ex "%d";                                  echo ":%d:              [$(rows)] | $(foot)"
echo "files left: $(ls ~/.claude/projects/-tmp-adeck-test | wc -l)"
echo "== Files tab"
mkdir -p /tmp/adeck-test/sub; echo hello > /tmp/adeck-test/a.txt; echo x > /tmp/adeck-test/.hidden; echo y > /tmp/adeck-test/sub/b.py
$D keys Escape; ex "Ex /tmp/adeck-test" 1; $D cap | cut -c1-40 | sed -n 5,10p
$D keys g h; echo "gh:               $($D cap | cut -c1-40 | grep -c hidden)"
$D keys G; WAIT=3 $D keys Enter;          echo "Enter on a.txt:   $($D panes | grep 'key=edit' | cut -d' ' -f3-4,6)"
tmux -L adtest capture-pane -p -t deck | head -1
$D keys M-0; $D keys g g; $D keys l;      echo "l into sub:       $($D cap | cut -c1-40 | sed -n 6,7p | tr '\n' '|')"
$D keys -;                                echo "- up:             $($D cap | cut -c1-40 | sed -n 6p)"
ex "e sub/b.py" 3;                        echo ":e sub/b.py:      $($D panes | grep -c 'key=edit')"
$D keys M-0; $D keys d;                   echo "d in files:       $(foot)"
$D keys g t;                              echo "gt:               $($D cap | cut -c1-40 | sed -n 6p)"
ex "qa!" 1;                               echo ":qa!:             $(tmux -L adtest ls 2>&1 | cut -c1-30)"
$D stop; tools/fixtures.sh clean; rm -f /tmp/adtest-state.json
