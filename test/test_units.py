"""Tests for the pure helper and unit/config rendering functions."""

from __future__ import annotations

import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import ModuleType

import pytest

from conftest import make_project


def test_header_contains_marker_and_target(cs: ModuleType) -> None:
    h = cs.header("myapp")
    assert h.startswith(cs.MARKER)
    assert "(target: myapp)" in h
    assert h.endswith("\n")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("jellyfin", "jellyfin"),
        ("my app", "my-app"),
        ("a.b.c", "a-b-c"),
        ("--x__y--", "x__y"),
        ("...", ""),
    ],
)
def test_sanitize(cs: ModuleType, raw: str, expected: str) -> None:
    assert cs.sanitize(raw) == expected


@pytest.mark.parametrize("compose", ["compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml"])
def test_has_compose_file(cs: ModuleType, tmp_path: Path, compose: str) -> None:
    folder = make_project(tmp_path, "app", compose)
    assert cs.has_compose_file(folder)


def test_has_compose_file_missing(cs: ModuleType, tmp_path: Path) -> None:
    assert not cs.has_compose_file(tmp_path)


def test_is_generated(cs: ModuleType, tmp_path: Path) -> None:
    gen = tmp_path / "gen"
    gen.write_text(cs.header("t") + "rest\n")
    other = tmp_path / "other"
    other.write_text("# hand written\n")
    empty = tmp_path / "empty"
    empty.write_text("")
    assert cs.is_generated(gen)
    assert not cs.is_generated(other)
    assert not cs.is_generated(empty)


def test_capture_success_and_failure(cs: ModuleType) -> None:
    assert cs.capture(["echo", "hi"]) == "hi\n"
    assert cs.capture(["false"]) is None
    assert cs.capture(["/nonexistent/binary"]) is None


def test_target_unit(cs: ModuleType) -> None:
    text = cs.target_unit("myapp")
    assert "Description=All compose apps (myapp)" in text
    assert "WantedBy=multi-user.target" in text


def test_project_unit(cs: ModuleType) -> None:
    text = cs.project_unit("myapp", "jellyfin", Path("/opt/jellyfin"), "/usr/bin/docker")
    assert "WorkingDirectory=/opt/jellyfin" in text
    assert "ExecStart=/usr/bin/docker compose up -d --wait --wait-timeout 240" in text
    assert "ExecStop=/usr/bin/docker compose stop" in text
    assert "PartOf=myapp.target" in text
    assert "OnFailure=" not in text
    assert "WantedBy=myapp.target" in text


def test_project_unit_notifies_on_failure(cs: ModuleType) -> None:
    text = cs.project_unit("myapp", "jellyfin", Path("/opt/jellyfin"), "/usr/bin/docker", ntfy=True)
    assert "OnFailure=myapp-ntfy-notify@%n.service" in text


def test_ntfy_unit(cs: ModuleType) -> None:
    text = cs.ntfy_unit("myapp", "https://ntfy.example/my-topic", "/etc/ntfy/token", "/usr/bin/python3")
    assert "Description=Notify ntfy when a Compose service fails to start" in text
    assert "https://ntfy.example/my-topic" in text
    assert "%i" in text
    assert "/etc/ntfy/token" in text
    assert "ExecStart=/usr/bin/python3 -c" in text
    unauthenticated = cs.ntfy_unit("myapp", "https://ntfy.example/my-topic", None, "/usr/bin/python3")
    assert ' %i ""' in unauthenticated


