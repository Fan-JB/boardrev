"""Fetch the pinned upstream without overwriting an existing checkout."""
import subprocess
from pathlib import Path

REVISION = "acb1ed3a8c25cd4365cff95198885e46902b054d"
DEST = Path(__file__).resolve().parents[1] / "vendor/easyeda-eprj3-skill"


def main() -> int:
    if DEST.exists():
        result = subprocess.run(["git", "-C", str(DEST), "rev-parse", "HEAD"], capture_output=True, text=True)
        if result.returncode or result.stdout.strip() != REVISION:
            print(f"Official tool version mismatch. Expected {REVISION}; inspect {DEST}.")
            return 1
        result = subprocess.run(["git", "-C", str(DEST), "status", "--porcelain"], capture_output=True, text=True)
        if result.returncode or result.stdout.strip():
            print(f"Official tool has local changes; inspect {DEST}.")
            return 1
    else:
        subprocess.run(["git", "clone", "https://github.com/easyeda/easyeda-eprj3-skill.git", str(DEST)], check=True)
        subprocess.run(["git", "-C", str(DEST), "checkout", "--detach", REVISION], check=True)
    print(f"Official tool verified: {REVISION}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
