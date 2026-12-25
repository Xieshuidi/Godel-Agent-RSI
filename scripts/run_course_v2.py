"""Launch the frozen course_v2 validation RSI-2 allocation."""
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import main
from sandbox_runner import docker
from solver_versioning import WorkspaceLock, json_bytes, now, sha256, write_new
from task_mgsm import load_split, study_data

PROXY = "godel_agent_sandbox-api-proxy-1"
CONFIG = ROOT / "configs/course_v2/full.json"
LOG = ROOT / "results/experiment_logs"
CONFIG_HASH = "e335a3f67580f599828af809a465d51dc5abb0ac5c97d766bea6460ea31d848f"


def inspect_proxy():
    state = json.loads(docker("inspect", PROXY))[0]
    host, config = state["HostConfig"], state["Config"]
    mounts = {m["Destination"]: m for m in state["Mounts"]}
    checks = {
        "non_root": config["User"] == "10001:10001",
        "read_only": host["ReadonlyRootfs"] and not host["Privileged"],
        "capabilities": "ALL" in host["CapDrop"] and not host["CapAdd"]
        and "no-new-privileges:true" in host["SecurityOpt"],
        "resources": (host["Memory"], host["NanoCpus"], host["PidsLimit"]) == (536870912, 1000000000, 100),
        "mounts": set(mounts) == {"/config", "/ledger"} and len(state["Mounts"]) == 2
        and not mounts["/config"]["RW"] and mounts["/ledger"]["RW"]
        and mounts["/ledger"]["Type"] == "volume",
        "networks": set(state["NetworkSettings"]["Networks"]) == {
            "godel-rsi-isolated", "godel_agent_sandbox_egress"},
        "loopback": host["PortBindings"] == {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18000"}]},
        "credential_configured": any(v.startswith("UPSTREAM_API_KEY=") and v.split("=", 1)[1]
                                     for v in config["Env"]),
    }
    if not all(checks.values()):
        raise RuntimeError("Proxy checks failed: " + str([key for key, value in checks.items() if not value]))
    return {"checks": checks, "image": state["Image"], "at": now()}


def launch():
    os.chdir(ROOT)
    data = CONFIG.read_bytes()
    if sha256(data) != CONFIG_HASH:
        raise ValueError("Frozen course_v2 protocol changed")
    config = json.loads(data)
    main.validate_config(config)
    manifest, directory = study_data(config)
    load_split(manifest, directory, "validation")
    if sha256(main.SOLVER_PATH.read_bytes()) != config["initial_solver_sha256"]:
        raise ValueError("Initial Solver changed")
    if any(path.name.startswith("course_v2_") for path in LOG.iterdir() if path.is_dir()):
        raise RuntimeError("A course_v2 allocation already exists")
    if docker("compose", "ps", "--status", "running", "-q", "api-proxy").strip():
        raise RuntimeError("Another proxy is running")

    active = ROOT / "configs/budget.approved.json"
    allocation = "course_v2_full_" + uuid.uuid4().hex
    approval = {key: config[key] for key in (
        "max_api_calls", "max_total_tokens", "max_output_tokens",
        "max_concurrent_requests", "request_timeout_seconds", "max_experiment_seconds")}
    approval.update(approved=True, approval_id=allocation, protocol_sha256=sha256(data),
                    issued=now(), basis="Standing user authorization for project API runs 2026-12-18")
    receipt = LOG / allocation
    write_new(receipt / "config.json", data)
    write_new(active, json_bytes(approval))
    print(allocation, flush=True)
    try:
        docker("compose", "up", "-d", "--no-build", "--wait", "api-proxy", timeout=110)
        inspection = inspect_proxy()
        status = main.budget_status()
        main.assert_approval(CONFIG, config, status)
        if status["api_calls"] or status["approval_id"] != allocation:
            raise RuntimeError("Expected a fresh matching proxy ledger")
        write_new(receipt / "preflight.json", json_bytes({**inspection, "status": status}))
        main.main(["run", "--config", str(CONFIG)])
    finally:
        try:
            docker("compose", "stop", "api-proxy", timeout=60)
        finally:
            if active.exists() and active.read_bytes() == json_bytes(approval):
                active.rename(receipt / "budget.approved.json")
        docker("cp", f"{PROXY}:/ledger/budget_{allocation}.sqlite", str(receipt / "proxy_budget.sqlite"))
        for log in LOG.glob("*/protocol.json"):
            if json.loads(log.read_bytes()).get("approval_id") == allocation:
                for name in ("budget.approved.json", "proxy_budget.sqlite", "preflight.json"):
                    write_new(log.parent / name, (receipt / name).read_bytes())
                print("Archived", log.parent.name, flush=True)
                break


if __name__ == "__main__":
    with WorkspaceLock(ROOT / "work/.course_v2.lock"):
        launch()
