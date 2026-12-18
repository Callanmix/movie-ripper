from pathlib import Path
import re

SCRIPT_PATH = Path(__file__).resolve().parents[1] / 'worker-status.sh'
SCRIPT_TEXT = SCRIPT_PATH.read_text(encoding='utf-8')

assert 'Disc ready for rip:' in SCRIPT_TEXT

ready_re = re.compile(r'^Disc ready for rip: (.+?) on (\S+)(?: \(.*\))?$')


def test_live_title_matches_runtime_log_lines():
    basic = 'Disc ready for rip: FROSTY on /dev/sr1'
    with_run = 'Disc ready for rip: Teenage_Mutant_Ninja_Turtles on /dev/sr0 (run 20261006_161448, logs: /tmp/test)'

    assert ready_re.match(basic) is not None
    assert ready_re.match(with_run) is not None
    assert ready_re.match(with_run).group(1) == 'Teenage_Mutant_Ninja_Turtles'
