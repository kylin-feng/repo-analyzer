import re

import repo_analyzer as ra
from helpers import assert_balanced_html


def test_esc_escapes_quotes_and_angle_brackets():
    assert ra.esc('a"b<c&d\'e') == "a&quot;b&lt;c&amp;d&#x27;e"
    assert ra.esc(None) == ""
    assert ra.esc(123) == "123"


def test_render_html_survives_malformed_model_output():
    data = {
        "project_name": ["Weird", "Name"],
        "repo_summary": 123,
        "tech_stack": ["Python"],  # 期望 dict，实际 list
        "performance_requirements": {
            "summary": ["第一行", "第二行"],
            "cpu": 2,
            "memory": None,
        },
        "implementation_approach": ["第一段", "第二段"],
        "architecture": {
            "summary": ["s1", "s2"],
            "layers": "not-a-list",
            "data_flow": 3,
        },
        "key_code_logic": "not-a-list",
        "investor_perspective": {
            "summary": "INV-SUM",
            "verdict": "投",
        },
        "bigtech_perspective": "not-a-dict",
    }

    html = ra.render_html(
        data, "https://github.com/o/r", "r", "model-x"
    )
    assert "<html" in html
    assert "投资人视角" in html
    assert "大厂视角" in html
    assert "INV-SUM" in html
    assert "第一段" in html
    assert "model-x" in html
    assert_balanced_html(html)


def test_render_html_handles_empty_data():
    html = ra.render_html({}, "https://github.com/o/r", "r", "m")
    assert "主语言：未知" in html
    assert_balanced_html(html)


def test_investor_and_bigtech_sections_are_inside_container_with_summaries():
    data = {
        "project_name": "Demo",
        "investor_perspective": {"summary": "INV-SUM", "verdict": "投资"},
        "bigtech_perspective": {"summary": "BT-SUM", "verdict": "观望"},
    }
    html = ra.render_html(data, "https://github.com/o/r", "r", "m")

    container_start = html.index('<div class="container">')
    footer_start = html.index("<footer>")
    assert container_start < footer_start
    region = html[container_start:footer_start]
    assert "投资人视角" in region
    assert "大厂视角" in region
    assert "INV-SUM" in region
    assert "BT-SUM" in region

    assert "fonts.googleapis.com" not in html
    assert "💰" not in html
    assert "🏢" not in html


def test_repo_link_is_escaped_and_has_noopener():
    url = 'https://github.com/o/r" onmouseover="alert(1)'
    html = ra.render_html({"project_name": "x"}, url, "r", "m")

    match = re.search(r'<a class="repo-link" href="([^"]*)"', html)
    assert match is not None
    href = match.group(1)
    assert "&quot;" in href
    assert '"' not in href
    assert 'rel="noopener noreferrer"' in html


def test_render_html_accepts_scalar_strings_for_list_fields():
    data = {
        "project_name": "Demo",
        "tech_stack": {
            "languages": "Python",
            "frameworks": "Django",
            "key_dependencies": "redis - 缓存",
        },
        "architecture": {
            "layers": [
                {
                    "name": "入口层",
                    "description": "处理请求",
                    "key_modules": "main.py",
                }
            ]
        },
    }
    html = ra.render_html(data, "https://github.com/o/r", "r", "m")

    assert '<span class="pill">Python</span>' in html
    assert '<span class="pill">Django</span>' in html
    assert "<li>redis - 缓存</li>" in html
    assert '<span class="pill">main.py</span>' in html
    assert_balanced_html(html)


def test_as_text_list_handles_scalar_and_empty_values():
    assert ra._as_text_list("Python") == ["Python"]
    assert ra._as_text_list("") == []
    assert ra._as_text_list(None) == []
    assert ra._as_text_list(["a", "b"]) == ["a", "b"]


def test_render_html_type_coercion_helpers():
    assert ra._as_dict("x") == {}
    assert ra._as_list("x") == []
    assert ra._as_list([1, 2]) == [1, 2]
    assert ra._as_text(["a", "b"]) == "a\nb"
    assert ra._as_text(True) == "是"
    assert ra._as_text({"a": 1}) == ""
    assert ra._as_text_list(["a", 1, None, {"x": 1}]) == ["a", "1"]


def test_pill_escapes_content():
    assert ra.pill('<script>"x"') == (
        '<span class="pill">&lt;script&gt;&quot;x&quot;</span>'
    )