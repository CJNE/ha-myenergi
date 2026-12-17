"""Claude Code hook: run ruff on each Python file Claude edits.

Registered as a PostToolUse hook in .claude/settings.json. It fixes what ruff
can fix and formats the file, so CI's `ruff check` and `ruff format --check`
pass. Lint errors ruff can't fix are shown to Claude (exit code 2) so it fixes
them. If ruff isn't installed, the hook does nothing.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def find_ruff(project_dir: Path) -> str | None:
    """Prefer the project's virtualenv, which has the pinned ruff version."""
    for name in ("bin/ruff", "Scripts/ruff.exe"):
        candidate = project_dir / ".venv" / name
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ruff")


def main() -> int:
    event = json.load(sys.stdin)
    file_path = event.get("tool_input", {}).get("file_path", "")
    if not file_path.endswith(".py") or not Path(file_path).is_file():
        return 0

    project_dir = Path(os.environ.get("CLAUDE_PROJECT_DIR", Path.cwd()))
    ruff = find_ruff(project_dir)
    if ruff is None:
        return 0

    subprocess.run([ruff, "check", "--fix", "--quiet", file_path], cwd=project_dir)
    subprocess.run([ruff, "format", "--quiet", file_path], cwd=project_dir)
    result = subprocess.run(
        [ruff, "check", "--quiet", file_path],
        cwd=project_dir,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(result.stdout + result.stderr, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
