"""The terminal in its own desktop window: the same local page, in the system's web view."""
from __future__ import annotations

import sys
import threading
import time
from urllib.parse import quote


class Bridge:
    """The one thing the page may ask the window for: another chart window."""

    def __init__(self, url: str):
        self._url = url

    def popout(self, symbol: str) -> None:
        import webview
        webview.create_window(f"{symbol} · Countersign"[:60], f"{self._url}/?chart={quote(str(symbol)[:80], safe='')}", width=900, height=640)


def run(server, url: str) -> int:
    try:
        import webview
    except ImportError:
        print("The desktop window needs one more package. Install Countersign with the desktop extra (docs/setup.md), or leave out --window.")
        return 1
    t = threading.Thread(target=server.run, daemon=True, name="countersign-server")
    t.start()
    while not server.started:
        if not t.is_alive():
            print("Countersign couldn't start. Is another copy running on this port?", file=sys.stderr)
            return 1
        time.sleep(0.05)
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.create_window("Countersign", url, js_api=Bridge(url), width=1600, height=1000, min_size=(1100, 700))
    webview.start(private_mode=False)          # keep the layout between runs
    server.should_exit = True
    t.join(5)
    return 0
