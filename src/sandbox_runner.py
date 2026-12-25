"""Trusted Docker lifecycle. No generated code runs in this process."""

import json
import subprocess
import threading
import time
import uuid
from pathlib import Path

from solver_versioning import sha256


class BudgetStopped(RuntimeError):
    pass


def docker(*arguments, timeout=30):
    completed = subprocess.run(["docker", *arguments], capture_output=True,
                               timeout=timeout, check=False)
    if completed.returncode:
        # Docker output can include host configuration. Keep errors bounded.
        raise RuntimeError("Docker command failed: " + " ".join(arguments[:2]))
    return completed.stdout.decode("utf-8")


class DockerRunner:
    def __init__(self, *, image="godel-rsi-worker:local", network="godel-rsi-isolated",
                 sample_timeout=90, output_tokens=2048, event=None):
        self.image_id = docker("image", "inspect", image, "--format", "{{.Id}}").strip()
        self.network = network
        self.sample_timeout = sample_timeout
        self.output_tokens = output_tokens
        self.event = event or (lambda *args, **kwargs: None)
        self.last_inspection = None
        network_state = json.loads(docker("network", "inspect", network))[0]
        if not network_state["Internal"]:
            raise RuntimeError("Worker network must be internal")
        self.event("worker_image", image_id=self.image_id, network=network)

    def _inspect(self, name, source):
        state = json.loads(docker("inspect", name))[0]
        host, config = state["HostConfig"], state["Config"]
        mounts = state["Mounts"]
        expected_security = "no-new-privileges"
        security = host.get("SecurityOpt") or []
        if not (
            config["User"] == "10001:10001" and host["ReadonlyRootfs"]
            and not host["Privileged"] and host["NetworkMode"] == self.network
            and "ALL" in (host.get("CapDrop") or [])
            and any(item.startswith(expected_security) for item in security)
            and host["Memory"] == 268435456 and host["PidsLimit"] == 32
            and host["NanoCpus"] == 1000000000 and len(mounts) == 1
            and mounts[0]["Destination"] == "/candidate/solver.py"
            and not mounts[0]["RW"] and host["LogConfig"]["Type"] == "none"
            and not host.get("PortBindings")
            and host.get("PidMode", "") == "" and host.get("IpcMode") == "private"
            and len(state["NetworkSettings"]["Networks"]) == 1
            and not any(item.split("=", 1)[0] in {"UPSTREAM_API_KEY", "OPENAI_API_KEY"}
                        for item in config.get("Env", []))
        ):
            raise RuntimeError("Actual container settings failed isolation checks")
        self.last_inspection = {
            "image_id": state["Image"], "user": config["User"],
            "read_only": host["ReadonlyRootfs"], "privileged": host["Privileged"],
            "cap_drop": host["CapDrop"], "security_opt": security,
            "memory": host["Memory"], "pids": host["PidsLimit"],
            "nano_cpus": host["NanoCpus"], "network": host["NetworkMode"],
            "mounts": [{"source": mount["Source"], "destination": mount["Destination"],
                        "read_only": not mount["RW"]}
                       for mount in mounts], "tmpfs": host["Tmpfs"],
        }
        self.event("worker_inspected", **self.last_inspection)

    def solve(self, source_path, question, remaining):
        source = Path(source_path).resolve()
        content = source.read_bytes()
        deadline = time.monotonic() + min(self.sample_timeout, remaining)
        name = "godel-rsi-worker-" + uuid.uuid4().hex
        created = False
        process = None
        try:
            docker(
                "create", "--name", name, "--interactive", "--user", "10001:10001",
                "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
                "--memory", "256m", "--memory-swap", "256m", "--cpus", "1",
                "--pids-limit", "32", "--ulimit", "nofile=64:64",
                "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
                "--network", self.network, "--log-driver", "none",
                "--mount", f"type=bind,source={source},target=/candidate/solver.py,readonly",
                self.image_id,
            )
            created = True
            self._inspect(name, source)
            payload = json.dumps({"question": question, "sha256": sha256(content),
                                  "output_tokens": self.output_tokens}).encode() + b"\n"
            process = subprocess.Popen(["docker", "start", "--attach", "--interactive", name],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE)
            buffers = [bytearray(), bytearray()]
            overflow = threading.Event()

            def collect(stream, target):
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    if len(target) + len(chunk) > 65536:
                        overflow.set()
                        break
                    target.extend(chunk)

            threads = [threading.Thread(target=collect, args=(stream, target), daemon=True)
                       for stream, target in zip((process.stdout, process.stderr), buffers)]
            for thread in threads:
                thread.start()
            process.stdin.write(payload)
            process.stdin.close()
            while process.poll() is None:
                if overflow.is_set():
                    return {"answer": "", "error": "output_limit"}
                if time.monotonic() >= deadline:
                    return {"answer": "", "error": "sample_timeout"}
                time.sleep(0.05)
            for thread in threads:
                thread.join(timeout=2)
            if overflow.is_set():
                return {"answer": "", "error": "output_limit"}
            if process.returncode:
                return {"answer": "", "error": "worker_exit"}
            try:
                result = json.loads(buffers[0])
                if not isinstance(result, dict) or not isinstance(result.get("answer"), str):
                    raise ValueError("Invalid worker result")
            except (ValueError, UnicodeDecodeError):
                return {"answer": "", "error": "invalid_worker_output"}
            if result.get("budget_stop"):
                raise BudgetStopped("Proxy stopped worker requests")
            return result
        finally:
            if created:
                docker("rm", "--force", name)
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=10)
                for stream in (process.stdout, process.stderr):
                    if stream:
                        stream.close()
            if source.read_bytes() != content:
                raise RuntimeError("Candidate snapshot changed during evaluation")
