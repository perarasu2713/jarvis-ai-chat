"""One short line in the server terminal per answer / recording, so slow
steps are easy to spot ("Jarvis timing: ...")."""

import logging
import sys

log = logging.getLogger("openjarvis.timing")
if not log.handlers:
    _h = logging.StreamHandler(sys.stderr)
    _h.setFormatter(logging.Formatter("Jarvis timing: %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)
    log.propagate = False
