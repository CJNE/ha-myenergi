"""Check the files in tests/diagnostics/ follow the rules in its README."""

import re
from pathlib import Path

import pytest

from . import DEVICE_KINDS
from . import load_diagnostics

FILES = sorted(Path("tests/diagnostics").glob("*.json"))
NAME = re.compile(r"^(?:(?:eddi|harvi|libbi|zappi)\d+_?)+(?:__[a-z0-9_]+)?$")


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_file_follows_the_readme(path: Path) -> None:
    """The name matches its devices, serials are mock ones, and each is unique."""
    site = load_diagnostics(path.stem)
    devices = [
        device
        for group in site["devices"]
        for found in group.values()
        if isinstance(found, list)
        for device in found
    ]
    serials = [str(device["sno"]) for device in devices]

    assert NAME.match(path.stem)
    counts = {
        kind.lower(): sum(device["deviceClass"] == kind for device in devices)
        for kind in sorted(DEVICE_KINDS, key=str.lower)
    }
    devices_in_name = path.stem.split("__")[0]
    assert devices_in_name == "_".join(
        f"{kind}{count}" for kind, count in counts.items() if count
    )
    assert all(serial.startswith("1000") for serial in serials)
    assert len(set(serials)) == len(serials)
