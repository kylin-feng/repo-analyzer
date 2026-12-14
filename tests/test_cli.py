import json
from pathlib import Path

import pytest

import repo_analyzer as ra
from helpers import FakeClient, make_response

SAMPLE_PAYLOAD = {
    "project_name": "Demo",
    "repo_summary": "一个演示项目",
    "tech_stack": {
        "primary_language": "Python",
        "languages": ["Python"],
        "frameworks": [],
        "key_dependencies": ["openai - 调用模型"],
    },
    "performance_requirements": {"cpu": "1 vCPU", "memory": "256 MB"},
    "implementation_approach": "第一段\n\n第二段",
    "architecture": {
        "summary": "分层单体",
        "layers": [{"name": "入口层", "description": "处理请求", "key_modules": ["main.py"]}],
        "data_flow": "请求 -> main.py",
    },
    "key_code_logic": [
        {"file": "main.py", "symbol": "main", "explanation": "入口函数"}
    ],
    "investor_perspective": {"summary": "早期项目", "verdict": "观望"},
    "bigtech_perspective": {"summary": "威胁低", "verdict": "不收购"},
}


def _clone_stub(url, dest):
    Path(dest, "README.md").write_text("# Demo\n\n演示仓库。\n", encoding="utf-8")
    Path(dest, "main.py").write_text("def main():\n    return 1\n", encoding="utf-8")


def _list_stub(dest):
    return ["README.md", "main.py"]


def test_version_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        ra.build_parser().parse_args(["--version"])
    assert excinfo.value.code == 0
    assert "0.2.0" in capsys.readouterr().out


def test_invalid_repo_exits_2(capsys):
    with pytest.raises(SystemExit) as excinfo:
        ra.main(["not-a-repo"])
    assert excinfo.value.code == 2
    assert "错误" not in capsys.readouterr().out


def test_cli_credential_error_does_not_echo_token(capsys):
    with pytest.raises(SystemExit) as excinfo:
        ra.main(["https://ghp_SECRETTOKEN@github.com/o/r"])
    assert excinfo.value.code == 2
    assert "ghp_SECRETTOKEN" not in capsys.readouterr().err


def test_missing_api_key_exits_1(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    rc = ra.main(
        [
            "https://github.com/o/r",
            "-o",
            str(tmp_path / "out.html"),
            "--env-file",
            str(tmp_path / "missing.env"),
            "--no-open",
        ]
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "未找到" in err
    assert "API Key" in err


def test_analyze_full_pipeline_offline(tmp_path, capsys):
    client = FakeClient(make_response(json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False)))
    out = tmp_path / "nested" / "report.html"

    result = ra.analyze_repo(
        "https://github.com/o/demo",
        out,
        api_key="test-key-123456",
        open_browser=False,
        clone_fn=_clone_stub,
        list_fn=_list_stub,
        llm_client=client,
    )

    assert result == out.resolve()
    assert out.exists()
    html = out.read_text(encoding="utf-8")
    assert "Demo" in html
    assert "投资人视角" in html

    json_path = Path(str(out.resolve()) + ".json")
    assert json_path.exists()
    assert json.loads(json_path.read_text(encoding="utf-8")) == SAMPLE_PAYLOAD


def test_analyze_no_save_json(tmp_path):
    client = FakeClient(make_response(json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False)))
    out = tmp_path / "report.html"
    ra.analyze_repo(
        "o/demo",
        out,
        api_key="test-key-123456",
        save_json=False,
        open_browser=False,
        clone_fn=_clone_stub,
        list_fn=_list_stub,
        llm_client=client,
    )
    assert out.exists()
    assert not Path(str(out.resolve()) + ".json").exists()


def test_analyze_empty_repo_stops_before_llm(tmp_path):
    client = FakeClient(make_response("{}"))

    def noop_clone(url, dest):
        return None

    with pytest.raises(ra.RepoAnalyzerError) as excinfo:
        ra.analyze_repo(
            "o/demo",
            tmp_path / "report.html",
            api_key="test-key-123456",
            open_browser=False,
            clone_fn=noop_clone,
            list_fn=lambda dest: [],
            llm_client=client,
        )
    assert "仓库为空" in str(excinfo.value)
    assert client.chat.completions.calls == []


def test_existing_output_requires_force(tmp_path):
    out = tmp_path / "report.html"
    out.write_text("old", encoding="utf-8")

    def must_not_clone(url, dest):
        raise AssertionError("输出文件已存在时不应开始 clone")

    with pytest.raises(ra.OutputError):
        ra.analyze_repo(
            "o/demo",
            out,
            api_key="test-key-123456",
            open_browser=False,
            clone_fn=must_not_clone,
            list_fn=_list_stub,
        )


