"""The documentation is checked against the program.

Every ``console`` block in the README and in ``docs/`` is run in a temporary
copy of ``examples/`` and its output is compared with what the page shows, and
``docs/reference.md`` has to mention every command line option.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import shlex
import shutil
from pathlib import Path

import pytest

from docuquery import __version__, cli, embeddings, llm

ROOT = Path(__file__).resolve().parent.parent
PAGES = (
    "README.md",
    "docs/tutorial.md",
    "docs/evaluation.md",
    "docs/troubleshooting.md",
    "docs/integration.md",
)
_BLOCK_RE = re.compile(r"^```console\n(.*?)^```$", re.MULTILINE | re.DOTALL)
_TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00")
_APPEND_RE = re.compile(r'echo "([^"]*)" >> (\S+)')


def pending_options() -> set[str]:
    """Options of this round's features that ``docs/reference.md`` does not describe yet.

    Each feature branch lists its new options in ``tests/reference_pending/``,
    one per line. The folder goes away when the reference is written.
    """
    folder = ROOT / "tests" / "reference_pending"
    return {
        line.strip()
        for path in sorted(folder.glob("*.txt"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }


def read_page(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def console_steps(page: str) -> list[tuple[str, str]]:
    """Return ``(command, shown output)`` for every ``$`` line in the page's console blocks."""
    steps: list[tuple[str, str]] = []
    for block in _BLOCK_RE.findall(page):
        for line in block.splitlines():
            if line.startswith("$ "):
                steps.append((line[2:], ""))
            elif steps:
                steps[-1] = (steps[-1][0], steps[-1][1] + line + "\n")
            else:  # pragma: no cover - a block that does not start with a command
                raise AssertionError(f"console block starts with output: {line!r}")
    return steps


def run_step(command: str) -> str:
    """Run one documented command in the current directory and return what it prints."""
    append = _APPEND_RE.fullmatch(command)
    if append:
        with open(append[2], "a", encoding="utf-8", newline="\n") as handle:
            handle.write(append[1] + "\n")
        return ""
    words = shlex.split(command)
    if words[0] != "docuquery":  # pragma: no cover - only reached by a bad page
        raise AssertionError(f"the documentation runs an unknown command: {command}")
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        with contextlib.suppress(SystemExit):
            cli.main(words[1:])
    return output.getvalue()


def normalise(text: str) -> str:
    return _TIME_RE.sub("<time>", text).rstrip("\n")


