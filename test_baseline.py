"""Safe legacy Baseline entry. Requires a separately approved protocol."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from main import main


if __name__ == "__main__":
    raise SystemExit(main(["run", "--config", str(ROOT / "configs/baseline.json"), "--baseline-only"]))
