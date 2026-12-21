"""Built-in input validation must not require an image or provider credentials."""
import io
import json
import os
from unittest.mock import patch

import pytest

from runner.cli import parser
from runner.eval_cli import EVAL_EXIT_ERROR, EVAL_EXIT_PASS, run_eval
from runner.eval_input import combined_skill_case_id


def _input(root, skill, *, unknown=False):
    path = root / "skills" / skill
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text("Method", encoding="utf-8")
    packet = root / f"{skill}.json"
    data = {"skill": skill, "cases": [{"id": "one", "prompt": "Help", "expectations": ["useful"]}]}
    if unknown:
        data["cases"][0]["unknown"] = True
    packet.write_text(json.dumps(data), encoding="utf-8")
    return packet


def _list(*arguments):
    args = parser().parse_args(["eval", "--family", "skill", "--list", *arguments])
    stdout, stderr = io.StringIO(), io.StringIO()

    def invoke(_):
        pytest.fail("offline input validation must not invoke a model")

    with patch.dict(os.environ, {}, clear=True):
        code = run_eval(args, stdout=stdout, stderr=stderr, invoker=invoke)
    return code, stdout.getvalue(), stderr.getvalue()


def test_single_skill_input_list_without_provider_or_image(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    packet = _input(tmp_path, "helper")
    code, stdout, stderr = _list("--input", str(packet))
    assert code == EVAL_EXIT_PASS, stderr
    assert stdout.splitlines() == ["skill:helper:one\truntime\t"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["helper.json", "skills"]


def test_combined_list_reports_selectors_and_rejects_entire_invalid_input_set(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    first = _input(tmp_path, "helper")
    second = _input(tmp_path, "another")
    arguments = ["--input", str(first), "--skill", "helper",
                 "--input", str(second), "--skill", "another"]
    code, stdout, stderr = _list(*arguments)
    assert code == EVAL_EXIT_PASS, stderr
    assert {line.split("\t")[0] for line in stdout.splitlines()} == {
        combined_skill_case_id("helper", "one"), combined_skill_case_id("another", "one")
    }
    invalid = json.loads(second.read_text())
    invalid["cases"][0]["unknown"] = True
    second.write_text(json.dumps(invalid))
    code, stdout, stderr = _list(*arguments)
    assert code == EVAL_EXIT_ERROR
    assert stdout == ""
    assert "unknown field" in stderr


def test_list_rejects_missing_installed_skill_and_live_selection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    packet = _input(tmp_path, "helper")
    code, stdout, stderr = _list("--input", str(packet), "--all")
    assert code == EVAL_EXIT_ERROR
    assert "cannot be combined" in stderr
    (tmp_path / "skills" / "helper" / "SKILL.md").unlink()
    code, stdout, stderr = _list("--input", str(packet))
    assert code == EVAL_EXIT_ERROR
    assert stdout == ""
    assert "no safe SKILL.md" in stderr