@pytest.mark.parametrize("name", PAGES)
def test_console_examples_show_what_the_program_prints(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    shutil.copytree(ROOT / "examples", tmp_path / "examples")
    monkeypatch.chdir(tmp_path)
    for variable in (
        llm.API_KEY_ENV_VAR,
        llm.BASE_URL_ENV_VAR,
        llm.MODEL_ENV_VAR,
        llm.TIMEOUT_ENV_VAR,
        embeddings.EMBEDDINGS_URL_ENV_VAR,
        embeddings.EMBEDDINGS_KEY_ENV_VAR,
    ):
        monkeypatch.delenv(variable, raising=False)
    steps = console_steps(read_page(name))
    assert steps, f"{name} has no console examples"
    for command, shown in steps:
        assert normalise(run_step(command)) == normalise(shown), f"{name}: $ {command}"


def _commands() -> dict[str, argparse.ArgumentParser]:
    parser = cli.build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("the parser has no commands")  # pragma: no cover


def _reference_sections() -> dict[str, str]:
    """Split ``docs/reference.md`` at its ``### `docuquery <command>` `` headings."""
    parts = re.split(r"^### `docuquery (\w+)[^\n]*\n", read_page("docs/reference.md"), flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


def test_the_reference_describes_every_command_and_option():
    sections = _reference_sections()
    commands = _commands()
    assert set(sections) == set(commands)
    for name, parser in commands.items():
        section = sections[name].split("\n## ")[0]
        for action in parser._actions:
            for option in action.option_strings:
                if option in ("-h", "--help") or option in pending_options():
                    continue
                assert re.search(rf"`{re.escape(option)}[ `]", section), (
                    f"docs/reference.md does not describe {option} of 'docuquery {name}'"
                )
            if not action.option_strings:
                assert f"`{action.dest}`" in section or action.metavar, (
                    f"docs/reference.md does not describe the argument {action.dest} of {name}"
                )


def test_the_reference_describes_settings_defaults_and_exit_codes():
    reference = read_page("docs/reference.md")
    for name in (
        llm.API_KEY_ENV_VAR,
        llm.BASE_URL_ENV_VAR,
        llm.MODEL_ENV_VAR,
        llm.TIMEOUT_ENV_VAR,
        embeddings.EMBEDDINGS_URL_ENV_VAR,
        embeddings.EMBEDDINGS_KEY_ENV_VAR,
    ):
        assert f"`{name}`" in reference
    assert f"`{llm.DEFAULT_MODEL}`" in reference
    assert "`--version`" in reference
    assert "## Exit codes" in reference
    for command in _commands():
        assert re.search(rf"^\| `{command}` \|", reference, flags=re.M), command


def test_documented_defaults_match_the_parser():
    sections = _reference_sections()
    for name, parser in _commands().items():
        for action in parser._actions:
            if not action.option_strings or action.default in (None, False, [], argparse.SUPPRESS):
                continue
            if action.option_strings[0] in pending_options():
                continue
            default = action.default.as_posix() if isinstance(action.default, Path) else action.default
            row = next(
                line for line in sections[name].splitlines()
                if line.startswith(f"| `{action.option_strings[0]}")
            )
            assert f"`{default}`" in row, f"default of {action.option_strings[0]} in {name}"


def test_the_readme_links_to_every_guide_and_stays_short():
    readme = read_page("README.md")
    for target in (
        "docs/tutorial.md",
        "docs/reference.md",
        "docs/troubleshooting.md",
        "docs/evaluation.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "CHANGELOG.md",
    ):
        assert f"]({target})" in readme, target
        assert (ROOT / target).is_file(), target
    assert len(readme.splitlines()) <= 300
    assert "/releases" in readme


def test_the_readme_states_what_is_stable_and_what_was_not_measured():
    readme = read_page("README.md")
    stability = readme.split("## Stability")[1].split("\n## ")[0]
    assert "0.x" in stability and "docs/integration.md" in stability
    assert f"{'.'.join(__version__.split('.')[:2])}.x" in stability
    assert "not measured" in readme and "fake embedder" in readme
    assert "never a live service" in readme
    assert "docs/integration.md" in ("docs/tutorial.md", *PAGES)
    for page in ("README.md", "docs/evaluation.md"):
        assert "eval examples/eval/handbook.jsonl --index hb.json --hybrid" in read_page(page)


def test_relative_links_in_the_documentation_lead_somewhere():
    pages = ["README.md", "SECURITY.md", "CONTRIBUTING.md", "examples/README.md"]
    pages += [path.relative_to(ROOT).as_posix() for path in sorted((ROOT / "docs").glob("*.md"))]
    for name in pages:
        for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", read_page(name)):
            if "://" in target or target.startswith("mailto:"):
                continue
            assert (ROOT / name).parent.joinpath(target).exists(), f"{name} links to {target}"


def test_the_changelog_has_a_dated_section_for_this_version():
    changelog = read_page("CHANGELOG.md")
    assert re.search(rf"^## {re.escape(__version__)} - \d{{4}}-\d\d-\d\d$", changelog, flags=re.M)


def test_the_measured_numbers_in_the_readme_are_the_ones_eval_prints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    shutil.copytree(ROOT / "examples", tmp_path / "examples")
    monkeypatch.chdir(tmp_path)
    run_step("docuquery index examples/handbook --index handbook.json")
    output = run_step("docuquery eval examples/eval/handbook.jsonl --index handbook.json")
    readme = read_page("README.md")
    rows = [line.split() for line in output.splitlines() if re.match(r"^\w+ +\d+ ", line)]
    assert len(rows) == 5
    for kind, questions, *scores in rows:
        cells = [kind, questions, *(score for score in scores if score != "-")]
        row = next(line for line in readme.splitlines() if line.startswith(f"| {kind} |"))
        assert [cell.strip() for cell in row.strip("|").split("|")][: len(cells)] == cells, kind
    assert os.path.exists("handbook.json")
