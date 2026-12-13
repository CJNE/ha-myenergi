"""Tests for the Claude Code hooks in .claude/hooks/."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
RUFF_HOOK = REPO / ".claude" / "hooks" / "ruff_format.py"

pytestmark = pytest.mark.skipif(
    shutil.which("ruff", path=str(Path(sys.executable).parent)) is None,
    reason="ruff is not installed",
)


def run_hook(file_path: Path) -> subprocess.CompletedProcess:
    """Run the hook the way Claude Code does after an Edit."""
    event = {"tool_name": "Edit", "tool_input": {"file_path": str(file_path)}}
    return subprocess.run(
        [sys.executable, str(RUFF_HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env={"CLAUDE_PROJECT_DIR": str(REPO), "PATH": str(Path(sys.executable).parent)},
        check=False,
    )


def test_ruff_hook_formats_edited_python_file(tmp_path: Path) -> None:
    """The hook formats a badly formatted Python file and reports success."""
    source = tmp_path / "example.py"
    source.write_text("x = {  'a':1 }\n")

    result = run_hook(source)

    assert result.returncode == 0, result.stderr
    assert source.read_text() == 'x = {"a": 1}\n'


def test_ruff_hook_reports_errors_it_cannot_fix(tmp_path: Path) -> None:
    """Lint errors ruff can't fix go back to Claude with exit code 2."""
    source = tmp_path / "example.py"
    source.write_text("print(undefined_name)\n")

    result = run_hook(source)

    assert result.returncode == 2
    assert "undefined_name" in result.stderr


def test_ruff_hook_ignores_other_files(tmp_path: Path) -> None:
    """Files that aren't Python are left alone."""
    notes = tmp_path / "notes.md"
    notes.write_text("x = {  'a':1 }\n")

    result = run_hook(notes)

    assert result.returncode == 0
    assert notes.read_text() == "x = {  'a':1 }\n"
