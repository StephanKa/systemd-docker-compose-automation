"""Shared fixtures: load src/compose-systemd.py as a module (its file name is not importable)."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "src" / "compose-systemd.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("compose_systemd", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def cs() -> ModuleType:
    return _load()


class FakeRunner:
    """Records subprocess.run calls instead of executing them."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.fixture
def fake_run(cs: ModuleType, monkeypatch: pytest.MonkeyPatch) -> FakeRunner:
    runner = FakeRunner()
    monkeypatch.setattr(cs.subprocess, "run", runner)
    monkeypatch.setattr(cs.shutil, "which", lambda name: f"/usr/bin/{name}")
    return runner


def make_project(base: Path, name: str, compose: str = "compose.yaml") -> Path:
    folder = base / name
    folder.mkdir(parents=True)
    (folder / compose).write_text("services: {}\n")
    return folder
