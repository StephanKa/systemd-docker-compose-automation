"""Guided setup tests with terminal answers and external commands faked."""

from __future__ import annotations

import argparse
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
    return ["guided", str(units), "Enter project directories manually", str(project), "", "", mode]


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
            str(units),
            "Scan a parent directory",
            str(parent),
            [str(service_b), str(service_c)],
            "",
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
            "Apply all changes",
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
    assert inspected == [service_b, service_c] * 2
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
    seen = prompts(monkeypatch, ["guided", str(tmp_path / "units"), "Scan a parent directory", str(tmp_path), answer])
    with pytest.raises(SystemExit, match="Setup cancelled; no changes made"):
        cs.main(["-i", "--project-dir", str(tmp_path)])
    if answer == []:
        validate = seen["Select Compose projects (Space toggles, Enter accepts):"]["validate"]
        assert isinstance(validate([]), str)
    assert fake_run.calls == []


def test_scan_without_projects(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_project(tmp_path / "nested", "app")
    prompts(monkeypatch, ["guided", str(tmp_path / "units"), "Scan a parent directory", str(tmp_path)])
    with pytest.raises(SystemExit, match="No Compose projects found in immediate subdirectories"):
        cs.main(["-i"])
    assert fake_run.calls == []


def test_scan_read_error(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(_path: Path) -> Any:
        raise PermissionError("access denied")

    monkeypatch.setattr(Path, "iterdir", denied)
    seen = prompts(monkeypatch, ["guided", str(tmp_path / "units"), "Scan a parent directory", str(tmp_path)])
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
    seen = prompts(monkeypatch, [*base_answers(project, units), False, False, "Apply all changes", True])
    cs.main(["--interactive", "--borg-repo", "/old", "--timer", "daily", "--backup-dir", "/old"])
    assert sorted(p.name for p in units.iterdir()) == ["guided-app.service", "guided.target"]
    assert fake_run.calls[-1] == ["/usr/bin/systemctl", "enable", "guided-app.service"]
    assert seen["Continue with this setup?"]["default"] is False
    out = capsys.readouterr().out
    assert "systemd target groups" in out
    assert "disables/removes only approved stale" in out
    assert "Backup: none" in out


@pytest.mark.parametrize("with_token", [False, True])
def test_ntfy_setup(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_token: bool) -> None:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    units.mkdir()
    url = "https://ntfy.example/my-topic"
    token_file = tmp_path / "ntfy-token"
    token_answer = str(token_file) if with_token else ""
    seen = prompts(
        monkeypatch,
        ["guided", str(units), "Enter project directories manually", str(project), "", url, token_answer, "No backup", False, False, "Apply all changes", True],
    )
    cli = ["--interactive", "--ntfy-url", url]
    if with_token:
        cli.extend(["--ntfy-token-file", str(token_file)])
    cs.main(cli)
    assert seen["ntfy publish URL including topic (blank to disable):"]["default"] == url
    assert seen["ntfy bearer token file (optional):"]["default"] == (str(token_file) if with_token else "")
    assert "OnFailure=guided-ntfy-notify@%n.service" in (units / "guided-app.service").read_text()
    notifier = (units / "guided-ntfy-notify@.service").read_text()
    assert url in notifier
    assert (str(token_file) in notifier) is with_token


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
    answers.append("Apply all changes")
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
    prompts(monkeypatch, [*base_answers(project, tmp_path), False, False, True, "Apply all changes", False])
    with pytest.raises(SystemExit, match="Setup cancelled; no changes made"):
        cs.main(["-i", "--update"])
    assert not (tmp_path / "guided.target").exists()
    assert fake_run.calls == []


def test_interactive_update_generate_missing_skips_offer(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, "app")
    seen = prompts(monkeypatch, [*base_answers(project, tmp_path), False, True, "Apply all changes", True])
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
            "Apply all changes",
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
    seen = prompts(monkeypatch, [*base_answers(project, units, "Custom command"), "/opt/backup --all", "/mnt/backup", "daily", True, True, "Apply all changes", True])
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
    seen = prompts(monkeypatch, [*base_answers(project, tmp_path), False, True, "Apply all changes", True])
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
        ("ntfy publish URL including topic (blank to disable):", "ntfy.example/topic"),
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
    replies = iter(["\r", "\r", "\r", str(project) + "\r", "\r", "\r", "\r", "n", "y", "\r", "y"])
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
    replies = iter(["\r", "\r", "\r", "\r", " \x1b[B \r", "\r", "\r", "n", "y", "\r", "y"])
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


@pytest.fixture
def live_setup(cs: ModuleType, tmp_path: Path) -> argparse.Namespace:
    project = make_project(tmp_path, "app")
    units = tmp_path / "units"
    units.mkdir()
    (units / "guided.target").write_text(cs.target_unit("guided"))
    (units / "guided-app.service").write_text(cs.project_unit("guided", "app", project, "/old/docker"))
    args: argparse.Namespace = cs.build_parser().parse_args(["-i", "-t", "guided", "--unit-dir", str(units), "--no-start", str(project)])
    return args


def test_existing_projects_are_discovered(
    cs: ModuleType, fake_run: FakeRunner, terminal: None, live_setup: argparse.Namespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    units = Path(live_setup.unit_dir)
    missing = units / "guided-missing.service"
    missing.write_text(cs.project_unit("guided", "missing", tmp_path / "missing", "/usr/bin/docker"))
    (units / "other-app.service").write_text(cs.project_unit("other", "app", Path(live_setup.folders[0]), "/usr/bin/docker"))
    (units / "guided-foreign.service").write_text("# handwritten\nWorkingDirectory=/foreign\n")
    seen = prompts(
        monkeypatch,
        ["guided", str(units), "Select existing projects", live_setup.folders, "", "No backup", False, True, "Apply all changes", True],
    )
    cs.main(["-i", "-t", "guided", "--unit-dir", str(units)])
    assert seen["Choose project input:"]["default"] == "Select existing projects"
    choices = seen["Select Compose projects (Space toggles, Enter accepts):"]["choices"]
    assert [(choice.value, choice.checked) for choice in choices] == [(live_setup.folders[0], True)]
    out = capsys.readouterr().out
    assert "project directory is unavailable" in out
    assert "other-app.service" not in out
    assert "guided-foreign.service" not in out
    assert missing.exists()
    assert fake_run.calls == []


def test_individual_choices_keep_updated_and_stale_files(
    cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    units = Path(live_setup.unit_dir)
    app = units / "guided-app.service"
    stale = units / "guided-old.service"
    stale.write_text(cs.header("guided"))
    old = app.read_text()
    prompts(monkeypatch, ["Choose changes individually", "Keep existing", "Keep existing", True])
    cs.apply_interactive_setup(live_setup)
    assert app.read_text() == old
    assert stale.exists()
    assert fake_run.calls == [["/usr/bin/systemctl", "enable", "guided.target"], ["/usr/bin/systemctl", "enable", "guided-app.service"]]
    out = capsys.readouterr().out
    assert "-ExecStart=/old/docker compose up -d" in out
    assert "+ExecStart=/usr/bin/docker compose up -d" in out
    assert "unchanged:" in out
    assert "No file changes approved" in out


def test_individual_choices_apply_update_and_remove_stale(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch) -> None:
    units = Path(live_setup.unit_dir)
    target = units / "guided.target"
    target_mtime = target.stat().st_mtime_ns
    stale = units / "guided-old.service"
    stale.write_text(cs.header("guided"))
    foreign = units / "guided-foreign.timer"
    foreign.write_text("# handwritten\n")
    other = units / "guided-other.service"
    other.write_text(cs.header("other"))
    prompts(monkeypatch, ["Choose changes individually", "Update", "Remove", True])
    cs.apply_interactive_setup(live_setup)
    assert "/usr/bin/docker" in (units / "guided-app.service").read_text()
    assert not stale.exists()
    assert foreign.read_text() == "# handwritten\n"
    assert other.read_text() == cs.header("other")
    assert target.stat().st_mtime_ns == target_mtime
    assert fake_run.calls[0] == ["/usr/bin/systemctl", "disable", "--now", stale.name]


@pytest.mark.parametrize("no_start", [False, True])
def test_unchanged_setup_is_not_rewritten(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, no_start: bool) -> None:
    live_setup.no_start = no_start
    app = Path(live_setup.unit_dir) / "guided-app.service"
    app.write_text(cs.project_unit("guided", "app", Path(live_setup.folders[0]), "/usr/bin/docker"))
    mtime = app.stat().st_mtime_ns
    prompts(monkeypatch, ["Apply all changes", True])
    cs.apply_interactive_setup(live_setup)
    assert app.stat().st_mtime_ns == mtime
    assert fake_run.calls == [
        ["/usr/bin/systemctl", "enable", "guided.target"],
        ["/usr/bin/systemctl", "enable", *([] if no_start else ["--now"]), "guided-app.service"],
    ]


def test_refresh_reads_new_disk_content(
    cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app = Path(live_setup.unit_dir) / "guided-app.service"
    seen = prompts(monkeypatch, ["Refresh", "Apply all changes", True])
    fake_select = questionary.select
    calls = 0

    def select(message: str, **kwargs: Any) -> Answer:
        nonlocal calls
        calls += 1
        if calls == 1:
            app.write_text(cs.project_unit("guided", "app", Path(live_setup.folders[0]), "/changed/docker"))
        return Answer(fake_select(message, **kwargs).unsafe_ask())

    monkeypatch.setattr(questionary, "select", select)
    cs.apply_interactive_setup(live_setup)
    assert "Continue with this setup?" in seen
    assert "-ExecStart=/changed/docker compose up -d" in capsys.readouterr().out
    assert "/usr/bin/docker" in app.read_text()
    assert fake_run.calls


def test_edit_setup_rediscovers_projects(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch) -> None:
    units = Path(live_setup.unit_dir)
    project = Path(live_setup.folders[0])
    prompts(
        monkeypatch,
        ["Edit setup", "guided", str(units), "Select existing projects", [str(project)], "", "No backup", False, False, "Apply all changes", True],
    )
    cs.apply_interactive_setup(live_setup)
    assert "/usr/bin/docker" in (units / "guided-app.service").read_text()
    assert fake_run.calls


@pytest.mark.parametrize("change", ["update", "create", "remove"])
def test_changes_after_confirmation_require_new_review(
    cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    units = Path(live_setup.unit_dir)
    app = units / "guided-app.service"
    new = units / "guided-late.timer"
    old = app.read_text()
    prompts(monkeypatch, ["Apply all changes", True, "Cancel"])
    fake_confirm = questionary.confirm

    def confirm(message: str, **kwargs: Any) -> Answer:
        assert fake_run.calls == []
        assert app.read_text() == old
        if change == "update":
            app.write_text(cs.header("guided") + "# concurrent update\n")
        elif change == "create":
            new.write_text(cs.header("guided"))
        else:
            app.unlink()
        return Answer(fake_confirm(message, **kwargs).unsafe_ask())

    monkeypatch.setattr(questionary, "confirm", confirm)
    with pytest.raises(SystemExit, match="Setup cancelled; no changes made"):
        cs.apply_interactive_setup(live_setup)
    assert "changed during review" in capsys.readouterr().out
    assert fake_run.calls == []
    if change == "update":
        assert "# concurrent update" in app.read_text()
    elif change == "create":
        assert new.exists()
    else:
        assert not app.exists()


def test_backup_sources_refresh_before_apply(
    cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "borg.yaml"
    live_setup.borg_config = str(config)
    live_setup.borg_repo = ["/repo"]
    sources = iter([["/volumes/old"], ["/volumes/new"], ["/volumes/new"], ["/volumes/new"]])
    monkeypatch.setattr(cs, "project_sources", lambda *_args: (next(sources), [], []))
    prompts(monkeypatch, ["Apply all changes", True, "Apply all changes", True])
    cs.apply_interactive_setup(live_setup)
    assert "/volumes/new" in config.read_text()
    assert "/volumes/old" not in config.read_text()
    assert config.stat().st_mode & 0o777 == 0o600
    assert "changed during review" in capsys.readouterr().out
    assert fake_run.calls


@pytest.mark.parametrize("content", ["# hand written\n", "# Generated by compose-systemd.py (target: other)\n"])
def test_interactive_refuses_unowned_destination(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, content: str) -> None:
    app = Path(live_setup.unit_dir) / "guided-app.service"
    app.write_text(content)
    with pytest.raises(SystemExit, match="was not generated for target guided"):
        cs.apply_interactive_setup(live_setup)
    assert app.read_text() == content
    assert fake_run.calls == []


def test_read_error_stops_before_changes(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(_path: Path) -> str:
        raise PermissionError("access denied")

    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(SystemExit, match="Cannot read existing units.*access denied"):
        cs.apply_interactive_setup(live_setup)
    assert fake_run.calls == []


def test_skip_creation_does_not_enable_missing_service(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch) -> None:
    app = Path(live_setup.unit_dir) / "guided-app.service"
    app.unlink()
    target = Path(live_setup.unit_dir) / "guided.target"
    target.write_text(cs.header("guided"))
    prompts(monkeypatch, ["Choose changes individually", "Skip creation", "Update", True])
    cs.apply_interactive_setup(live_setup)
    assert not app.exists()
    assert fake_run.calls == [["/usr/bin/systemctl", "daemon-reload"], ["/usr/bin/systemctl", "enable", "guided.target"]]


def test_preview_stale_removal_is_non_destructive(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch) -> None:
    live_setup.dry_run = True
    stale = Path(live_setup.unit_dir) / "guided-old.service"
    stale.write_text(cs.header("guided"))
    prompts(monkeypatch, ["Apply all changes", True])
    cs.apply_interactive_setup(live_setup)
    assert stale.exists()
    assert fake_run.calls == []


@pytest.mark.parametrize("skip", ["target", "backup", "config"])
def test_inconsistent_creation_choices_are_rejected(
    cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, skip: str
) -> None:
    units = Path(live_setup.unit_dir)
    target = units / "guided.target"
    if skip == "target":
        target.unlink()
        answers: list[object] = ["Choose changes individually", "Update", "Skip creation"]
    elif skip == "backup":
        live_setup.backup_cmd = "/backup"
        live_setup.timer = "daily"
        answers = ["Choose changes individually", "Update", "Skip creation", "Create"]
    else:
        live_setup.borg_config = str(tmp_path / "borg.yaml")
        live_setup.borg_repo = ["/repo"]
        monkeypatch.setattr(cs, "project_sources", lambda *_args: ([], [], []))
        answers = ["Choose changes individually", "Skip creation", "Update", "Create"]
    prompts(monkeypatch, answers)
    with pytest.raises(SystemExit, match="Cannot create"):
        cs.apply_interactive_setup(live_setup)
    assert fake_run.calls == []
    assert "/old/docker" in (units / "guided-app.service").read_text()
    assert not (units / "guided-backup.service").exists()


@pytest.mark.parametrize("conflict", ["project", "config"])
def test_conflicting_generated_paths_are_rejected(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, tmp_path: Path, conflict: str) -> None:
    if conflict == "project":
        live_setup.folders = [str(make_project(tmp_path, "backup"))]
        live_setup.backup_cmd = "/backup"
    else:
        live_setup.borg_config = str(Path(live_setup.unit_dir) / "guided-app.service")
        live_setup.borg_repo = ["/repo"]
    with pytest.raises(SystemExit, match="conflicts"):
        cs.apply_interactive_setup(live_setup)
    assert fake_run.calls == []


def test_interrupt_during_apply_does_not_claim_no_changes(cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch) -> None:
    prompts(monkeypatch, ["Apply all changes", True])

    def interrupted(_cmd: list[str], _dry: bool) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cs, "run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        cs.apply_interactive_setup(live_setup)
    assert "/usr/bin/docker" in (Path(live_setup.unit_dir) / "guided-app.service").read_text()
    assert fake_run.calls == []


def test_diff_handles_missing_trailing_newline(
    cs: ModuleType, fake_run: FakeRunner, live_setup: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app = Path(live_setup.unit_dir) / "guided-app.service"
    app.write_text(cs.header("guided") + "old content")
    prompts(monkeypatch, ["Cancel"])
    with pytest.raises(SystemExit, match="Setup cancelled"):
        cs.apply_interactive_setup(live_setup)
    assert "-old content\n\\ No newline at end of file\n+" in capsys.readouterr().out
    assert fake_run.calls == []


def test_existing_borgmatic_service_dropin(cs: ModuleType, fake_run: FakeRunner, terminal: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path / "opt", "app")
    units = tmp_path / "units"
    units.mkdir()
    monkeypatch.setattr(cs, "capture", lambda cmd, cwd=None: "LoadState=loaded\nType=oneshot\n")
    patch = "Drop-in on the service (it keeps its own timer)"
    prompts(
        monkeypatch,
        [*base_answers(project, units, "Existing borgmatic service"), "borgmatic", patch, True, False, "Apply all changes", True],
    )
    cs.main(["-i"])
    assert "ExecStopPost=/usr/bin/systemctl start guided.target" in (units / "borgmatic.service.d" / "guided-compose.conf").read_text()
    assert not (units / "guided-backup.service").exists()
