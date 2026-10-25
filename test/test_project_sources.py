"""Tests for project_sources() with docker calls replaced by canned output."""

from __future__ import annotations

import json
import socket
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from conftest import make_project


def fake_capture(config: dict[str, Any] | str | None, mountpoints: dict[str, str]) -> Callable[..., str | None]:
    def capture(cmd: Sequence[str], cwd: Path | None = None) -> str | None:
        if list(cmd[1:3]) == ["compose", "config"]:
            if config is None or isinstance(config, str):
                return config
            return json.dumps(config)
        if list(cmd[1:3]) == ["volume", "inspect"]:
            return mountpoints.get(cmd[-1], "")
        raise AssertionError(f"unexpected command {cmd}")

    return capture


def test_compose_config_fails(cs: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs, "capture", fake_capture(None, {}))
    volumes, binds, notes = cs.project_sources(tmp_path, "docker", False)
    assert (volumes, binds) == ([], [])
    assert "failed" in notes[0]


def test_compose_config_invalid_json(cs: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs, "capture", fake_capture("not json", {}))
    volumes, binds, notes = cs.project_sources(tmp_path, "docker", False)
    assert (volumes, binds) == ([], [])
    assert "invalid JSON" in notes[0]


def test_named_volumes(cs: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = {"volumes": {"data": {"name": "app_data"}, "missing": {"name": "app_missing"}, "noname": {}}}
    monkeypatch.setattr(cs, "capture", fake_capture(config, {"app_data": "/var/lib/docker/volumes/app_data/_data\n"}))
    volumes, binds, notes = cs.project_sources(tmp_path, "docker", False)
    assert volumes == ["/var/lib/docker/volumes/app_data/_data"]
    assert binds == []
    assert notes == [f"{tmp_path.name}: volume app_missing does not exist yet, skipped"]


@pytest.mark.parametrize("include", [True, False])
def test_bind_mounts(cs: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, include: bool) -> None:
    project = make_project(tmp_path, "app")
    inside = project / "config"
    inside.mkdir()
    outside = tmp_path / "media"
    outside.mkdir()
    sock_path = tmp_path / "s"
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(sock_path))
    try:
        services = {
            "web": {
                "volumes": [
                    {"type": "bind", "source": str(inside)},
                    {"type": "bind", "source": str(outside)},
                    {"type": "bind", "source": str(sock_path)},
                    {"type": "bind", "source": "/var/run/docker.sock"},
                    {"type": "bind", "source": str(tmp_path / "does-not-exist")},
                    {"type": "volume", "source": "data"},
                    {"type": "bind"},
                ]
            },
            "nothing": {},
        }
        monkeypatch.setattr(cs, "capture", fake_capture({"services": services}, {}))
        volumes, binds, notes = cs.project_sources(project, "docker", include)
    finally:
        sock.close()
    assert volumes == []
    if include:
        assert binds == [str(outside)]
        assert notes == []
    else:
        assert binds == []
        assert len(notes) == 1
        assert str(outside) in notes[0]
        assert "--include-external-binds" in notes[0]
