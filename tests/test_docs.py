from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_public_docs_use_repo_local_test_command_only():
    for name in ("README.md", "CONTRIBUTING.md"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "repos/repo-analyzer/tests" not in text
        assert "工作区根目录" not in text


def test_readme_discloses_sent_file_tree_and_json_validation():
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "文件树（最多 400 个路径）" in text
    assert "JSON 可解析且顶层为对象" in text
    assert "输出 HTML 或 `<output>.json` 已存在时覆盖" in text