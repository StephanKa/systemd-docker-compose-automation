"""CLI integration tests using real subprocesses and isolated command stubs."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import SCRIPT, make_project


@pytest.mark.parametrize(("arguments", "returncode", "output"), [(["--help"], 0, "Examples:"), ([], 2, "the following arguments are required: FOLDER")])
def test_cli_without_optional_dependencies(arguments: list[str], returncode: int, output: str) -> None:
    result = subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), *arguments], capture_output=True, text=True, check=False)
    assert result.returncode == returncode
    assert output in result.stdout + result.stderr


@pytest.mark.skipif(os.name != "posix", reason="systemd and the command stubs require a POSIX host")
@pytest.mark.parametrize("systemctl_failure", [False, True])
def test_cli_generates_backup_and_invokes_commands(tmp_path: Path, systemctl_failure: bool) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    units.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    log = tmp_path / "commands.log"
    docker = binaries / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        'printf "docker %s (cwd=%s)\\n" "$*" "$PWD" >> "$CALLS_LOG"\n'
        'case "$*" in\n'
        '  "compose config --format json") printf \'%s\\n\' \'{"volumes":{"data":{"name":"app_data"}}}\' ;;\n'
        '  "volume inspect --format {{.Mountpoint}} app_data") printf "%s\\n" "/volume/data" ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n"
    )
    systemctl = binaries / "systemctl"
    systemctl.write_text('#!/bin/sh\nprintf "systemctl %s\\n" "$*" >> "$CALLS_LOG"\nexit "${SYSTEMCTL_STATUS:-0}"\n')
    docker.chmod(0o755)
    systemctl.chmod(0o755)
    config = tmp_path / "borg.yaml"
    env = {**os.environ, "PATH": str(binaries), "CALLS_LOG": str(log), "SYSTEMCTL_STATUS": "7" if systemctl_failure else "0"}
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--unit-dir",
            str(units),
            "--target",
            "apps",
            "--borg-repo",
            "/backup/repo",
            "--borg-config",
            str(config),
            "--no-start",
            str(project),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    calls = log.read_text().splitlines()
    assert calls[:2] == [
        f"docker compose config --format json (cwd={project})",
        "docker volume inspect --format {{.Mountpoint}} app_data (cwd=" + str(Path.cwd()) + ")",
    ]
    assert f'"{project}"' in config.read_text()
    assert '"/volume/data"' in config.read_text()
    assert (units / "apps-app.service").exists()
    assert calls[2] == "systemctl daemon-reload"
    if systemctl_failure:
        assert result.returncode != 0
        assert "returned non-zero exit status 7" in result.stderr
        assert len(calls) == 3
    else:
        assert result.returncode == 0, result.stderr
        assert calls[3:] == ["systemctl enable apps.target", "systemctl enable apps-app.service"]
