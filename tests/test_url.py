import pytest

import repo_analyzer as ra


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("openai/openai-python", "https://github.com/openai/openai-python"),
        ("https://github.com/openai/openai-python", "https://github.com/openai/openai-python"),
        ("https://github.com/openai/openai-python.git", "https://github.com/openai/openai-python"),
        ("https://github.com/openai/openai-python/", "https://github.com/openai/openai-python"),
        ("https://github.com/openai/openai-python?tab=readme", "https://github.com/openai/openai-python"),
        ("https://github.com/openai/openai-python/tree/main/src", "https://github.com/openai/openai-python"),
        ("https://www.github.com/openai/openai-python", "https://github.com/openai/openai-python"),
        ("git@github.com:openai/openai-python.git", "https://github.com/openai/openai-python"),
    ],
)
def test_normalize_repo_url_accepts_supported_forms(raw, expected):
    assert ra.normalize_repo_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "https://ghp_SECRETTOKEN@github.com/o/r",
        "https://user:password@github.com/o/r",
        "http://github.com/o/r",
        "https://gitlab.com/o/r",
        "git@gitlab.com:o/r.git",
        "file:///tmp/repo",
        "foo",
        "https://github.com/o",
        "../..",
        "o/..",
        "o/.",
        "./r",
        "",
    ],
)
def test_normalize_repo_url_rejects_unsupported_or_credentialed(raw):
    with pytest.raises(ValueError):
        ra.normalize_repo_url(raw)


def test_credentialed_url_never_leaks_into_bundle_or_report():
    with pytest.raises(ValueError) as excinfo:
        ra.normalize_repo_url("https://ghp_SECRETTOKEN@github.com/o/r")
    assert "ghp_SECRETTOKEN" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("git@github.com:o/r.git", "git@github.com:o/r.git"),
        ("git@github.com:o/r", "git@github.com:o/r.git"),
        ("https://github.com/o/r?tab=readme", "https://github.com/o/r"),
        ("o/r", "https://github.com/o/r"),
    ],
)
def test_clone_url_keeps_ssh_and_normalizes_https(raw, expected):
    assert ra.clone_url_from_repo(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "https://ghp_SECRETTOKEN@github.com/o/r",
        "git@gitlab.com:o/r.git",
        "../..",
        "o/..",
    ],
)
def test_clone_url_rejects_credentials_hosts_and_dot_segments(raw):
    with pytest.raises(ValueError):
        ra.clone_url_from_repo(raw)


def test_repo_arg_preserves_ssh_for_later_clone():
    assert ra._repo_arg("git@github.com:o/r") == "git@github.com:o/r"


def test_parser_preserves_ssh_repo_value():
    args = ra.build_parser().parse_args(["git@github.com:o/r"])
    assert args.repo == "git@github.com:o/r"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/openai/openai-python", "openai-python"),
        ("https://github.com/openai/openai-python.git", "openai-python"),
        ("https://github.com/o/r?tab=readme", "r"),
        ("https://github.com/o/r/tree/main", "r"),
        ("https://github.com/o/r/", "r"),
        ("git@github.com:o/r.git", "r"),
        ("https://github.com/o/", "repo"),
        ("https://github.com/o/!!!", "repo"),
    ],
)
def test_repo_name_from_url_handles_query_tree_and_odd_names(url, expected):
    assert ra.repo_name_from_url(url) == expected


def test_repo_name_from_url_produces_safe_filename():
    name = ra.repo_name_from_url('https://github.com/o/r?tab=readme&x="bad"')
    assert name == "r"
    assert not any(ch in name for ch in '/\\:*?"<>|')