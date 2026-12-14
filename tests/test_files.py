import os
import shutil
from pathlib import Path

import pytest

import repo_analyzer as ra


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_pick_files_prefers_root_readme_and_skips_noise():
    files = [
        "README.md",
        "docs/README.md",
        "requirements.txt",
        "package.json",
        "node_modules/pkg/package.json",
        "src/main.py",
        "app.py",
        "src/service.py",
        "lib/util.ts",
        "src/bundle.min.js",
        "package-lock.json",
        "tests/test_service.py",
        "src/notes.txt",
    ]
    picked = ra.pick_files(files)

    assert picked["readme"] == "README.md"
    assert "requirements.txt" in picked["manifests"]
    assert "package.json" in picked["manifests"]
    assert "node_modules/pkg/package.json" not in picked["manifests"]
    assert "src/main.py" in picked["entrypoints"]
    assert "app.py" in picked["entrypoints"]
    assert set(picked["source_candidates"]) == {"src/service.py", "lib/util.ts"}


def test_pick_files_falls_back_to_nested_readme():
    picked = ra.pick_files(["docs/README.md", "src/service.py"])
    assert picked["readme"] == "docs/README.md"


def test_is_skippable_only_matches_directory_parts():
    assert ra.is_skippable("node_modules/pkg/index.js") is True
    assert ra.is_skippable("tests/test_x.py") is True
    assert ra.is_skippable("src/node_modules.py") is False
    assert ra.is_skippable("src/service.py") is False


def test_detect_languages_orders_by_file_count():
    langs = ra.detect_languages(["a.py", "b.py", "c.js", "d.ts", "e.unknown"])
    assert langs[:3] == ["Python", "JavaScript", "TypeScript"]


def test_read_capped_reads_and_truncates(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("hello", encoding="utf-8")
    assert ra.read_capped(str(path), 100) == "hello"

    path.write_text("a" * 50, encoding="utf-8")
    text = ra.read_capped(str(path), 10)
    assert text.startswith("a" * 10)
    assert "截断" in text


def test_read_capped_handles_invalid_utf8_and_oversize(tmp_path):
    path = tmp_path / "binary.txt"
    path.write_bytes(b"\xff\xfehello")
    assert "hello" in ra.read_capped(str(path), 100)

    binary = tmp_path / "with-nul.bin"
    binary.write_bytes(b"abc\x00def")
    assert ra.read_capped(str(binary), 100) == ""

    big = tmp_path / "big.txt"
    big.write_bytes(b"x" * 300)
    assert ra.read_capped(str(big), 100, max_bytes=100) == ""


def test_is_safe_regular_file_rejects_traversal(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.py"
    _write(outside, "TOPSECRET")
    assert ra._is_safe_regular_file(str(repo), "../outside.py") is False
    assert ra._safe_size(str(repo), "../outside.py") == -1
    assert ra.read_capped(str(outside), 100, repo_dir=str(repo)) == ""


def test_build_bundle_never_reads_outside_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.py"
    _write(outside, "TOPSECRET-LOCAL-FILE")
    bundle = ra.build_bundle(
        str(repo), "https://github.com/o/r", "r", ["../outside.py"]
    )
    assert "TOPSECRET-LOCAL-FILE" not in bundle


def test_symlink_is_skipped(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.py"
    _write(outside, "TOPSECRET-LOCAL-FILE")
    link = repo / "app.py"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")

    assert ra._is_safe_regular_file(str(repo), "app.py") is False
    assert ra._safe_size(str(repo), "app.py") == -1
    assert ra.read_capped(str(link), 100, repo_dir=str(repo)) == ""
    assert ra.read_capped(str(link), 100) == ""

    bundle = ra.build_bundle(str(repo), "https://github.com/o/r", "r", ["app.py"])
    assert "TOPSECRET-LOCAL-FILE" not in bundle


def test_non_ascii_filename_is_read(tmp_path):
    repo = tmp_path / "repo"
    _write(repo / "中文.py", "print('你好')\n")
    assert "print('你好')" in ra.read_capped(
        str(repo / "中文.py"), 100, repo_dir=str(repo)
    )
    bundle = ra.build_bundle(
        str(repo), "https://github.com/o/r", "r", ["中文.py"]
    )
    assert "print('你好')" in bundle


def test_list_tracked_files_keeps_non_ascii_names(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("当前环境没有 git")
    repo = tmp_path / "repo"
    repo.mkdir()
    ra.run_git(["init", "-q"], cwd=str(repo))
    _write(repo / "中文.py", "print('x')\n")
    ra.run_git(
        ["-c", "user.email=test@example.com", "-c", "user.name=test", "add", "."],
        cwd=str(repo),
    )
    assert "中文.py" in ra.list_tracked_files(str(repo))


def test_build_bundle_respects_total_budget(tmp_path):
    repo = tmp_path / "repo"
    files = []
    payload = "x = 1\n" * 3000
    for index in range(45):
        rel = f"src/mod{index:02d}.py"
        _write(repo / rel, payload)
        files.append(rel)

    bundle = ra.build_bundle(
        str(repo), "https://github.com/o/r", "r", files
    )
    assert len(bundle) <= ra.TOTAL_CHAR_BUDGET
    assert "## 核心源码" in bundle


def test_build_bundle_skips_minified_and_lock_files(tmp_path):
    repo = tmp_path / "repo"
    _write(repo / "src" / "app.js", "console.log(1);\n" * 20)
    _write(repo / "src" / "bundle.min.js", "MINIFIED_MARKER\n")
    _write(repo / "src" / "generated.js", "LONG_LINE_" + "x" * 3000)
    _write(repo / "package-lock.json", "LOCK_MARKER\n")

    picked = ra.pick_files(
        ["src/app.js", "src/bundle.min.js", "src/generated.js", "package-lock.json"]
    )
    assert picked["source_candidates"] == ["src/app.js", "src/generated.js"]

    bundle = ra.build_bundle(
        str(repo),
        "https://github.com/o/r",
        "r",
        ["src/app.js", "src/bundle.min.js", "src/generated.js", "package-lock.json"],
    )
    assert "console.log(1);" in bundle
    assert "MINIFIED_MARKER" not in bundle
    assert "LONG_LINE_" not in bundle
    assert "LOCK_MARKER" not in bundle