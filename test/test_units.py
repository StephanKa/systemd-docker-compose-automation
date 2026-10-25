"""Tests for the pure helper and unit/config rendering functions."""

from __future__ import annotations

from pathlib import Path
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
    assert "ExecStart=/usr/bin/docker compose up -d" in text
    assert "ExecStop=/usr/bin/docker compose stop" in text
    assert "PartOf=myapp.target" in text
    assert "WantedBy=myapp.target" in text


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
