"""Basalt Manager — portable Windows desktop launcher, updater, profile wizard & monitor for Basalt."""
from __future__ import annotations

from .core import state

APP_NAME = state.APP_NAME
APP_VERSION = state.APP_VERSION


def main() -> None:
    from .app import main as _main

    _main()


__all__ = ["APP_NAME", "APP_VERSION", "main"]
