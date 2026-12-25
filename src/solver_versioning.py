"""Exact-byte version records and atomic accepted-workspace transitions."""

import ast
import difflib
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOLVER_PATH = PROJECT_ROOT / "experiment_workspace/solver_workspace.py"
RESULTS_DIR = PROJECT_ROOT / "results"
BASELINE_DIR = RESULTS_DIR / "baseline"
CHECKPOINT_DIR = RESULTS_DIR / "checkpoints"
BEST_DIR = RESULTS_DIR / "best"
LOG_DIR = RESULTS_DIR / "experiment_logs"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def write_new(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def atomic_bytes(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    write_new(temporary, data)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def validate_source(source):
    """Format validation only. Docker is the execution security boundary."""
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Candidate source is empty or not text")
    if len(source.encode("utf-8")) > 65536:
        raise ValueError("Candidate exceeds 64 KiB")
    tree = ast.parse(source.removeprefix("\ufeff"))
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        raise ValueError("Exactly one top-level function is required")
    function = tree.body[0]
    args = function.args
    if function.name != "solver" or [arg.arg for arg in args.args] != ["agent", "task"]:
        raise ValueError("Required signature is solver(agent, task)")
    if (function.decorator_list or args.defaults or args.kw_defaults or args.posonlyargs
            or args.kwonlyargs or args.vararg or args.kwarg):
        raise ValueError("Decorators, defaults and alternate signatures are disallowed")
    annotations = [arg.annotation for arg in args.args] + [function.returns]
    for annotation in annotations:
        if annotation is not None and not (
                isinstance(annotation, ast.Name) and annotation.id in {"str", "dict"}):
            raise ValueError("Only simple str/dict annotations are permitted")
    if any(isinstance(node, (ast.Global, ast.Nonlocal)) for node in ast.walk(function)):
        raise ValueError("Global and nonlocal declarations are disallowed")
    compile(tree, "<candidate-format-check>", "exec")


def initialize():
    for directory in (BASELINE_DIR, CHECKPOINT_DIR, BEST_DIR, LOG_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    baseline = BASELINE_DIR / "solver.py"
    if not baseline.exists():
        write_new(baseline, SOLVER_PATH.read_bytes())


class RunStore:
    def __init__(self, root, config, initial_source, run_id=None):
        self.root = Path(root)
        self.config = config
        self.run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ_") + uuid.uuid4().hex[:12]
        if not self.run_id.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Invalid run ID")
        self.directory = self.root / "checkpoints" / self.run_id
        self.directory.mkdir(parents=True, exist_ok=False)
        self.log_dir = self.root / "experiment_logs" / self.run_id
        self.log_dir.mkdir(parents=True, exist_ok=False)
        self.best_dir = self.root / "best" / self.run_id
        self.best_dir.mkdir(parents=True, exist_ok=False)
        self.state_path = self.log_dir / "state.json"
        self.events_path = self.log_dir / "events.jsonl"
        write_new(self.log_dir / "protocol.json", json_bytes(config))
        baseline = self.directory / "V000"
        baseline.mkdir()
        write_new(baseline / "solver.py", initial_source)
        self.state = {"run_id": self.run_id, "accepted": "V000",
                      "accepted_sha256": sha256(initial_source), "pending": None,
                      "status": "created", "iteration": 0}
        self.save_state()
        self.event("created", initial_sha256=sha256(initial_source), protocol=config)

    def event(self, kind, **fields):
        record = {"time": now(), "run_id": self.run_id, "event": kind, **fields}
        with self.events_path.open("ab") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n")
            stream.flush()
            os.fsync(stream.fileno())

    def save_state(self):
        atomic_bytes(self.state_path, json_bytes(self.state))

    def source_path(self, version=None):
        return self.directory / (version or self.state["accepted"]) / "solver.py"

    def source(self):
        source = self.source_path().read_bytes()
        if sha256(source) != self.state["accepted_sha256"]:
            raise RuntimeError("Accepted snapshot was changed")
        return source

    def candidate(self, iteration, proposal, feedback):
        version = f"V{iteration:03d}"
        directory = self.directory / version
        directory.mkdir(exist_ok=False)
        value = proposal.get("source", "")
        # Preserve malformed non-string submissions in proposal.json as well.
        source = value.encode("utf-8") if isinstance(value, str) else b""
        parent = self.source()
        write_new(directory / "solver.py", source)
        write_new(directory / "parent.py", parent)
        diff = "".join(difflib.unified_diff(
            parent.decode("utf-8").splitlines(True),
            source.decode("utf-8").splitlines(True), "parent.py", "solver.py"))
        write_new(directory / "change.diff", diff.encode("utf-8"))
        write_new(directory / "proposal.json", json_bytes({
            **proposal, "feedback_received": feedback, "iteration": iteration,
            "parent_version": self.state["accepted"], "parent_sha256": sha256(parent),
            "sha256": sha256(source), "run_id": self.run_id,
        }))
        self.state.update(iteration=iteration, status="candidate_saved")
        self.save_state()
        self.event("candidate_saved", version=version, parent=self.state["accepted"],
                   sha256=sha256(source), changed=source != parent)
        return version

    def result(self, version, evaluation, status, reason, elapsed,
               budget_before=None, budget_after=None):
        proposal = json.loads((self.directory / version / "proposal.json").read_text(encoding="utf-8"))
        record = {"run_id": self.run_id, "experiment_group": self.config["experiment_group"],
                  "version": version, "parent_version": proposal["parent_version"],
                  "accepted_version_after": self.state["accepted"],
                  "sha256": sha256(self.source_path(version).read_bytes()),
                  "expected_sha256": proposal["sha256"],
                  "status": status, "reason": reason, "seconds": elapsed,
                  "evaluation": evaluation}
        before, after = budget_before or {}, budget_after or {}
        record.update(budget_before=before, budget_after=after)
        for field, output in (("api_calls", "api_calls"), ("actual_total_tokens", "total_tokens")):
            values = (before.get(field), after.get(field))
            record[output] = values[1] - values[0] if all(type(value) is int for value in values) else None
        record["api_cost"] = None
        write_new(self.directory / version / "result.json", json_bytes(record))
        self.event("candidate_result", **record)
        return record

    def accept(self, version, workspace):
        workspace = Path(workspace)
        previous = self.source()
        if workspace.read_bytes() != previous:
            raise RuntimeError("Workspace changed outside the controller")
        source = self.source_path(version).read_bytes()
        proposal = json.loads((self.directory / version / "proposal.json").read_text(encoding="utf-8"))
        if sha256(source) != proposal["sha256"]:
            raise RuntimeError("Candidate changed after submission")
        previous_state = dict(self.state)
        self.state["pending"] = {"version": version, "sha256": sha256(source)}
        self.save_state()
        self.event("switch_intent", previous=self.state["accepted"], candidate=version)
        try:
            atomic_bytes(workspace, source)
            self.state.update(accepted=version, accepted_sha256=sha256(source), pending=None)
            self.save_state()
        except BaseException:
            self.state = previous_state
            atomic_bytes(workspace, previous)
            self.save_state()
            self.event("rollback", reason="workspace switch interrupted")
            raise
        atomic_bytes(self.best_dir / "solver.py", source)
        atomic_bytes(self.best_dir / "current.json", json_bytes(self.state))
        self.event("accepted", version=version, sha256=sha256(source))

    def baseline_result(self, evaluation):
        write_new(self.directory / "V000/result.json", json_bytes({
            "version": "V000", "status": "baseline", "evaluation": evaluation,
            "sha256": self.state["accepted_sha256"],
        }))
        atomic_bytes(self.best_dir / "solver.py", self.source())
        atomic_bytes(self.best_dir / "current.json", json_bytes(self.state))
        self.event("baseline_evaluated", evaluation=evaluation)


def recover_run(root, run_id, workspace):
    """Rollback an interrupted switch to the last committed accepted snapshot."""
    if not run_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("Invalid run ID")
    log = Path(root) / "experiment_logs" / run_id
    state = json.loads((log / "state.json").read_text(encoding="utf-8"))
    source = Path(root) / "checkpoints" / run_id / state["accepted"] / "solver.py"
    data = source.read_bytes()
    if sha256(data) != state["accepted_sha256"]:
        raise RuntimeError("Recovery snapshot integrity failure")
    current = Path(workspace).read_bytes()
    permitted = {state["accepted_sha256"]}
    if state.get("pending"):
        permitted.add(state["pending"]["sha256"])
    if sha256(current) not in permitted:
        raise RuntimeError("Unrelated workspace changes found. Recovery refused.")
    atomic_bytes(workspace, data)
    state.update(pending=None, status="recovered_stopped")
    atomic_bytes(log / "state.json", json_bytes(state))
    with (log / "events.jsonl").open("ab") as stream:
        stream.write(json.dumps({"time": now(), "event": "recovered_stopped",
                                 "run_id": run_id, "accepted": state["accepted"]}).encode() + b"\n")
    return state


class WorkspaceLock:
    """An OS-held lock is released even if a controller is terminated."""

    def __init__(self, path):
        self.path = Path(path)
        self.stream = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a+b")
        self.stream.seek(0, os.SEEK_END)
        if self.stream.tell() == 0:
            self.stream.write(b"0")
            self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            raise RuntimeError("Another controller owns the workspace") from None
        return self

    def __exit__(self, *args):
        self.stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
        self.stream.close()
