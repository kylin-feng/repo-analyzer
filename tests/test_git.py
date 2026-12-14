import subprocess

import pytest

import repo_analyzer as ra


def test_run_git_sets_noninteractive_safe_subprocess_options(monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(ra.shutil, "which", lambda name: "git")
    monkeypatch.setattr(ra.subprocess, "run", fake_run)

    result = ra.run_git(["ls-files"], cwd="/tmp/repo", timeout=42)

    assert result.returncode == 0
    assert captured["command"] == ["git", "-C", "/tmp/repo", "ls-files"]
    kwargs = captured["kwargs"]
    assert kwargs["timeout"] == 42
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["errors"] == "replace"
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert kwargs["env"]["GCM_INTERACTIVE"] == "never"


def test_run_git_timeout_raises_git_error(monkeypatch):
    def fake_run(command, **kwargs):
        raise subprocess.TimeoutExpired(cmd=command, timeout=1)

    monkeypatch.setattr(ra.shutil, "which", lambda name: "git")
    monkeypatch.setattr(ra.subprocess, "run", fake_run)

    with pytest.raises(ra.GitError) as excinfo:
        ra.run_git(["clone", "x"], timeout=1)
    assert "超时" in str(excinfo.value)


def test_run_git_nonzero_exit_raises_git_error_with_stderr(monkeypatch):
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(
            command, 128, stdout="", stderr="fatal: not a git repository"
        )

    monkeypatch.setattr(ra.shutil, "which", lambda name: "git")
    monkeypatch.setattr(ra.subprocess, "run", fake_run)

    with pytest.raises(ra.GitError) as excinfo:
        ra.run_git(["status"])
    message = str(excinfo.value)
    assert "退出码 128" in message
    assert "fatal: not a git repository" in message


def test_run_git_missing_binary_raises_git_error(monkeypatch):
    monkeypatch.setattr(ra.shutil, "which", lambda name: None)
    with pytest.raises(ra.GitError) as excinfo:
        ra.run_git(["status"])
    assert "git" in str(excinfo.value)