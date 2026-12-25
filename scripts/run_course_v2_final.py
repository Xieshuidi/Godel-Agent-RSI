"""Independent course_v2 holdout evaluation; no Agent or selection is performed."""
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import main
from sandbox_runner import DockerRunner, docker
from solver_versioning import WorkspaceLock, atomic_bytes, json_bytes, now, sha256, write_new
from task_mgsm import evaluate, load_split, study_data

PROXY = "godel_agent_sandbox-api-proxy-1"
CONFIG = ROOT / "configs/course_v2/final.json"
LOG = ROOT / "results/experiment_logs"
CONFIG_HASH = "539308811a74938ef9bc2cea5ce9a57499a398d1299c8ac12383ceffbc1c9f4f"


def append_event(path, event, **fields):
    record = {"time": now(), "event": event, **fields}
    with path.open("ab") as stream:
        stream.write(json.dumps(record, ensure_ascii=False).encode("utf-8") + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def inspect_proxy():
    state = json.loads(docker("inspect", PROXY))[0]
    host, config = state["HostConfig"], state["Config"]
    mounts = {m["Destination"]: m for m in state["Mounts"]}
    checks = {
        "non_root": config["User"] == "10001:10001",
        "read_only": host["ReadonlyRootfs"] and not host["Privileged"],
        "capabilities": "ALL" in host["CapDrop"] and not host["CapAdd"]
        and "no-new-privileges:true" in host["SecurityOpt"],
        "resources": (host["Memory"], host["NanoCpus"], host["PidsLimit"])
        == (536870912, 1000000000, 100),
        "mounts": set(mounts) == {"/config", "/ledger"} and len(state["Mounts"]) == 2
        and not mounts["/config"]["RW"] and mounts["/ledger"]["RW"],
        "networks": set(state["NetworkSettings"]["Networks"]) == {
            "godel-rsi-isolated", "godel_agent_sandbox_egress"},
        "loopback": host["PortBindings"] == {
            "8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18000"}]},
        "credential_configured": any(v.startswith("UPSTREAM_API_KEY=") and v.split("=", 1)[1]
                                     for v in config["Env"]),
    }
    if not all(checks.values()):
        raise RuntimeError("Proxy checks failed: " +
                           str([key for key, value in checks.items() if not value]))
    return {"checks": checks, "image": state["Image"], "at": now()}


