"""Open the Pi panel from the local desktop's applications menu."""

import os
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path

PANEL = "http://127.0.0.1:8080/"


def desktop_ticket():
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(3)
            client.connect("/run/pi-control/desktop-login.sock")
            with client.makefile("rb") as stream:
                ticket = stream.readline(64).strip()
            if re.fullmatch(rb"[A-Za-z0-9_-]{43}", ticket):
                return ticket.decode("ascii")
    except OSError:
        pass
    return None


def main():
    ticket = desktop_ticket()
    if not ticket:
        subprocess.run(["xdg-open", PANEL], check=True)
        return
    # Keep the ticket out of process listings. Only the desktop account can
    # read this temporary redirect, including while the browser starts.
    with tempfile.NamedTemporaryFile(mode="w", suffix=".html", dir=os.getenv("XDG_RUNTIME_DIR")) as page:
        page.write(f'<!doctype html><meta name="referrer" content="no-referrer">'
                   f'<meta http-equiv="refresh" content="0;url={PANEL}#desktop-ticket={ticket}">')
        page.flush()
        subprocess.run(["xdg-open", Path(page.name).as_uri()], check=True)
        time.sleep(30)


if __name__ == "__main__":
    main()
