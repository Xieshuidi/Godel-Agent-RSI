"""Backward-compatible offline test entry. Never contacts the upstream API."""

import sys
import unittest
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
    suite = unittest.defaultTestLoader.loadTestsFromName("test_offline.ProxyTests")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