def launch():
    os.chdir(ROOT)
    write_new(LOG / "course_v2_final_started.json", json_bytes({
        "time": now(), "protocol_sha256": CONFIG_HASH,
        "purpose": "Single-use final gate. Optimization is permanently closed.",
    }))
    data = CONFIG.read_bytes()
    if sha256(data) != CONFIG_HASH:
        raise ValueError("Frozen course_v2 final protocol changed")
    config = json.loads(data)
    main.validate_config(config)
    manifest, _ = study_data(config)
    rows = load_split(manifest, ROOT / "work/private/course_v2/mgsm", "test")
    run_id = "course_v2_final_" + uuid.uuid4().hex
    log = LOG / run_id
    log.mkdir(parents=True, exist_ok=False)
    checkpoint = ROOT / "results/checkpoints" / config["source_run_id"]
    for item in config["source_versions"]:
        path = checkpoint / item["version"] / "solver.py"
        if not path.exists() or sha256(path.read_bytes()) != item["sha256"]:
            raise ValueError("Frozen source missing or changed: " + item["version"])
    if docker("compose", "ps", "--status", "running", "-q", "api-proxy").strip():
        raise RuntimeError("Another proxy is running")

    active = ROOT / "configs/budget.approved.json"
    allocation = "course_v2_final_" + uuid.uuid4().hex
    approval = {key: config[key] for key in (
        "max_api_calls", "max_total_tokens", "max_output_tokens",
        "max_concurrent_requests", "request_timeout_seconds", "max_experiment_seconds")}
    approval.update(approved=True, approval_id=allocation, protocol_sha256=sha256(data),
                    issued=now(), basis="Standing user authorization for project API runs 2026-12-18")
    receipt = LOG / allocation
    receipt.mkdir(parents=True, exist_ok=False)
    write_new(receipt / "config.json", data)
    write_new(active, json_bytes(approval))
    write_new(log / "protocol.json", json_bytes({
        **config, "protocol_sha256": sha256(data), "run_id": run_id,
        "sample_ids": [row["id"] for row in rows],
    }))
    write_new(log / "state.json", json_bytes({"run_id": run_id, "status": "created"}))
    append_event(log / "events.jsonl", "created", source_run_id=config["source_run_id"],
                 versions=config["source_versions"], holdout=True)
    print(run_id, flush=True)
    try:
        docker("compose", "up", "-d", "--no-build", "--wait", "api-proxy", timeout=110)
        inspection = inspect_proxy()
        status = main.budget_status()
        main.assert_approval(CONFIG, config, status)
        if status["api_calls"] or status["approval_id"] != allocation:
            raise RuntimeError("Expected a fresh matching proxy ledger")
        write_new(receipt / "preflight.json", json_bytes({**inspection, "status": status}))
        append_event(log / "events.jsonl", "preflight", inspection=inspection)
        runner = DockerRunner(sample_timeout=config["sample_timeout_seconds"],
                              output_tokens=config["solver_output_tokens"])
        runner.event = lambda event, **fields: append_event(log / "events.jsonl", event, **fields)
        summary = []
        deadline = time.monotonic() + config["max_experiment_seconds"]
        for item in config["source_versions"]:
            version = item["version"]
            source = checkpoint / version / "solver.py"
            append_event(log / "events.jsonl", "version_started", version=version,
                         sha256=item["sha256"])
            result = evaluate(source, runner, rows,
                              min(deadline, time.monotonic() + config["max_round_seconds"]))
            if result["source_sha256"] != item["sha256"] or result["execution_errors"]:
                raise RuntimeError("Final evaluation integrity or execution failure: " + version)
            budget = main.budget_status()
            record = {"version": version, "sha256": item["sha256"],
                      "evaluation": result, "budget_after": budget}
            write_new(log / f"{version}.json", json_bytes(record))
            append_event(log / "events.jsonl", "version_completed", version=version,
                         correct=result["correct"], total=result["total"],
                         accuracy=result["accuracy"], budget=budget)
            summary.append(record)
        final = {"run_id": run_id, "study_id": "course_v2",
                 "source_run_id": config["source_run_id"], "holdout": True,
                 "selection_performed": False, "versions": summary,
                 "budget_after": main.budget_status()}
        write_new(log / "summary.json", json_bytes(final))
        atomic_bytes(log / "state.json", json_bytes({"run_id": run_id, "status": "completed",
                                                     "selection_performed": False}))
        append_event(log / "events.jsonl", "completed", selection_performed=False)
        print(json.dumps(final, ensure_ascii=False))
    except BaseException as exc:
        atomic_bytes(log / "state.json", json_bytes({"run_id": run_id, "status": "stopped",
                                                     "error_type": type(exc).__name__}))
        append_event(log / "events.jsonl", "stopped", error_type=type(exc).__name__)
        raise
    finally:
        try:
            docker("compose", "stop", "api-proxy", timeout=60)
        finally:
            if active.exists() and active.read_bytes() == json_bytes(approval):
                active.rename(receipt / "budget.approved.json")
        docker("cp", f"{PROXY}:/ledger/budget_{allocation}.sqlite",
               str(receipt / "proxy_budget.sqlite"))
        write_new(log / "budget.approved.json", (receipt / "budget.approved.json").read_bytes())
        write_new(log / "proxy_budget.sqlite", (receipt / "proxy_budget.sqlite").read_bytes())
        write_new(log / "preflight.json", (receipt / "preflight.json").read_bytes())


if __name__ == "__main__":
    with WorkspaceLock(ROOT / "experiment_workspace/.controller.lock"):
        with WorkspaceLock(ROOT / "work/.course_v2_final.lock"):
            launch()
