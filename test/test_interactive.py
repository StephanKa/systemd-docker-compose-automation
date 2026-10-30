"""Guided setup tests with terminal answers and external commands faked."""

from __future__ import annotations

import builtins
import json
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import pytest
import questionary
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from conftest import FakeRunner, make_project


class Answer:
    def __init__(self, value: object) -> None:
        self.value = value

    def unsafe_ask(self) -> object:
        if isinstance(self.value, BaseException):
            raise self.value
        return self.value


@pytest.fixture
def terminal(cs: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs.sys.stdin, "isatty", lambda: True)


def prompts(monkeypatch: pytest.MonkeyPatch, answers: list[object]) -> dict[str, dict[str, Any]]:
    pending = iter(answers)
    seen: dict[str, dict[str, Any]] = {}

    def prompt(message: str, **kwargs: Any) -> Answer:
        seen[message] = kwargs
        value = next(pending)
        validate = kwargs.get("validate")
        if validate is not None and isinstance(value, str):
            assert validate(value) is True, message
        if "choices" in kwargs and isinstance(value, str):
            assert value in kwargs["choices"]
        return Answer(value)

    for kind in ("text", "confirm", "select", "checkbox"):
        monkeypatch.setattr(questionary, kind, prompt)
    return seen


def base_answers(project: Path, units: Path, mode: str = "No backup") -> list[object]:
    return ["guided", "Enter project directories manually", str(project), "", str(units), mode]


