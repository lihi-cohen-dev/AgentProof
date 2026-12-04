"""Running the agent's code inside a locked-down Docker container."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from typing import Sequence

from .domain import TestCase, TestReport
from .sandbox import WORKER, RunnerUnavailable, TestRunner, parse_worker_output
from .tools import SOLUTION_FILE

DEFAULT_IMAGE = "python:3.12-slim"


class DockerTestRunner(TestRunner):
    """Runs the tests in a throwaway container that is cut off from the host.

    Each run starts a fresh container with:
      - no network, so the agent's code cannot reach the internet
      - limited memory, CPU and number of processes
      - a read-only file system; the solution folder is mounted read-only
      - a non-root user with all Linux capabilities dropped
    The container is removed when the run ends, and killed on timeout.
    """

    def __init__(self, image: str = DEFAULT_IMAGE, timeout: float = 10,
                 memory: str = "256m", cpus: str = "1", docker: str = "docker"):
        self.image = image
        self.timeout = timeout
        self.memory = memory
        self.cpus = cpus
        self.docker = docker

    def check(self) -> None:
        """Raises RunnerUnavailable with a clear message if Docker cannot be used."""
        if shutil.which(self.docker) is None:
            raise RunnerUnavailable("Docker is not installed. Install Docker Desktop, or use --runner subprocess.")
        info = self._docker(["info", "--format", "{{.ServerVersion}}"], timeout=30)
        if info.returncode != 0:
            raise RunnerUnavailable("Docker is installed but not running. Start Docker Desktop and try again.")
        image = self._docker(["image", "inspect", self.image], timeout=30)
        if image.returncode != 0:
            raise RunnerUnavailable(f"Docker image {self.image} is missing. Run: docker pull {self.image}")

    def command(self, folder: str, function: str, tests_json: str, name: str) -> list[str]:
        """The full `docker run` command. Kept separate so it can be tested without Docker."""
        return [
            self.docker, "run", "--rm",
            "--name", name,
            "--network", "none",
            "--memory", self.memory,
            "--memory-swap", self.memory,
            "--cpus", self.cpus,
            "--pids-limit", "64",
            "--read-only",
            "--tmpfs", "/tmp:size=16m",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--user", "65534:65534",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-v", f"{os.path.abspath(folder)}:/work:ro",
            "-v", f"{WORKER}:/sandbox/worker.py:ro",
            self.image,
            "python", "-I", "/sandbox/worker.py", "/work", function, tests_json,
        ]

    def run(self, folder: str, function: str, tests: Sequence[TestCase]) -> TestReport:
        tests_json = json.dumps([t.to_json() for t in tests])
        name = f"agentproof-{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory(prefix="agentproof_docker_") as staging:
            return self._run_in(self._stage(folder, staging), function, tests_json, len(tests), name)

    @staticmethod
    def _stage(folder: str, staging: str) -> str:
        """Copies solution.py into a folder the container's non-root user is allowed to read."""
        os.chmod(staging, 0o755)
        target = os.path.join(staging, SOLUTION_FILE)
        shutil.copyfile(os.path.join(folder, SOLUTION_FILE), target)
        os.chmod(target, 0o644)
        return staging

    def _run_in(self, folder: str, function: str, tests_json: str, total: int, name: str) -> TestReport:
        try:
            completed = subprocess.run(
                self.command(folder, function, tests_json, name),
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired:
            self._docker(["rm", "-f", name], timeout=30)
            return TestReport(0, total, error=f"timed out after {self.timeout:g}s")
        except FileNotFoundError:
            raise RunnerUnavailable("Docker is not installed. Install Docker Desktop, or use --runner subprocess.")

        if completed.returncode == 137 and not completed.stdout.strip():
            return TestReport(0, total, error=f"killed: used more than {self.memory} of memory")
        return parse_worker_output(completed.stdout, completed.stderr, total)

    def _docker(self, args: list[str], timeout: float) -> subprocess.CompletedProcess:
        try:
            return subprocess.run([self.docker, *args], capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            return subprocess.CompletedProcess(args, 1, "", str(error))
