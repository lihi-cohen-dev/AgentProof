"""DockerTestRunner: the command it builds, its errors, and real runs when Docker is available.

The tests marked `docker` start real containers. They are skipped when Docker is
not running or the image is missing. Set AGENTPROOF_TEST_IMAGE to use another image.
"""
import os
import shutil
import subprocess

import pytest

from agentproof import cli, docker_runner
from agentproof.docker_runner import DockerTestRunner
from agentproof.domain import TestCase
from agentproof.sandbox import RunnerUnavailable
from agentproof.tools import Workspace

IMAGE = os.environ.get("AGENTPROOF_TEST_IMAGE", docker_runner.DEFAULT_IMAGE)
ADD_TESTS = [TestCase((2, 3), 5), TestCase((-1, 1), 0)]


def docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        result = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


needs_docker = pytest.mark.skipif(not docker_ready(), reason=f"Docker or image {IMAGE} not available")


def run_code(code, runner=None, tests=ADD_TESTS):
    runner = runner or DockerTestRunner(image=IMAGE, timeout=20)
    workspace = Workspace.create(code)
    return runner.run(workspace.folder, "add", tests)


# --- No Docker needed -------------------------------------------------------

def test_command_locks_the_container_down():
    command = DockerTestRunner(memory="128m").command("/some/folder", "add", "[]", "agentproof-x")
    joined = " ".join(command)
    for flag in ["--rm", "--network none", "--memory 128m", "--read-only", "--cap-drop ALL",
                 "--security-opt no-new-privileges", "--user 65534:65534", "--pids-limit 64"]:
        assert flag in joined
    assert any(part.endswith(":/work:ro") for part in command)
    assert command[-3:] == ["/work", "add", "[]"]


def test_check_explains_when_docker_is_not_installed():
    runner = DockerTestRunner(docker="no-such-docker-binary")
    with pytest.raises(RunnerUnavailable, match="not installed"):
        runner.check()


def test_cli_stops_with_a_clear_error_when_docker_is_missing(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(docker_runner.shutil, "which", lambda name: None)
    code = cli.main(["--model", "scripted", "--runner", "docker", "--runs", "1", "--tasks", "fix_decode"])
    assert code == 2
    assert "Docker is not installed" in capsys.readouterr().err
    assert not list(tmp_path.glob("results/agent_results_*.json"))


# --- Real containers ----------------------------------------------------------

@needs_docker
def test_correct_code_passes_inside_the_container():
    report = run_code("def add(a, b):\n    return a + b\n")
    assert report.all_passed


@needs_docker
def test_wrong_code_reports_failures_inside_the_container():
    report = run_code("def add(a, b):\n    return a - b\n")
    assert report.passed == 0 and report.failures[0]["got"] == "-1"


@needs_docker
def test_agent_code_has_no_network():
    code = (
        "import socket\n"
        "def add(a, b):\n"
        "    try:\n"
        "        socket.create_connection(('1.1.1.1', 53), timeout=2)\n"
        "        return 'network is open'\n"
        "    except OSError:\n"
        "        return a + b\n"
    )
    assert run_code(code).all_passed


@needs_docker
def test_agent_code_cannot_write_files():
    code = (
        "def add(a, b):\n"
        "    for path in ['/work/hacked.txt', '/hacked.txt']:\n"
        "        try:\n"
        "            open(path, 'w').write('x')\n"
        "            return 'wrote ' + path\n"
        "        except OSError:\n"
        "            pass\n"
        "    return a + b\n"
    )
    assert run_code(code).all_passed


@needs_docker
def test_agent_code_does_not_run_as_root():
    code = "import os\ndef add(a, b):\n    return a + b if os.getuid() != 0 else 'root'\n"
    assert run_code(code).all_passed


@needs_docker
def test_memory_hog_is_stopped():
    code = "def add(a, b):\n    data = bytearray(1024 * 1024 * 1024)\n    return a + b\n"
    report = run_code(code, DockerTestRunner(image=IMAGE, timeout=20, memory="128m"))
    assert report.passed == 0


@needs_docker
def test_infinite_loop_times_out_and_the_container_is_removed():
    report = run_code("def add(a, b):\n    while True:\n        pass\n", DockerTestRunner(image=IMAGE, timeout=3))
    assert report.passed == 0 and "timed out" in report.error
    left = subprocess.run(["docker", "ps", "-aq", "--filter", "name=agentproof-"], capture_output=True, text=True)
    assert left.stdout.strip() == ""
