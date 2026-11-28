"""Application entry point for Akko Verge S9 Studio GTK4/Libadwaita GUI."""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio

from .. import APP_ID
from .window import AkkoMainWindow


class AkkoStudioApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self._window: AkkoMainWindow | None = None

    def do_activate(self) -> None:
        if self._window is None:
            self._window = AkkoMainWindow(self)
        self._window.present()


def main(argv: list[str] | None = None) -> int:
    app = AkkoStudioApp()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
