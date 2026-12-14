from pathlib import Path

import repo_analyzer as ra

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_pyproject_declares_python_version_entry_point_and_version():
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'requires-python = ">=3.10"' in text
    assert 'repo-analyzer = "repo_analyzer:main"' in text
    assert f'version = "{ra.__version__}"' in text


def test_requirements_has_bounded_openai_dependency():
    text = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "openai>=1.30,<3" in text


def test_ci_installs_package_and_checks_console_script():
    text = (
        REPO_ROOT / ".github" / "workflows" / "ci.yml"
    ).read_text(encoding="utf-8")
    assert "python -m pip install --no-deps ." in text
    assert "repo-analyzer --version" in text
    assert "python -m pytest -q tests" in text