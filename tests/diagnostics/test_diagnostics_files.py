"""Check the diagnostics files in this folder follow the rules in its README."""

import re
from pathlib import Path

import pytest

from .. import DEVICE_KINDS
from .. import diagnostics_to_site
from .. import load_diagnostics

FILES = sorted(Path(__file__).parent.glob("*.json"))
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


ZAPPI = {"deviceClass": "ZAPPI", "sno": 10000021, "zmo": 1}
EDDI = {"deviceClass": "EDDI", "sno": 10000001, "sta": 1}


@pytest.mark.parametrize(
    "download",
    [
        pytest.param({"data": {"devices": [EDDI, ZAPPI]}}, id="minimal"),
        pytest.param(
            {
                "home_assistant": {"version": "2026.12.2"},
                "custom_components": {},
                "integration_manifest": {"domain": "myenergi"},
                "setup_times": {},
                "data": {"devices": [EDDI, ZAPPI]},
                "issues": [],
            },
            id="full download",
        ),
        pytest.param(
            {"data": {"10000001": EDDI, "10000021": ZAPPI}}, id="older release"
        ),
    ],
)
def test_loader_reads_every_download_shape(download: dict) -> None:
    """A diagnostics download works as it is, with or without its other sections.

    Only `data` is needed. Older releases key the devices by serial.
    """
    site = diagnostics_to_site(download)

    assert site["devices"][0] == {"eddi": [EDDI]}
    assert site["devices"][3] == {"zappi": [ZAPPI]}
    assert [item["val"] for item in site["keys"]["H10000000"]] == [
        "Test Eddi 1",
        "Test Zappi 1",
        "Test Site",
    ]
