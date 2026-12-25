"""Persist offline test evidence, distinct from research experiment records."""

import argparse
import json
import sys
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
from solver_versioning import json_bytes, now, write_new


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--containers", action="store_true")
    args = parser.parse_args()
    suite = unittest.TestSuite()
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        if args.containers or path.stem != "test_containers":
            suite.addTests(unittest.defaultTestLoader.loadTestsFromName(path.stem))
    started = time.monotonic()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    record = {
        "kind": "offline_engineering_verification", "formal_result": False, "time": now(),
        "tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
        "skipped": len(result.skipped), "seconds": time.monotonic() - started,
        "successful": result.wasSuccessful(),
        "failure_details": [(test.id(), details) for test, details in result.failures],
        "error_details": [(test.id(), details) for test, details in result.errors],
        "real_api_requests_sent_by_tests": 0,
    }
    if args.containers:
        import test_containers
        record["actual_worker_inspection"] = test_containers.ContainerTests.runner.last_inspection
    path = ROOT / "results/experiment_logs" / ("offline_checks_" + uuid.uuid4().hex) / "verification.json"
    write_new(path, json_bytes(record))
    print(path)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
