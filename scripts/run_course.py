"""Launch a single registered allocation. Use only with explicit paid authorization."""
import argparse
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import main
from sandbox_runner import docker
from solver_versioning import WorkspaceLock, sha256, json_bytes, write_new, now
from task_mgsm import study_data, load_split

PROXY = "godel_agent_sandbox-api-proxy-1"
LOG = ROOT / "results/experiment_logs"
CONFIG = ROOT / "configs/course_v1"
FROZEN = {
    "fifth": "7b7d06010a2bb18b670db6aa42cfbc2579bd1af72bc1fcf63cfb38a11878d0ca",
    "continuation": "7c01d28b9c746438d029366916626ec614f5b5e1571b43f11fe163fe36e3ba9a",
    "full": "e50c8fc40d491e249a6ecbf7b2ae632cffb2c3a332b8d8821f2c325d8fc39041",
    "withheld": "8804e92a71d92254eb4caabe739b8f64673b81351f768624041921f29d01daa9",
}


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
        and not mounts["/config"]["RW"] and Path(mounts["/config"]["Source"]).resolve() == ROOT / "configs"
        and mounts["/ledger"]["RW"] and mounts["/ledger"]["Type"] == "volume"
        and mounts["/ledger"]["Name"] == "godel_agent_sandbox_proxy-ledger",
        "networks": set(state["NetworkSettings"]["Networks"]) == {
            "godel-rsi-isolated", "godel_agent_sandbox_egress"},
        "loopback": host["PortBindings"] == {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18000"}]},
        "credential_configured": any(v.startswith("UPSTREAM_API_KEY=") and v.split("=", 1)[1]
                                     for v in config["Env"]),
    }
    if not all(checks.values()):
        raise RuntimeError("Proxy checks failed: " + str([k for k, v in checks.items() if not v]))
    return {"checks": checks, "image": state["Image"], "at": now()}


def launch(phase, freeze=None):
    os.chdir(ROOT)
    path = freeze.parent / "final_config.json" if phase == "final" else CONFIG / (phase + ".json")
    data = path.read_bytes()
    config = json.loads(data)
    main.validate_config(config)
    manifest, directory = study_data(config)
    if phase in FROZEN:
        if sha256(data) != FROZEN[phase] or sha256(main.SOLVER_PATH.read_bytes()) != config["initial_solver_sha256"]:
            raise ValueError("Frozen protocol or V000 changed")
        load_split(manifest, directory, "validation")
        if (LOG / "course_v1_final_started.json").exists():
            raise ValueError("This study has entered final testing")
        if phase in ("continuation", "fifth"):
            from verify_run import linked_origin
            linked_origin(config)
    elif phase in ("tail", "remaining") or phase.startswith("from_"):
        from final_test import remaining_config, tail_config, run_tail, pending_config
        expected = (pending_config(int(phase[5:])) if phase.startswith("from_") else
                    remaining_config() if phase == "remaining" else tail_config())
        if config != expected or (LOG / ("course_v1_" + expected["phase"])).exists():
            raise ValueError("Unregistered or already attempted final tail")
    else:
        from final_test import validate_final, run_final
        validate_final(freeze, config)
    if docker("compose", "ps", "--status", "running", "-q", "api-proxy").strip():
        raise RuntimeError("Another proxy is running")
    active = ROOT / "configs/budget.approved.json"
    allocation = "course_" + phase + "_" + uuid.uuid4().hex
    approval = {k: config[k] for k in ("max_api_calls", "max_total_tokens", "max_output_tokens",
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
        main.assert_approval(path, config, status)
        if status["api_calls"] or status["approval_id"] != allocation:
            raise RuntimeError("Expected fresh matching proxy ledger")
        write_new(receipt / "preflight.json", json_bytes({**inspection, "status": status}))
        if phase in FROZEN:
            main.main(["run", "--config", str(path)])
        else:
            with WorkspaceLock(ROOT / "experiment_workspace/.controller.lock"):
                print(run_final(freeze, path) if phase == "final" else run_tail(path))
    finally:
        try:
            docker("compose", "stop", "api-proxy", timeout=60)
        finally:
            if active.read_bytes() == json_bytes(approval):
                active.rename(receipt / "budget.approved.json")
        docker("cp", f"{PROXY}:/ledger/budget_{allocation}.sqlite", str(receipt / "proxy_budget.sqlite"))
        for log in LOG.glob("*/protocol.json"):
            if json.loads(log.read_bytes()).get("approval_id") == allocation:
                for name in ("budget.approved.json", "proxy_budget.sqlite", "preflight.json"):
                    write_new(log.parent / name, (receipt / name).read_bytes())
                print("Archived", log.parent.name, flush=True)
                break


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=(*FROZEN, "final", "tail", "remaining",
                                          *(f"from_{i}" for i in range(47, 55))))
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--authorized-paid-run", action="store_true", required=True)
    args = parser.parse_args()
    if (args.phase == "final") != bool(args.freeze):
        parser.error("Supply --freeze only for final")
    with WorkspaceLock(ROOT / "work/.course.lock"):
        launch(args.phase, args.freeze.resolve() if args.freeze else None)
