"""Trusted RSI feedback loop with strict selection and immutable candidates."""

import json
import time
from pathlib import Path

from agent_module import action_adjust_logic
from solver_versioning import RunStore, json_bytes, validate_source, write_new
from task_mgsm import evaluate


def feedback_view(evaluation):
    """Automatically expose all validation errors without unbounded reasoning text."""
    return {
        key: evaluation[key] for key in
        ("accuracy", "correct", "total", "per_language", "execution_errors")
    } | {
        "errors": [
            {key: row[key] for key in ("id", "language", "question", "target", "prediction")}
            for row in evaluation["samples"] if not row["correct"]
        ],
    }


class Controller:
    def __init__(self, workspace, results, config, runner, proposer, examples,
                 budget_status=None, run_id=None):
        self.workspace = Path(workspace)
        self.config = config
        self.runner, self.proposer, self.examples = runner, proposer, examples
        self.budget_status = budget_status or (lambda: {"offline": True})
        validate_source(self.workspace.read_bytes().decode("utf-8"))
        self.store = RunStore(results, config, self.workspace.read_bytes(), run_id)
        self.history = []

    def run(self, linked=None):
        store = self.store
        deadline = time.monotonic() + self.config["max_experiment_seconds"]
        feedback = None
        active_version = None
        try:
            offset = 0
            if linked is None:
                baseline = evaluate(store.source_path(), self.runner, self.examples,
                                    min(deadline, time.monotonic() + self.config["max_round_seconds"]))
            else:
                offset = linked.get("offset", 3)
                self.history = list(linked["history"])
                baseline = dict(linked["baseline"])
                store.event("reference_evaluation_reused", origin_run_id=self.config["origin_run_id"],
                            fresh_baseline_calls=0)
            if baseline["execution_errors"]:
                raise RuntimeError("Baseline execution failed. Refusing an invalid reference.")
            baseline["budget_after"] = self.budget_status()
            store.baseline_result(baseline)
            accepted_score = baseline["accuracy"]
            feedback = {"baseline": feedback_view(baseline), "last_attempt": None}
            if self.config.get("feedback_mode") == "withheld":
                feedback = {"withheld": True}
            if linked:
                feedback = linked["feedback"] if offset == 4 else linked["proposal"]["feedback_received"]
            rounds = min(self.config["max_iterations"], self.config["max_candidates"])
            for iteration in range(offset + 1, offset + rounds + 1):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Experiment deadline exceeded")
                if self.workspace.read_bytes() != store.source():
                    raise RuntimeError("Accepted workspace and snapshot differ")
                started = time.monotonic()
                round_budget_before = self.budget_status()
                round_deadline = min(deadline, started + self.config["max_round_seconds"])
                store.state.update(status="proposing", iteration=iteration)
                store.save_state()
                # Persist feedback before the API call, including failed requests.
                if linked and "proposal" in linked and iteration == offset + 1:
                    proposal = linked["proposal"]
                    store.event("original_candidate_reused", iteration=iteration,
                                origin_run_id=self.config["origin_run_id"], sha256=proposal["sha256"])
                else:
                    store.event("proposal_requested", iteration=iteration,
                                accepted=store.state["accepted"], feedback=feedback)
                    proposal = self.proposer.propose(store.source().decode("utf-8"), feedback,
                                                     iteration, self.history)
                version = store.candidate(iteration, proposal, feedback)
                active_version = version
                result, status, reason = None, "rejected", ""
                try:
                    if time.monotonic() >= round_deadline:
                        raise TimeoutError("Proposal consumed round deadline")
                    if proposal.get("proposal_error"):
                        raise ValueError(proposal["proposal_error"])
                    if "arguments" in proposal:
                        if not isinstance(proposal["arguments"], dict) or set(proposal["arguments"]) != {
                            "module_name", "target_name", "target_type", "operation", "new_code", "reason"
                        }:
                            raise ValueError("Malformed mutation tool arguments")
                        action_adjust_logic(**proposal["arguments"])
                    validate_source(proposal["source"])
                    if store.source_path(version).read_bytes() != proposal["source"].encode("utf-8"):
                        raise RuntimeError("Persisted candidate differs from submitted source")
                    if store.source_path(version).read_bytes() == store.source():
                        raise ValueError("Unchanged candidate")
                    result = evaluate(store.source_path(version), self.runner, self.examples,
                                      round_deadline)
                    result["budget_after"] = self.budget_status()
                    if result["execution_errors"]:
                        reason = "candidate_execution_failed"
                    elif result["accuracy"] > accepted_score:
                        status, reason = "accepted", "strict_validation_improvement"
                    else:
                        reason = "no_strict_improvement"
                except (ValueError, SyntaxError) as exc:
                    reason = "invalid_candidate: " + str(exc)
                except TimeoutError:
                    reason = "round_timeout"
                # Budget/proxy/infrastructure errors stop the entire run, below.
                write_new(store.directory / version / "evaluation.json", json_bytes(result))
                store.event("candidate_decision", version=version, decision=status, reason=reason)
                round_budget_after = self.budget_status()
                store.event("budget_observed", iteration=iteration, budget=round_budget_after)
                if status == "accepted":
                    store.accept(version, self.workspace)
                    accepted_score = result["accuracy"]
                else:
                    store.event("rollback_not_needed", version=version,
                                reason="candidate never installed", accepted=store.state["accepted"])
                record = store.result(version, result, status, reason, time.monotonic() - started,
                                      round_budget_before, round_budget_after)
                active_version = None
                record["accepted_version_after"] = store.state["accepted"]
                self.history.append({
                    "iteration": iteration, "version": version, "status": status,
                    "reason": reason, "modification_reason": proposal.get("reason"),
                    "validation_accuracy": result["accuracy"] if result else None,
                })
                feedback = {
                    "current_accepted_validation_accuracy": accepted_score,
                    "last_attempt": {
                        **record, "candidate_source": proposal.get("source"),
                        "evaluation": feedback_view(result) if result else None,
                    },
                }
                store.state.update(status="iteration_complete", pending=None)
                store.save_state()
            store.state["status"] = "completed"
            store.save_state()
            store.event("completed", accepted=store.state["accepted"],
                        validation_accuracy=accepted_score)
        except BaseException as exc:
            if active_version and not (store.directory / active_version / "result.json").exists():
                store.result(active_version, result, "failed", type(exc).__name__,
                             time.monotonic() - started)
            store.state["status"] = "stopped"
            store.save_state()
            # Error types suffice here. Provider exception strings may contain request details.
            store.event("stopped", error_type=type(exc).__name__,
                        iteration=store.state["iteration"], feedback=feedback)
            raise
        return store
