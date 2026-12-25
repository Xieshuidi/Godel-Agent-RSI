"""Safe CLI. No API calls are made without a protocol-bound approval."""

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from agent_module import Agent, MODEL
from rsi_controller import Controller
from sandbox_runner import DockerRunner
from solver_versioning import PROJECT_ROOT as ROOT
from solver_versioning import SOLVER_PATH, WorkspaceLock, recover_run, sha256
from task_mgsm import load_split, study_data


def budget_status():
    with urllib.request.urlopen("http://127.0.0.1:18000/budget", timeout=5) as response:
        return json.load(response)


def validate_config(config):
    if config["model"] != MODEL or config["acceptance"] != "strict_validation_accuracy_improvement":
        raise ValueError("Unsupported model or acceptance protocol")
    keys = ("max_api_calls", "max_total_tokens",
            "max_output_tokens", "solver_output_tokens", "max_concurrent_requests",
            "request_timeout_seconds", "sample_timeout_seconds", "max_round_seconds",
            "max_experiment_seconds")
    if any(type(config.get(key)) is not int or config[key] <= 0 for key in keys):
        raise ValueError("All resource limits must be positive integers")
    if any(type(config.get(key)) is not int or config[key] < 0
           for key in ("max_iterations", "max_candidates")):
        raise ValueError("Iteration and candidate limits cannot be negative")
    if config["max_retries"] != 0:
        raise ValueError("Automatic retries are disabled")
    if config.get("feedback_mode", "full") not in ("full", "withheld"):
        raise ValueError("Unknown feedback mode")
    if config.get("feedback_mode") == "withheld" and config["max_iterations"] != 1:
        raise ValueError("The feedback ablation is restricted to the first proposal")
    if config["request_timeout_seconds"] > 60 or config["solver_output_tokens"] > config["max_output_tokens"]:
        raise ValueError("Request timeout or output limit exceeds supported bounds")


def assert_approval(config_path, config, status):
    if status["approved"] is not True or status["budget_blocked"]:
        raise RuntimeError("Proxy is unapproved or blocked. No API request was made.")
    if status["protocol_sha256"] != sha256(config_path.read_bytes()):
        raise RuntimeError("Proxy approval does not match the frozen protocol")
    for key in ("max_api_calls", "max_total_tokens", "max_output_tokens",
                "max_concurrent_requests", "max_experiment_seconds", "request_timeout_seconds"):
        if status[key] != config[key]:
            raise RuntimeError("Proxy and experiment limits differ")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Controlled Harness-level RSI")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status")
    run = sub.add_parser("run")
    run.add_argument("--config", type=Path, default=ROOT / "configs/smoke.json")
    run.add_argument("--baseline-only", action="store_true")
    recovery = sub.add_parser("recover")
    recovery.add_argument("run_id")
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "status":
        print(json.dumps(budget_status(), indent=2))
        return 0
    with WorkspaceLock(ROOT / "experiment_workspace/.controller.lock"):
        if args.command == "recover":
            state = recover_run(ROOT / "results", args.run_id, SOLVER_PATH)
            print(json.dumps(state))
            return 0
        config_path = args.config.resolve()
        config = json.loads(config_path.read_text(encoding="utf-8"))
        validate_config(config)
        status = budget_status()
        assert_approval(config_path, config, status)
        if status["api_calls"] != 0:
            raise RuntimeError("This approval has already been used. A fresh approved run is required.")
        manifest, directory = study_data(config)
        if config.get("study_id") and config.get("phase") != "validation":
            raise ValueError("Expected validation protocol")
        if (config.get("study_id") in ("course_v1", "course_v2")
                and (ROOT / ("results/experiment_logs/" + config["study_id"]
                             + "_final_started.json")).exists()):
            raise ValueError("Final testing has started")
        examples = load_split(manifest, directory, "validation")
        if config.get("initial_solver_sha256") != sha256(SOLVER_PATH.read_bytes()):
            raise ValueError("Initial Solver differs from the frozen protocol")
        subset = config.get("validation_subset")
        if config["formal"] and subset:
            raise ValueError("Formal runs cannot use the smoke subset")
        if subset:
            problems = sorted({row["problem_id"] for row in examples})[:subset["first_problem_count"]]
            examples = [row for row in examples if row["language"] in subset["languages"]
                        and row["problem_id"] in problems]
        actual_config = {
            **config, "protocol_sha256": sha256(config_path.read_bytes()),
            "initial_sha256": sha256(SOLVER_PATH.read_bytes()),
            "sample_ids": [row["id"] for row in examples],
            "approval_id": status["approval_id"], "baseline_only": args.baseline_only,
        }
        runner = DockerRunner(sample_timeout=config["sample_timeout_seconds"],
                              output_tokens=config["solver_output_tokens"])
        actual_config["worker_image_id"] = runner.image_id
        actual_config["worker_network"] = runner.network
        proposer = Agent(max_output_tokens=config["max_output_tokens"],
                         timeout=config["request_timeout_seconds"])
        if config.get("study_id"):
            proposer.goal_prompt += (
                "\nFor this study, use at most two model requests per question. "
                "When validation feedback is withheld, base the proposal only on the source. "
                "Never infer or invent validation outcomes.\n")
        if args.baseline_only:
            # Baseline-only must itself be in the approved frozen protocol.
            if config["max_iterations"] != 0:
                raise ValueError("Use a separately approved Baseline-only protocol")
        controller = Controller(SOLVER_PATH, ROOT / "results", actual_config, runner,
                                proposer, examples, budget_status=budget_status)
        runner.event = controller.store.event
        proposer.on_request = lambda **fields: controller.store.event("agent_request_prepared", **fields)
        linked = None
        if config.get("evaluation_mode") in ("course_continuation", "course_fifth"):
            sys.path.insert(0, str(ROOT / "scripts"))
            from verify_run import linked_origin
            linked = linked_origin(config)
            if linked["image"] != runner.image_id or linked["ids"] != actual_config["sample_ids"]:
                raise ValueError("Continuation environment changed")
            if "request" in linked:
                def verify_request(request):
                    if request != linked["request"]:
                        raise ValueError("Prepared proposal request changed")
                    controller.store.event("agent_request_prepared", request=request)
                proposer.on_request = verify_request
        store = controller.run(linked)
        print(json.dumps({"run_id": store.run_id, **store.state}))
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Stopped safely ({type(exc).__name__}). See the run event log.", file=sys.stderr)
        raise SystemExit(1)