@pytest.mark.parametrize(("with_token", "status"), [(True, 200), (False, 200), (True, 503)])
def test_ntfy_script_posts_failure(cs: ModuleType, tmp_path: Path, with_token: bool, status: int) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("test-token\n")
    requests: list[tuple[str, str | None, str, bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            requests.append((self.path, self.headers["Authorization"], self.headers["Title"], self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(status)
            self.end_headers()

        def log_message(self, _format: str, *_args: object) -> None:
            return None

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                cs.NTFY_SCRIPT,
                f"http://127.0.0.1:{server.server_port}/topic",
                "myapp-jellyfin.service",
                str(token_file) if with_token else "",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    finally:
        server.shutdown()
        thread.join()
        server.server_close()

    assert result.returncode == (0 if status == 200 else 1), result.stderr
    if status != 200:
        assert "ntfy notification failed:" in result.stderr
    assert len(requests) == 1
    assert requests[0] == (
        "/topic",
        "Bearer test-token" if with_token else None,
        "Compose startup failed: myapp-jellyfin.service",
        b"systemd failed to start myapp-jellyfin.service. Check: journalctl -u myapp-jellyfin.service",
    )


def test_ntfy_script_rejects_empty_token(cs: ModuleType, tmp_path: Path) -> None:
    token_file = tmp_path / "token"
    token_file.write_text(" \n")
    result = subprocess.run(
        [sys.executable, "-c", cs.NTFY_SCRIPT, "http://127.0.0.1:1/topic", "app.service", str(token_file)],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode != 0
    assert "ntfy bearer token file is empty" in result.stderr


@pytest.mark.parametrize(
    ("url", "valid"),
    [
        ("https://ntfy.example/my-topic", True),
        ("http://192.168.1.5:8080/topic", True),
        ("https://ntfy.example", False),
        ("ntfy.example/topic", False),
        ("https://ntfy.example:99999/topic", False),
        ("https://ntfy.example/topic name", False),
        ("https://user:pass@ntfy.example/topic", False),
        ("https://ntfy.example/topic#fragment", False),
    ],
)
def test_valid_ntfy_url(cs: ModuleType, url: str, valid: bool) -> None:
    assert cs.valid_ntfy_url(url) is valid


def test_backup_unit_with_and_without_mounts(cs: ModuleType) -> None:
    text = cs.backup_unit("myapp", "/opt/backup.sh", ["/mnt/a", "/mnt/b"], "/bin/systemctl")
    assert "RequiresMountsFor=/mnt/a /mnt/b" in text
    assert "ExecStartPre=/bin/systemctl stop myapp.target" in text
    assert "ExecStart=/opt/backup.sh" in text
    assert "ExecStopPost=/bin/systemctl start myapp.target" in text
    assert "RequiresMountsFor" not in cs.backup_unit("myapp", "/opt/backup.sh", [], "/bin/systemctl")


def test_timer_unit(cs: ModuleType) -> None:
    text = cs.timer_unit("myapp", "*-*-* 03:00:00")
    assert "OnCalendar=*-*-* 03:00:00" in text
    assert "Persistent=true" in text
    assert "WantedBy=timers.target" in text


def test_q_quotes_yaml_scalars(cs: ModuleType) -> None:
    assert cs.q('a "b": c') == '"a \\"b\\": c"'
    assert cs.q("ä") == '"ä"'


def test_borgmatic_config(cs: ModuleType) -> None:
    text = cs.borgmatic_config("myapp", ["/opt/a", "/var/lib/docker/volumes/v"], ["*/cache"], ["ssh://u@h/./r", "/mnt/r"], "/etc/pw", (1, 2, 3))
    lines = text.splitlines()
    assert lines[0].startswith(cs.MARKER)
    assert '    - "/opt/a"' in lines
    assert "exclude_patterns:" in lines
    assert '    - "*/cache"' in lines
    assert '    - path: "ssh://u@h/./r"' in lines
    assert '    - path: "/mnt/r"' in lines
    assert 'encryption_passcommand: "cat /etc/pw"' in lines
    assert "keep_daily: 1" in lines
    assert "keep_weekly: 2" in lines
    assert "keep_monthly: 3" in lines
    assert text.endswith("\n")


def test_borgmatic_config_without_excludes(cs: ModuleType) -> None:
    text = cs.borgmatic_config("myapp", ["/opt/a"], [], ["/mnt/r"], "/etc/pw", (7, 4, 6))
    assert "exclude_patterns" not in text
