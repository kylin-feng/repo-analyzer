import pytest

import repo_analyzer as ra


def test_read_env_file_supports_export_quotes_and_inline_comment(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment line\n"
        'export DEEPSEEK_API_KEY = "abcdef123456"  # 行内注释\n',
        encoding="utf-8",
    )
    assert ra._read_env_file("DEEPSEEK_API_KEY", env_file) == "abcdef123456"


def test_read_env_file_supports_single_quotes_and_plain_values(tmp_path):
    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "BAILIAN_API_KEY='qwen-key-123456' # demo\n"
        "DEEPSEEK_API_KEY=deepseek-key-123456\n",
        encoding="utf-8",
    )
    assert ra._read_env_file("BAILIAN_API_KEY", env_file) == "qwen-key-123456"
    assert ra._read_env_file("DEEPSEEK_API_KEY", env_file) == "deepseek-key-123456"


def test_read_env_file_ignores_placeholder_values(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DEEPSEEK_API_KEY=sk-xxxx\n", encoding="utf-8")
    assert ra._read_env_file("DEEPSEEK_API_KEY", env_file) is None


def test_read_env_file_missing_file_returns_none(tmp_path):
    assert ra._read_env_file("DEEPSEEK_API_KEY", tmp_path / "missing.env") is None


def test_read_env_file_status_distinguishes_missing_and_placeholder(tmp_path):
    missing = tmp_path / "missing.env"
    assert ra._read_env_file_status("DEEPSEEK_API_KEY", missing) == (
        None,
        "missing_file",
    )

    placeholder = tmp_path / "placeholder.env"
    placeholder.write_text("DEEPSEEK_API_KEY=你的key\n", encoding="utf-8")
    assert ra._read_env_file_status("DEEPSEEK_API_KEY", placeholder) == (
        None,
        "invalid",
    )

    other_key = tmp_path / "other.env"
    other_key.write_text("BAILIAN_API_KEY=bailian-key-123456\n", encoding="utf-8")
    assert ra._read_env_file_status("DEEPSEEK_API_KEY", other_key) == (
        None,
        "missing_key",
    )


def test_resolve_api_key_reports_placeholder_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("DEEPSEEK_API_KEY=你的key\n", encoding="utf-8")

    with pytest.raises(ra.ConfigError) as excinfo:
        ra.resolve_api_key(None, "deepseek", env_file=env_file)
    message = str(excinfo.value)
    assert "占位符" in message
    assert str(env_file) in message
    assert "未找到" not in message


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("abcdefgh", True),
        ("test-key-123", True),
        ("sk-abc12345", True),
        ("short", False),
        ("sk-xxxx", False),
        ("sk-xxxxxxxxxxxxxxxx", False),
        ("<你的key>", False),
        ("your-api-key", False),
        ("", False),
    ],
)
def test_is_valid_api_key(value, valid):
    assert ra._is_valid_api_key(value) is valid


def test_resolve_api_key_prefers_cli_over_env_and_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("DEEPSEEK_API_KEY=file-key-123456\n", encoding="utf-8")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "env-key-123456")
    assert (
        ra.resolve_api_key("cli-key-123456", "deepseek", env_file=env_file)
        == "cli-key-123456"
    )


def test_resolve_api_key_prefers_env_over_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("DEEPSEEK_API_KEY=file-key-123456\n", encoding="utf-8")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "env-key-123456")
    assert ra.resolve_api_key(None, "deepseek", env_file=env_file) == "env-key-123456"


def test_resolve_api_key_falls_back_to_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("DEEPSEEK_API_KEY=file-key-123456\n", encoding="utf-8")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert ra.resolve_api_key(None, "deepseek", env_file=env_file) == "file-key-123456"


def test_resolve_api_key_uses_provider_specific_variable(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("BAILIAN_API_KEY=bailian-key-123456\n", encoding="utf-8")
    monkeypatch.delenv("BAILIAN_API_KEY", raising=False)
    assert (
        ra.resolve_api_key(None, "bailian", env_file=env_file)
        == "bailian-key-123456"
    )


def test_resolve_api_key_missing_raises_config_error(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ra.ConfigError) as excinfo:
        ra.resolve_api_key(None, "deepseek", env_file=tmp_path / "missing.env")
    message = str(excinfo.value)
    assert "DEEPSEEK_API_KEY" in message
    assert "--api-key 你的key" in message


def test_resolve_api_key_rejects_placeholder_from_cli(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ra.ConfigError):
        ra.resolve_api_key("sk-xxxx", "deepseek")


def test_resolve_api_key_rejects_placeholder_from_env(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-xxxx")
    with pytest.raises(ra.ConfigError):
        ra.resolve_api_key(None, "deepseek")


def test_resolve_api_key_unknown_provider():
    with pytest.raises(ra.ConfigError):
        ra.resolve_api_key(None, "unknown-provider")