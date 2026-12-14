import json

import pytest

import repo_analyzer as ra
from helpers import FakeClient, make_response


def test_call_llm_returns_parsed_dict():
    payload = {"project_name": "demo", "repo_summary": "ok"}
    client = FakeClient(make_response(json.dumps(payload, ensure_ascii=False)))
    data = ra.call_llm("bundle", "key", "https://api.example", "model-x", 1000, client=client)
    assert data == payload
    call = client.chat.completions.calls[0]
    assert call["model"] == "model-x"
    assert call["response_format"] == {"type": "json_object"}
    assert call["messages"][1]["content"] == "bundle"


def test_call_llm_strips_markdown_fence():
    client = FakeClient(make_response('```json\n{"project_name": "demo"}\n```'))
    assert ra.call_llm("b", "k", "u", "m", 10, client=client) == {
        "project_name": "demo"
    }


def test_parse_llm_json_extracts_object_around_text_and_braces_in_strings():
    content = '说明文字 {"repo_summary": "包含 } 和 { 的字符串", "project_name": "x"} 结尾'
    assert ra.parse_llm_json(content) == {
        "repo_summary": "包含 } 和 { 的字符串",
        "project_name": "x",
    }


def test_parse_llm_json_prefers_substantive_object_over_empty_placeholder():
    content = '示例 {} 真正结果 {"project_name": "x", "repo_summary": "y"}'
    assert ra.parse_llm_json(content) == {
        "project_name": "x",
        "repo_summary": "y",
    }


def test_call_llm_rejects_empty_choices():
    from types import SimpleNamespace

    client = FakeClient(SimpleNamespace(choices=[]))
    with pytest.raises(ra.LLMError):
        ra.call_llm("b", "k", "u", "m", 10, client=client)


def test_call_llm_rejects_truncated_output():
    client = FakeClient(make_response('{"project_name": "x"}', finish_reason="length"))
    with pytest.raises(ra.LLMError) as excinfo:
        ra.call_llm("b", "k", "u", "m", 10, client=client)
    assert "max-tokens" in str(excinfo.value)


def test_call_llm_rejects_invalid_json_and_includes_raw_output():
    client = FakeClient(make_response("not json at all"))
    with pytest.raises(ra.LLMError) as excinfo:
        ra.call_llm("b", "k", "u", "m", 10, client=client)
    assert "无法解析" in str(excinfo.value)
    assert "not json at all" in str(excinfo.value)


def test_call_llm_rejects_non_object_json():
    client = FakeClient(make_response("[1, 2, 3]"))
    with pytest.raises(ra.LLMError) as excinfo:
        ra.call_llm("b", "k", "u", "m", 10, client=client)
    assert "顶层不是对象" in str(excinfo.value)


def test_call_llm_wraps_client_errors():
    client = FakeClient(error=RuntimeError("401 invalid key"))
    with pytest.raises(ra.LLMError) as excinfo:
        ra.call_llm("b", "k", "u", "m", 10, client=client)
    assert "调用模型 API 失败" in str(excinfo.value)
    assert "401 invalid key" in str(excinfo.value)


def test_parse_llm_json_wraps_recursion_error():
    deeply_nested = "[" * 5000 + "]" * 5000
    with pytest.raises(ra.LLMError) as excinfo:
        ra.parse_llm_json(deeply_nested)
    message = str(excinfo.value)
    assert "无法解析" in message or "顶层不是对象" in message


def test_call_llm_wraps_recursion_error_from_content():
    deeply_nested = "[" * 5000 + "]" * 5000
    client = FakeClient(make_response(deeply_nested))
    with pytest.raises(ra.LLMError) as excinfo:
        ra.call_llm("b", "k", "u", "m", 10, client=client)
    message = str(excinfo.value)
    assert "无法解析" in message or "顶层不是对象" in message


def test_parse_llm_json_empty_content():
    with pytest.raises(ra.LLMError):
        ra.parse_llm_json("   ")


def test_parse_llm_json_plain_object():
    assert ra.parse_llm_json('{"a": 1}') == {"a": 1}