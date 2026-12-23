"""Test that every file pins the same pymyenergi version."""

import json
import re
from pathlib import Path

REPO = Path(__file__).parents[2]
PIN = re.compile(r"pymyenergi==([\w.]+)")


def test_pymyenergi_pin_is_the_same_everywhere():
    """CI tests the pymyenergi version that users install."""
    manifest = json.loads(
        (REPO / "custom_components" / "myenergi" / "manifest.json").read_text()
    )
    (installed,) = PIN.findall("\n".join(manifest["requirements"]))

    for path in ("requirements_test.txt", ".github/workflows/tests.yaml"):
        pins = PIN.findall((REPO / path).read_text())

        assert pins, f"{path} has no pymyenergi pin"
        assert set(pins) == {installed}, f"{path} differs from manifest.json"
