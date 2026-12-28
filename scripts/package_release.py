"""Create a clean, secret-free release archive from the Git repository.

Guarantees local `config.json` (API keys), `browser_profile/` (MiHoYo cookies),
`logs/`, and `.venv/` are NEVER included in any release package.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_NAMES = {"config.json", "user_prompts.json", ".env"}
FORBIDDEN_PREFIXES = ("browser_profile/", "logs/", ".venv/")


def main() -> int:
    release_dir = ROOT / "release"
    release_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_zip = release_dir / f"StarRailFlashCUA_{ts}.zip"

    # Verify no forbidden files are tracked by Git
    tracked = subprocess.check_output(
        ["git", "ls-files"], cwd=ROOT, text=True, encoding="utf-8"
    ).splitlines()
    for path in tracked:
        if path in FORBIDDEN_NAMES or path.startswith(FORBIDDEN_PREFIXES):
            print(f"[BLOCKED] Secret or local runtime file is tracked in Git: {path}")
            return 1

    subprocess.check_call(
        ["git", "archive", "--format=zip", "--prefix=StarRailFlashCUA/", "-o", str(out_zip), "HEAD"],
        cwd=ROOT,
    )
    print(f"Release archive created cleanly (zero secrets): {out_zip}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
