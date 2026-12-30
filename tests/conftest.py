"""Pytest configuration allowing standalone unit tests of custom_components/speediance."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parents[1]


def _load_submodule_without_ha_init() -> None:
    """Register lightweight package stubs so api.py and coordinator.py import cleanly without HA."""
    if "homeassistant" in sys.modules:
        return
    cc_pkg = types.ModuleType("custom_components")
    cc_pkg.__path__ = [str(ROOT / "custom_components")]
    sys.modules["custom_components"] = cc_pkg

    sp_pkg = types.ModuleType("custom_components.speediance")
    sp_pkg.__path__ = [str(ROOT / "custom_components" / "speediance")]
    sys.modules["custom_components.speediance"] = sp_pkg


_load_submodule_without_ha_init()
