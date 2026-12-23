"""phenom-translator (phnt): SEM studies (JSON) -> Thermo Scientific Phenom XL (PyPhenom) or Phenom Pure (Windows UI Automation), with checked results."""
__version__ = "2026.12.22.13"


def _installing() -> bool:
    """phnt's setup is replacing this installation's files (installer/phnt.nsi writes phnt-installing next to its
    Python's folder for that minute): a phnt started meanwhile ends at once, before loading anything that would hold
    a file the setup is writing (2026-12-02: "Error opening file for writing: ...\\_bz2.pyd", the Claude app having
    started its server again over SSH). A marker older than 15 minutes is a setup that did not finish: ignored."""
    import os
    import sys
    import time
    try:
        return time.time() - os.path.getmtime(os.path.join(os.path.dirname(sys.prefix), "phnt-installing")) < 900
    except OSError:
        return False


if _installing():
    import sys as _sys
    _sys.stderr.write("phnt is being updated on this PC: try again in a minute\n")
    raise SystemExit(75)