def test_scanned_selection_generates_only_selected_projects(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = tmp_path / "projects"
    service_b = make_project(parent, "serviceB", "docker-compose.yml")
    service_a = make_project(parent, "serviceA", "compose.yaml")
    service_c = make_project(parent, "serviceC", "docker-compose.yaml")
    make_project(parent / "nested", "ignored")
    (parent / "not-a-project").mkdir()
    (parent / "compose.yml").write_text("services: {}\n")
    units = tmp_path / "units"
    units.mkdir()
    config = tmp_path / "borg.yaml"
    inspected: list[Path] = []

    def sources(folder: Path, _docker: str, _external: bool) -> tuple[list[str], list[str], list[str]]:
        inspected.append(folder)
        return [f"/volumes/{folder.name}"], [], []

    monkeypatch.setattr(cs, "project_sources", sources)
    seen = prompts(
        monkeypatch,
        [
            "guided",
            "Scan a parent directory",
            str(parent),
            [str(service_b), str(service_c)],
            str(units),
            "Borgmatic",
            "/repo",
            "",
            str(config),
            "/pass",
            "",
            False,
            "7",
            "4",
            "6",
            "",
            "",
            False,
            False,
            True,
        ],
    )
    cs.main(["-i", "--project-dir", str(parent), str(service_a)])
    choices = seen["Select Compose projects (Space toggles, Enter accepts):"]["choices"]
    assert [(choice.title, choice.value, choice.checked) for choice in choices] == [
        ("serviceA", str(service_a), True),
        ("serviceB", str(service_b), False),
        ("serviceC", str(service_c), False),
    ]
    assert seen["Parent project directory:"]["default"] == str(parent)
    assert sorted(p.name for p in units.iterdir()) == ["guided-backup.service", "guided-serviceB.service", "guided-serviceC.service", "guided.target"]
    assert inspected == [service_b, service_c]
    cfg = config.read_text()
    assert json.dumps(str(service_b)) in cfg
    assert json.dumps(str(service_c)) in cfg
    assert json.dumps(str(service_a)) not in cfg
    assert "/volumes/serviceB" in cfg
    assert "/volumes/serviceC" in cfg
    assert all("guided-serviceA.service" not in call for call in fake_run.calls)


@pytest.mark.parametrize("answer", [[], None, KeyboardInterrupt(), EOFError()])
def test_cancel_scanned_selection(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: object) -> None:
    make_project(tmp_path, "app")
    seen = prompts(monkeypatch, ["guided", "Scan a parent directory", str(tmp_path), answer])
    with pytest.raises(SystemExit, match="Setup cancelled; no changes made"):
        cs.main(["-i", "--project-dir", str(tmp_path)])
    if answer == []:
        validate = seen["Select Compose projects (Space toggles, Enter accepts):"]["validate"]
        assert isinstance(validate([]), str)
    assert fake_run.calls == []


def test_scan_without_projects(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_project(tmp_path / "nested", "app")
    prompts(monkeypatch, ["guided", "Scan a parent directory", str(tmp_path)])
    with pytest.raises(SystemExit, match="No Compose projects found in immediate subdirectories"):
        cs.main(["-i"])
    assert fake_run.calls == []


def test_scan_read_error(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(_path: Path) -> Any:
        raise PermissionError("access denied")

    monkeypatch.setattr(Path, "iterdir", denied)
    seen = prompts(monkeypatch, ["guided", "Scan a parent directory", str(tmp_path)])
    with pytest.raises(SystemExit, match="Cannot scan project directory.*access denied"):
        cs.main(["-i"])
    assert isinstance(seen["Parent project directory:"]["validate"](str(tmp_path / "missing")), str)
    assert fake_run.calls == []


def test_project_dir_requires_interactive(cs: ModuleType, fake_run: FakeRunner, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cs.main(["--project-dir", "/projects"])
    assert exc.value.code == 2
    assert "--project-dir requires --interactive" in capsys.readouterr().err
    assert fake_run.calls == []


def test_units_setup(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    units.mkdir()
    seen = prompts(monkeypatch, [*base_answers(project, units), False, False, True])
    cs.main(["--interactive", "--borg-repo", "/old", "--timer", "daily", "--backup-dir", "/old"])
    assert sorted(p.name for p in units.iterdir()) == ["guided-app.service", "guided.target"]
    assert fake_run.calls[-1] == ["/usr/bin/systemctl", "enable", "guided-app.service"]
    assert seen["Continue with this setup?"]["default"] is False
    out = capsys.readouterr().out
    assert "systemd target groups" in out
    assert "disables/removes stale" in out
    assert "Backup: none" in out


@pytest.mark.parametrize("existing", [False, True])
def test_interactive_update(
    cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], existing: bool
) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    units.mkdir()
    if existing:
        (units / "guided.target").write_text(cs.header("guided"))
        (units / "guided-app.service").write_text(cs.header("guided"))
    answers = [*base_answers(project, units), False, False]
    if not existing:
        answers.append(True)
    seen = prompts(monkeypatch, [*answers, True])
    cs.main(["--interactive", "--update"])
    message = "Generate missing services and continue with this update?"
    assert (message in seen) is not existing
    if not existing:
        assert seen[message]["default"] is False
    assert seen["Continue with this setup?"]["default"] is False
    assert "Operation: update" in capsys.readouterr().out
    assert f"WorkingDirectory={project}" in (units / "guided-app.service").read_text()
    assert fake_run.calls[-1] == ["/usr/bin/systemctl", "enable", "guided-app.service"]


@pytest.mark.parametrize("answer", [False, None, KeyboardInterrupt(), EOFError()])
def test_cancel_missing_services_update(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: object) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    units.mkdir()
    stale = units / "guided-old.service"
    stale.write_text(cs.header("guided"))
    prompts(monkeypatch, [*base_answers(project, units), False, False, answer])
    with pytest.raises(SystemExit, match="Setup cancelled; no changes made"):
        cs.main(["-i", "--update"])
    assert list(units.iterdir()) == [stale]
    assert fake_run.calls == []


def test_cancel_final_update_confirmation(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, "app")
    prompts(monkeypatch, [*base_answers(project, tmp_path), False, False, True, False])
    with pytest.raises(SystemExit, match="Setup cancelled; no changes made"):
        cs.main(["-i", "--update"])
    assert not (tmp_path / "guided.target").exists()
    assert fake_run.calls == []


def test_interactive_update_generate_missing_skips_offer(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, "app")
    seen = prompts(monkeypatch, [*base_answers(project, tmp_path), False, True, True])
    cs.main(["-i", "--update", "--generate-missing"])
    assert "Generate missing services and continue with this update?" not in seen
    assert "Continue with this setup?" in seen
    assert fake_run.calls == []
    assert not (tmp_path / "guided.target").exists()


def test_borgmatic_setup(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    units.mkdir()
    config = tmp_path / "borg.yaml"
    passfile = tmp_path / "passphrase"
    monkeypatch.setattr(cs, "project_sources", lambda *_a: (["/volumes/app"], ["/srv/data"], []))
    prompts(
        monkeypatch,
        [
            *base_answers(project, units, "Borgmatic"),
            "/mnt/borg",
            "ssh://user@host/./repo",
            "",
            str(config),
            str(passfile),
            "*/cache",
            "",
            True,
            "14",
            "8",
            "0",
            "/mnt/extra",
            "*-*-* 03:00:00",
            True,
            False,
            True,
        ],
    )
    cs.main(["-i"])
    cfg = config.read_text()
    for expected in ('"/mnt/borg"', '"ssh://user@host/./repo"', '"*/cache"', '"/srv/data"', "keep_daily: 14", "keep_weekly: 8", "keep_monthly: 0"):
        assert expected in cfg
    assert not passfile.exists()
    assert config.stat().st_mode & 0o777 == 0o600
    backup = (units / "guided-backup.service").read_text()
    assert "RequiresMountsFor=/mnt/extra /mnt/borg" in backup
    assert f"--config {config}" in backup
    assert "OnCalendar=*-*-* 03:00:00" in (units / "guided-backup.timer").read_text()
    assert fake_run.calls[-1] == ["/usr/bin/systemctl", "enable", "--now", "guided-backup.timer"]
    assert "does not initialize repositories" in capsys.readouterr().out


def test_custom_backup_preview(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "not-created"
    seen = prompts(monkeypatch, [*base_answers(project, units, "Custom command"), "/opt/backup --all", "/mnt/backup", "daily", True, True, True])
    cs.main(["-i", "--backup-cmd", "/previous", "--borg-repo", "/previous"])
    assert seen["Backup command (absolute executable path plus arguments):"]["default"] == "/previous"
    assert not units.exists()
    assert fake_run.calls == []
    out = capsys.readouterr().out
    assert "ExecStart=/opt/backup --all" in out
    assert "RequiresMountsFor=/mnt/backup" in out
    assert "OnCalendar=daily" in out


def test_cli_values_are_prompt_defaults(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, "app")
    seen = prompts(monkeypatch, [*base_answers(project, tmp_path), False, True, True])
    cs.main(["-i", "-t", "existing", "--unit-dir", str(tmp_path), "--no-start", "--dry-run", str(project)])
    assert seen["Target name:"]["default"] == "existing"
    assert seen["Project directory:"]["default"] == str(project)
    assert seen["Systemd unit directory:"]["default"] == str(tmp_path)
    assert seen["Start project services now as well as enabling them at boot?"]["default"] is False
    assert seen["Preview only, without writing files or running systemctl?"]["default"] is True
    assert fake_run.calls == []


@pytest.mark.parametrize("answer", [False, None, KeyboardInterrupt(), EOFError()])
def test_cancel_before_changes(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: object) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    units.mkdir()
    stale = units / "guided-old.service"
    stale.write_text(cs.header("guided"))
    prompts(monkeypatch, [*base_answers(project, units), True, False, answer])
    with pytest.raises(SystemExit, match="Setup cancelled; no changes made"):
        cs.main(["-i"])
    assert list(units.iterdir()) == [stale]
    assert fake_run.calls == []


@pytest.mark.parametrize("answer", [None, KeyboardInterrupt(), EOFError()])
def test_cancel_during_questions(cs: ModuleType, fake_run: FakeRunner, terminal: None, monkeypatch: pytest.MonkeyPatch, answer: object) -> None:
    prompts(monkeypatch, [answer])
    with pytest.raises(SystemExit, match="Setup cancelled; no changes made"):
        cs.main(["-i"])
    assert fake_run.calls == []


def test_requires_terminal(cs: ModuleType, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs.sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="requires a terminal"):
        cs.main(["-i"])
    assert fake_run.calls == []


def test_missing_framework(cs: ModuleType, fake_run: FakeRunner, terminal: None, monkeypatch: pytest.MonkeyPatch) -> None:
    original_import = builtins.__import__

    def import_without_questionary(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "questionary":
            raise ModuleNotFoundError("No module named 'questionary'")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_questionary)
    with pytest.raises(SystemExit, match="uv sync --extra interactive"):
        cs.main(["-i"])
    assert fake_run.calls == []


def test_noninteractive_requires_folders(cs: ModuleType, fake_run: FakeRunner, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cs.main([])
    assert exc.value.code == 2
    assert "required: FOLDER" in capsys.readouterr().err
    assert fake_run.calls == []


def test_prompt_validation(cs: ModuleType, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, "app")
    seen = prompts(
        monkeypatch,
        [*base_answers(project, tmp_path, "Borgmatic"), "/repo", "", "/config", "/pass", "", False, "7", "4", "6", "", "", True, True],
    )
    cs.interactive_setup(cs.build_parser().parse_args([]))
    validators: list[tuple[str, str]] = [
        ("Target name:", "bad name"),
        ("Project directory:", str(tmp_path / "missing")),
        ("Borg repository path or URL:", " "),
        ("Keep daily:", "-1"),
        ("Keep weekly:", "1.5"),
        ("Keep monthly:", "abc"),
    ]
    for message, invalid in validators:
        validator: Callable[[str], bool | str] = seen[message]["validate"]
        assert isinstance(validator(invalid), str)


def test_real_terminal_prompts(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    replies = iter(["\r", "\r", str(project) + "\r", "\r", "\r", "\r", "n", "y", "y"])
    with create_pipe_input() as pipe:

        def wrap(factory: Callable[..., questionary.Question]) -> Callable[..., questionary.Question]:
            def prompt(*args: Any, **kwargs: Any) -> questionary.Question:
                question = factory(*args, **kwargs, input=pipe, output=DummyOutput())
                pipe.send_text(next(replies))
                return question

            return prompt

        for kind in ("text", "confirm", "select"):
            monkeypatch.setattr(questionary, kind, wrap(getattr(questionary, kind)))
        cs.main(["-i", "--unit-dir", str(units)])
    assert not units.exists()
    assert fake_run.calls == []
    out = capsys.readouterr().out
    assert "myapps-app.service" in out
    assert "Start projects now: False" in out
    assert "Preview only: True" in out


def test_real_terminal_checkbox(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    make_project(tmp_path, "serviceA")
    make_project(tmp_path, "serviceB", "compose.yml")
    make_project(tmp_path, "serviceC")
    units = tmp_path / "units"
    replies = iter(["\r", "\r", "\r", " \x1b[B \r", "\r", "\r", "n", "y", "y"])
    with create_pipe_input() as pipe:

        def wrap(factory: Callable[..., questionary.Question]) -> Callable[..., questionary.Question]:
            def prompt(*args: Any, **kwargs: Any) -> questionary.Question:
                question = factory(*args, **kwargs, input=pipe, output=DummyOutput())
                pipe.send_text(next(replies))
                return question

            return prompt

        for kind in ("text", "confirm", "select", "checkbox"):
            monkeypatch.setattr(questionary, kind, wrap(getattr(questionary, kind)))
        cs.main(["-i", "--project-dir", str(tmp_path), "--unit-dir", str(units)])
    assert not units.exists()
    assert fake_run.calls == []
    out = capsys.readouterr().out
    assert "myapps-serviceA.service" in out
    assert "myapps-serviceB.service" in out
    assert "myapps-serviceC.service" not in out
