import json
import os
import signal
import socket
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

from tg_signer.locks import ensure_server_not_running


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable smoke test")
def test_uvicorn_process_starts_authenticates_and_stops(tmp_path):
    root = Path(__file__).resolve().parents[1]
    executable = root / ".venv" / "bin" / "tg-signer"
    if not executable.exists():
        pytest.skip("repository virtual environment is unavailable")

    port = _free_port()
    workdir = tmp_path / "state"
    token = "smoke-test-token"
    env = os.environ.copy()
    env["TG_SIGNER_API_TOKEN"] = token
    process = subprocess.Popen(
        [
            str(executable),
            "--workdir",
            str(workdir),
            "--session_dir",
            str(tmp_path / "sessions"),
            "--log-dir",
            str(tmp_path / "logs"),
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            if process.poll() is not None:
                output = process.stdout.read() if process.stdout else ""
                pytest.fail(f"API Server exited during startup:\n{output}")
            try:
                with urlopen(
                    f"{base_url}/api/v1/health/ready", timeout=0.5
                ) as response:
                    health = json.load(response)
                break
            except (URLError, TimeoutError):
                if time.monotonic() >= deadline:
                    pytest.fail("API Server did not become ready")
                time.sleep(0.05)

        assert health["status"] == "ok"
        with urlopen(f"{base_url}/console/", timeout=1) as response:
            console = response.read().decode("utf-8")
        assert "tg-signer Console" in console

        with pytest.raises(HTTPError) as unauthorized:
            urlopen(f"{base_url}/api/v1/tasks", timeout=1)
        assert unauthorized.value.code == 401

        request = Request(
            f"{base_url}/api/v1/tasks",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urlopen(request, timeout=1) as response:
            assert json.load(response) == []
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    output = process.stdout.read() if process.stdout else ""
    assert "Application shutdown complete" in output
    assert process.returncode in {0, -signal.SIGTERM}
    ensure_server_not_running(workdir)