def test_existing_json_sidecar_requires_force(tmp_path):
    out = tmp_path / "report.html"
    sidecar = ra.analysis_json_path(out)
    sidecar.write_text('{"old": true}', encoding="utf-8")

    def must_not_clone(url, dest):
        raise AssertionError("JSON 已存在时不应开始 clone")

    with pytest.raises(ra.OutputError) as excinfo:
        ra.analyze_repo(
            "o/demo",
            out,
            api_key="test-key-123456",
            open_browser=False,
            clone_fn=must_not_clone,
            list_fn=_list_stub,
        )
    assert "JSON" in str(excinfo.value)
    assert sidecar.read_text(encoding="utf-8") == '{"old": true}'


def test_save_analysis_json_requires_force_directly(tmp_path):
    out = tmp_path / "report.html"
    sidecar = ra.analysis_json_path(out)
    sidecar.write_text('{"old": true}', encoding="utf-8")

    with pytest.raises(ra.OutputError):
        ra.save_analysis_json({"new": True}, out)
    assert sidecar.read_text(encoding="utf-8") == '{"old": true}'

    ra.save_analysis_json({"new": True}, out, force=True)
    assert json.loads(sidecar.read_text(encoding="utf-8")) == {"new": True}


def test_force_overwrites_existing_output(tmp_path):
    out = tmp_path / "report.html"
    out.write_text("old", encoding="utf-8")
    sidecar = ra.analysis_json_path(out)
    sidecar.write_text('{"old": true}', encoding="utf-8")
    client = FakeClient(make_response(json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False)))

    ra.analyze_repo(
        "o/demo",
        out,
        api_key="test-key-123456",
        force=True,
        open_browser=False,
        clone_fn=_clone_stub,
        list_fn=_list_stub,
        llm_client=client,
    )
    assert "Demo" in out.read_text(encoding="utf-8")
    assert json.loads(sidecar.read_text(encoding="utf-8")) == SAMPLE_PAYLOAD


def test_analyze_uses_ssh_clone_url_for_ssh_input(tmp_path):
    captured = {}

    def clone_stub(url, dest):
        captured["url"] = url
        _clone_stub(url, dest)

    client = FakeClient(make_response(json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False)))
    out = tmp_path / "report.html"

    ra.analyze_repo(
        "git@github.com:o/demo.git",
        out,
        api_key="test-key-123456",
        open_browser=False,
        clone_fn=clone_stub,
        list_fn=_list_stub,
        llm_client=client,
    )

    assert captured["url"] == "git@github.com:o/demo.git"
    html = out.read_text(encoding="utf-8")
    assert "https://github.com/o/demo" in html
    assert "git@github.com:o/demo.git" not in html


def test_browser_open_failure_is_reported(tmp_path, capsys):
    client = FakeClient(make_response(json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False)))

    ra.analyze_repo(
        "o/demo",
        tmp_path / "report.html",
        api_key="test-key-123456",
        open_browser=True,
        opener=lambda uri: False,
        clone_fn=_clone_stub,
        list_fn=_list_stub,
        llm_client=client,
    )
    assert "手动打开" in capsys.readouterr().err


def test_browser_open_receives_file_uri(tmp_path):
    client = FakeClient(make_response(json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False)))
    out = tmp_path / "report.html"
    opened = []

    def opener(uri):
        opened.append(uri)
        return True

    ra.analyze_repo(
        "o/demo",
        out,
        api_key="test-key-123456",
        open_browser=True,
        opener=opener,
        clone_fn=_clone_stub,
        list_fn=_list_stub,
        llm_client=client,
    )
    assert opened == [out.resolve().as_uri()]


def test_analyze_rejects_credentialed_url_before_clone(tmp_path):
    def must_not_clone(url, dest):
        raise AssertionError("带凭据的 URL 不应进入 clone 流程")

    with pytest.raises(ra.ConfigError) as excinfo:
        ra.analyze_repo(
            "https://ghp_SECRETTOKEN@github.com/o/r",
            tmp_path / "report.html",
            api_key="test-key-123456",
            open_browser=False,
            clone_fn=must_not_clone,
            list_fn=_list_stub,
        )
    assert "ghp_SECRETTOKEN" not in str(excinfo.value)


def test_render_failure_keeps_raw_json(tmp_path, monkeypatch):
    client = FakeClient(make_response(json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False)))
    out = tmp_path / "report.html"

    def boom(*args, **kwargs):
        raise RuntimeError("模板炸了")

    monkeypatch.setattr(ra, "render_html", boom)

    with pytest.raises(ra.RepoAnalyzerError) as excinfo:
        ra.analyze_repo(
            "o/demo",
            out,
            api_key="test-key-123456",
            open_browser=False,
            clone_fn=_clone_stub,
            list_fn=_list_stub,
            llm_client=client,
        )

    json_path = Path(str(out.resolve()) + ".json")
    assert json_path.exists()
    assert str(json_path) in str(excinfo.value)
    assert not out.exists()