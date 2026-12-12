"""
GitHub 项目拆解工具

输入一个 GitHub 链接，clone 到临时目录，抽取 README / 依赖清单 / 入口文件 /
核心源码，喂给 DeepSeek 做架构级分析，输出一份 HTML 报告：
- 需要多少性能（CPU / 内存 / GPU / 存储 / 并发）
- 怎么实现的（技术路线）
- 代码架构（分层 + 数据流）
- 关键代码的实现逻辑

用法：
    python repo_analyzer.py https://github.com/owner/repo
    python repo_analyzer.py owner/repo --output report.html

API Key 解析顺序：--api-key 参数 > DEEPSEEK_API_KEY 环境变量 >
脚本同目录下的 .env 文件（DEEPSEEK_API_KEY=xxx）。
"""

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import webbrowser
from collections import Counter
from datetime import datetime
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ---------------------------------------------------------------------------
# 配置

README_NAMES = {"readme.md", "readme.rst", "readme.txt", "readme"}

MANIFEST_NAMES = {
    "requirements.txt", "pyproject.toml", "setup.py", "setup.cfg", "pipfile",
    "package.json", "go.mod", "cargo.toml", "pom.xml", "build.gradle",
    "build.gradle.kts", "gemfile", "composer.json", "dockerfile",
    "docker-compose.yml", "docker-compose.yaml", "makefile",
}

ENTRYPOINT_NAMES = {
    "main.py", "app.py", "manage.py", "wsgi.py", "asgi.py",
    "index.js", "index.ts", "server.js", "server.ts", "main.go",
    "main.rs", "program.cs", "main.java", "application.java",
}

SOURCE_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".kt",
    ".c", ".cpp", ".cc", ".h", ".hpp", ".rb", ".php", ".cs", ".swift",
    ".scala",
}

SKIP_DIR_PARTS = {
    "node_modules", "vendor", "dist", "build", "third_party", "thirdparty",
    "migrations", "test", "tests", "__pycache__", ".venv", "venv", "target",
    "bin", "obj",
}

EXT_LANGUAGE = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust",
    ".java": "Java", ".kt": "Kotlin", ".c": "C", ".cpp": "C++", ".cc": "C++",
    ".h": "C/C++ Header", ".hpp": "C++ Header", ".rb": "Ruby", ".php": "PHP",
    ".cs": "C#", ".swift": "Swift", ".scala": "Scala",
}

MAX_FILES = 35
PER_FILE_CHAR_CAP = 10_000
TOTAL_CHAR_BUDGET = 150_000
TREE_LINE_CAP = 400

PROVIDERS = {
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "default_model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "bailian": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "env_key": "BAILIAN_API_KEY",
    },
}


# ---------------------------------------------------------------------------
# API key 解析

def _read_env_file(key_name: str) -> str | None:
    env_file = Path(__file__).with_name(".env")
    if not env_file.exists():
        return None
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == key_name:
            return v.strip().strip('"').strip("'")
    return None


def resolve_api_key(cli_key: str | None, provider: str) -> str:
    env_key_name = PROVIDERS[provider]["env_key"]
    if cli_key:
        return cli_key
    env_key = os.environ.get(env_key_name)
    if env_key:
        return env_key
    from_file = _read_env_file(env_key_name)
    if from_file:
        return from_file
    env_file = Path(__file__).with_name(".env")
    print(
        f"未找到 {provider} 的 API Key。请用以下任一方式提供：\n"
        "  1) --api-key sk-xxxx\n"
        f"  2) 设置环境变量 {env_key_name}\n"
        f"  3) 在 {env_file} 写入一行 {env_key_name}=sk-xxxx",
        file=sys.stderr,
    )
    sys.exit(1)


# ---------------------------------------------------------------------------
# 仓库地址处理 & clone

def normalize_repo_url(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("git@github.com:"):
        return raw
    if re.match(r"^[\w.-]+/[\w.-]+$", raw):
        return f"https://github.com/{raw}.git"
    if not raw.startswith(("http://", "https://", "git@")):
        raise ValueError(f"无法识别的仓库地址: {raw}")
    return raw


def repo_name_from_url(url: str) -> str:
    name = url.rstrip("/").split("/")[-1]
    if name.endswith(".git"):
        name = name[: -len(".git")]
    name = name.split(":")[-1]  # git@host:owner/repo 场景兜底
    return name or "repo"


def clone_repo(url: str, dest: str) -> None:
    if shutil.which("git") is None:
        print("未检测到 git，请先安装 git 再运行本工具。", file=sys.stderr)
        sys.exit(1)
    result = subprocess.run(
        ["git", "clone", "--depth", "1", "--single-branch", url, dest],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"git clone 失败：\n{result.stderr}", file=sys.stderr)
        sys.exit(1)


def list_tracked_files(repo_dir: str) -> list[str]:
    result = subprocess.run(
        ["git", "-C", repo_dir, "ls-files"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def _rmtree_force(path: str) -> None:
    def _on_error(func, p, exc_info):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception:
            pass

    shutil.rmtree(path, onerror=_on_error)


# ---------------------------------------------------------------------------
# 文件挑选 & 打包

def is_skippable(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    return any(p.lower() in SKIP_DIR_PARTS for p in parts[:-1])


def pick_files(files: list[str]) -> dict:
    readme, manifests, entrypoints, others = None, [], [], []

    candidates = [f for f in files if not is_skippable(f)]

    for f in candidates:
        base = Path(f).name.lower()
        if base in README_NAMES and readme is None and "/" not in f.replace("\\", "/"):
            readme = f

    if readme is None:
        for f in candidates:
            if Path(f).name.lower() in README_NAMES:
                readme = f
                break

    for f in candidates:
        base = Path(f).name.lower()
        if base in MANIFEST_NAMES:
            manifests.append(f)

    for f in candidates:
        base = Path(f).name.lower()
        if base in ENTRYPOINT_NAMES:
            entrypoints.append(f)

    chosen_so_far = {readme, *manifests, *entrypoints} - {None}
    source_candidates = [
        f for f in candidates
        if f not in chosen_so_far and Path(f).suffix.lower() in SOURCE_EXTS
    ]

    def size_of(rel: str, repo_dir: str) -> int:
        try:
            return os.path.getsize(os.path.join(repo_dir, rel))
        except OSError:
            return 0

    return {
        "readme": readme,
        "manifests": manifests,
        "entrypoints": entrypoints,
        "source_candidates": source_candidates,
    }


def read_capped(path: str, cap: int) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    if len(text) > cap:
        return text[:cap] + f"\n\n... [截断，原文件 {len(text)} 字符] ..."
    return text


def detect_languages(files: list[str]) -> list[str]:
    counts = Counter()
    for f in files:
        ext = Path(f).suffix.lower()
        if ext in EXT_LANGUAGE:
            counts[EXT_LANGUAGE[ext]] += 1
    return [lang for lang, _ in counts.most_common(6)]


def build_bundle(repo_dir: str, repo_url: str, repo_name: str, files: list[str]) -> str:
    picked = pick_files(files)
    languages = detect_languages(files)

    budget = TOTAL_CHAR_BUDGET
    sections = []

    tree_lines = files[:TREE_LINE_CAP]
    tree_text = "\n".join(tree_lines)
    if len(files) > TREE_LINE_CAP:
        tree_text += f"\n... 共 {len(files)} 个受版本控制的文件，已截断 ..."
    sections.append(f"## 文件树（git ls-files）\n{tree_text}")
    budget -= len(tree_text)

    def add_file_section(label: str, rel_path: str) -> None:
        nonlocal budget
        if budget <= 0:
            return
        full = os.path.join(repo_dir, rel_path)
        content = read_capped(full, min(PER_FILE_CHAR_CAP, max(budget, 500)))
        block = f"## {label}: {rel_path}\n```\n{content}\n```"
        sections.append(block)
        budget -= len(block)

    if picked["readme"]:
        add_file_section("README", picked["readme"])

    for m in picked["manifests"][:12]:
        add_file_section("依赖/构建清单", m)

    for e in picked["entrypoints"][:8]:
        add_file_section("入口文件", e)

    file_count_used = 2 + len(picked["manifests"][:12]) + len(picked["entrypoints"][:8])
    remaining_slots = max(MAX_FILES - file_count_used, 0)

    ranked = sorted(
        picked["source_candidates"],
        key=lambda rel: os.path.getsize(os.path.join(repo_dir, rel)) if os.path.exists(os.path.join(repo_dir, rel)) else 0,
        reverse=True,
    )
    for rel in ranked[:remaining_slots]:
        if budget <= 0:
            break
        add_file_section("核心源码", rel)

    header = (
        f"# 仓库: {repo_name}\n"
        f"# 地址: {repo_url}\n"
        f"# 追踪文件总数: {len(files)}\n"
        f"# 检测到的主要语言: {', '.join(languages) if languages else '未知'}\n"
    )
    return header + "\n\n" + "\n\n".join(sections)


# ---------------------------------------------------------------------------
# LLM 分析

SYSTEM_PROMPT = """你是一名资深软件架构师。你会收到一个 GitHub 项目的文件树、README、\
依赖清单、入口文件和部分核心源码（内容可能因篇幅被截断）。请基于这些材料，对项目做一次架构级拆解。

只输出一个 JSON 对象，不要输出任何 markdown 代码块标记、不要输出解释性文字。JSON 必须严格符合下面的结构（字段名不可更改，值全部用中文撰写，除非是代码标识符/文件路径本身）：

{
  "project_name": "项目名称",
  "repo_summary": "2-4句话概括这个项目是做什么的、解决什么问题",
  "tech_stack": {
    "primary_language": "主语言",
    "languages": ["用到的语言列表"],
    "frameworks": ["框架/核心库列表"],
    "key_dependencies": ["关键第三方依赖，附一句作用说明，如 'redis - 缓存与队列'"]
  },
  "performance_requirements": {
    "summary": "一段话总述这个项目跑起来大概需要什么量级的资源",
    "cpu": "CPU 需求描述，给出量级建议，例如 2 vCPU 起步",
    "memory": "内存需求描述，给出量级建议",
    "gpu": "是否需要 GPU，如果需要说明型号/显存量级；不需要就说明‘无需 GPU’及原因",
    "storage": "存储需求，如数据库大小增长趋势、是否需要对象存储等",
    "network": "网络/带宽需求，如是否有大量出站请求、是否需要低延迟",
    "concurrency": "并发/吞吐相关描述，单机大致能扛多少请求或任务",
    "scaling_notes": "水平/垂直扩展建议，扩展的瓶颈点在哪"
  },
  "implementation_approach": "多段落说明这个项目是怎么实现的：整体技术路线、关键设计决策、为什么这么设计（用 \\n\\n 分段）",
  "architecture": {
    "summary": "一段话总述整体架构风格（如分层单体/微服务/事件驱动等）",
    "layers": [
      {"name": "层/模块名称", "description": "这一层做什么", "key_modules": ["涉及到的关键文件或目录"]}
    ],
    "data_flow": "端到端描述一次典型请求/数据是如何在各层之间流转的"
  },
  "key_code_logic": [
    {"file": "相对文件路径", "symbol": "核心函数/类/区域名", "explanation": "解释这段代码的核心逻辑、算法或设计技巧，而不是复述代码字面意思"}
  ],
  "investor_perspective": {
    "summary": "一段话总结：如果你是投资人，这个项目值不值得投？核心判断是什么",
    "market_position": "在市场中的定位——解决了什么真实需求、目标用户是谁",
    "moat": "护城河分析——技术壁垒、网络效应、先发优势或其他难以复制的优势",
    "risks": "投资风险——团队、市场、技术、竞争等维度的关键风险",
    "valuation_signal": "如果有估值信号（Star数、用户量、社区活跃度等）给出判断；如果是早期项目，给一个合理估值区间",
    "verdict": "一句话投资结论：投/不投/观望，为什么"
  },
  "bigtech_perspective": {
    "summary": "一段话总结：如果大厂（如阿里/腾讯/字节/微软/Google）看这个项目，会怎么想",
    "threat_level": "对大厂同类产品的威胁程度：无威胁/低/中/高，为什么",
    "copy_or_buy": "大厂该抄还是该收购？给出理由",
    "strategic_value": "这个项目对大厂有什么战略价值——补短板、防御性布局、生态卡位还是人才收购",
    "time_to_replicate": "大厂复刻这个项目需要多长时间和资源",
    "verdict": "一句话大厂视角结论"
  }
}

layers 给 3-7 个，key_code_logic 挑最重要的 6-12 个，都必须来自材料中真实出现的文件路径，不要编造不存在的文件。investor_perspective 和 bigtech_perspective 要尖锐、有洞察力，不要泛泛而谈。如果某些材料缺失，基于代码本身合理推断，并说明推断依据。"""


def call_llm(bundle_text: str, api_key: str, base_url: str, model: str, max_tokens: int) -> dict:
    try:
        from openai import OpenAI
    except ImportError:
        print("缺少依赖，请先运行: pip install openai", file=sys.stderr)
        sys.exit(1)

    client = OpenAI(api_key=api_key, base_url=base_url)
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": bundle_text},
        ],
        response_format={"type": "json_object"},
        max_tokens=max_tokens,
        temperature=0.3,
    )
    content = response.choices[0].message.content or ""
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        print("模型返回内容无法解析为 JSON，原始输出如下：\n" + content, file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# HTML 渲染（Stripe 设计范式）

def esc(s) -> str:
    if s is None:
        return ""
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def pill(text: str) -> str:
    return f'<span class="pill">{esc(text)}</span>'


def render_html(data: dict, repo_url: str, repo_name: str, model: str) -> str:
    tech = data.get("tech_stack", {}) or {}
    perf = data.get("performance_requirements", {}) or {}
    arch = data.get("architecture", {}) or {}
    layers = arch.get("layers", []) or []
    key_logic = data.get("key_code_logic", []) or []

    lang_pills = "".join(pill(x) for x in tech.get("languages", []) or [])
    framework_pills = "".join(pill(x) for x in tech.get("frameworks", []) or [])
    dep_items = "".join(f"<li>{esc(x)}</li>" for x in tech.get("key_dependencies", []) or [])

    perf_tiles = ""
    for label, key in [
        ("CPU", "cpu"), ("内存", "memory"), ("GPU", "gpu"),
        ("存储", "storage"), ("网络", "network"), ("并发/吞吐", "concurrency"),
    ]:
        val = perf.get(key) or "未提及"
        perf_tiles += f"""
        <div class="stat-tile">
          <div class="stat-label">{label}</div>
          <div class="stat-value">{esc(val)}</div>
        </div>"""

    layer_cards = ""
    for i, layer in enumerate(layers, 1):
        modules = "".join(pill(m) for m in layer.get("key_modules", []) or [])
        layer_cards += f"""
        <div class="layer-card">
          <div class="layer-index">{i:02d}</div>
          <div class="layer-body">
            <div class="layer-name">{esc(layer.get('name'))}</div>
            <div class="layer-desc">{esc(layer.get('description'))}</div>
            <div class="layer-modules">{modules}</div>
          </div>
        </div>"""

    inv = data.get('investor_perspective', {}) or {}
    bt = data.get('bigtech_perspective', {}) or {}

    logic_cards = ""
    for item in key_logic:
        logic_cards += f"""
        <div class="logic-card">
          <div class="logic-file">{esc(item.get('file'))}</div>
          <div class="logic-symbol">{esc(item.get('symbol'))}</div>
          <div class="logic-explain">{esc(item.get('explanation'))}</div>
        </div>"""

    impl_paragraphs = "".join(
        f"<p>{esc(p)}</p>" for p in (data.get("implementation_approach") or "").split("\n\n") if p.strip()
    )

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{esc(data.get('project_name') or repo_name)} · 项目拆解报告</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500&display=swap" rel="stylesheet">
<style>
  :root {{
    --primary: #533afd;
    --primary-deep: #4434d4;
    --brand-dark: #1c1e54;
    --ink: #0d253d;
    --ink-mute: #64748d;
    --canvas: #ffffff;
    --canvas-soft: #f6f9fc;
    --canvas-cream: #f5e9d4;
    --hairline: #e3e8ee;
    --pill-bg: #b9b9f9;
    --pill-text: #4434d4;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: 'Inter', -apple-system, 'Segoe UI', sans-serif;
    font-feature-settings: 'ss01';
    font-weight: 300;
    color: var(--ink);
    background: var(--canvas);
    line-height: 1.5;
  }}
  .hero {{
    position: relative;
    padding: 64px 24px 56px;
    background: var(--brand-dark);
    color: #fff;
    overflow: hidden;
  }}
  .hero::before {{
    content: '';
    position: absolute;
    inset: 0;
    background:
      radial-gradient(circle at 15% 20%, rgba(245,233,212,0.25), transparent 40%),
      radial-gradient(circle at 85% 10%, rgba(234,34,97,0.30), transparent 45%),
      radial-gradient(circle at 60% 80%, rgba(83,58,253,0.45), transparent 50%),
      radial-gradient(circle at 30% 90%, rgba(249,107,238,0.20), transparent 40%);
    filter: blur(40px);
  }}
  .hero-inner {{ position: relative; max-width: 960px; margin: 0 auto; }}
  .hero-eyebrow {{
    display: inline-block;
    font-size: 10px;
    font-weight: 400;
    letter-spacing: 0.1px;
    text-transform: uppercase;
    background: rgba(255,255,255,0.12);
    padding: 4px 10px;
    border-radius: 9999px;
    margin-bottom: 16px;
  }}
  .hero h1 {{
    font-size: 40px;
    font-weight: 300;
    letter-spacing: -0.9px;
    line-height: 1.1;
    margin: 0 0 16px;
  }}
  .hero p.summary {{
    font-size: 16px;
    font-weight: 300;
    color: rgba(255,255,255,0.82);
    max-width: 720px;
    margin: 0 0 20px;
  }}
  .hero a.repo-link {{
    color: #fff;
    font-size: 13px;
    text-decoration: none;
    border-bottom: 1px solid rgba(255,255,255,0.4);
  }}
  .container {{ max-width: 960px; margin: 0 auto; padding: 48px 24px; }}
  section {{ margin-bottom: 48px; }}
  h2 {{
    font-size: 26px;
    font-weight: 300;
    letter-spacing: -0.26px;
    margin: 0 0 8px;
  }}
  .section-sub {{ color: var(--ink-mute); font-size: 15px; margin: 0 0 24px; }}
  .pill {{
    display: inline-block;
    background: var(--pill-bg);
    color: var(--pill-text);
    font-size: 12px;
    font-weight: 400;
    padding: 4px 10px;
    border-radius: 9999px;
    margin: 0 6px 6px 0;
  }}
  .card {{
    background: #fff;
    border: 1px solid var(--hairline);
    border-radius: 12px;
    padding: 24px 28px;
  }}
  .stat-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 16px;
  }}
  .stat-tile {{
    background: var(--canvas-soft);
    border: 1px solid var(--hairline);
    border-radius: 12px;
    padding: 20px 20px;
  }}
  .stat-label {{
    font-size: 11px;
    font-weight: 400;
    text-transform: uppercase;
    letter-spacing: 0.4px;
    color: var(--ink-mute);
    margin-bottom: 8px;
  }}
  .stat-value {{ font-size: 15px; font-weight: 400; }}
  .impl-card p {{ margin: 0 0 14px; font-size: 15px; }}
  .impl-card p:last-child {{ margin-bottom: 0; }}
  .layer-card {{
    display: flex;
    gap: 16px;
    border: 1px solid var(--hairline);
    border-radius: 12px;
    padding: 20px 24px;
    margin-bottom: 12px;
  }}
  .layer-index {{
    font-size: 20px;
    font-weight: 300;
    color: var(--primary);
    font-feature-settings: 'tnum';
    min-width: 32px;
  }}
  .layer-name {{ font-size: 17px; font-weight: 400; margin-bottom: 6px; }}
  .layer-desc {{ font-size: 14px; color: var(--ink); margin-bottom: 10px; }}
  .data-flow {{
    background: var(--canvas-cream);
    border-radius: 12px;
    padding: 20px 24px;
    font-size: 14px;
    margin-top: 16px;
  }}
  .logic-card {{
    border: 1px solid var(--hairline);
    border-radius: 12px;
    padding: 18px 22px;
    margin-bottom: 12px;
  }}
  .logic-file {{
    font-family: ui-monospace, 'SF Mono', Consolas, monospace;
    font-size: 12px;
    color: var(--primary-deep);
    background: #ecebff;
    display: inline-block;
    padding: 2px 8px;
    border-radius: 4px;
    margin-bottom: 8px;
  }}
  .logic-symbol {{ font-size: 15px; font-weight: 400; margin-bottom: 6px; }}
  .logic-explain {{ font-size: 14px; color: var(--ink); }}
  .dep-card ul {{ margin: 0; padding-left: 18px; font-size: 14px; }}
  .dep-card li {{ margin-bottom: 6px; }}
  footer {{
    border-top: 1px solid var(--hairline);
    padding: 24px;
    text-align: center;
    color: var(--ink-mute);
    font-size: 12px;
  }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #0d1117; color: #e6edf3; }}
    .card, .stat-tile, .layer-card, .logic-card {{ background: #161b22; border-color: #2a313c; }}
    .data-flow {{ background: #2a2418; color: #e6edf3; }}
    .logic-file {{ background: #1f1a4d; color: #b9b9f9; }}
    .section-sub, .stat-label, footer {{ color: #8b98a5; }}
  }}
</style>
</head>
<body>
  <div class="hero">
    <div class="hero-inner">
      <span class="hero-eyebrow">项目拆解报告</span>
      <h1>{esc(data.get('project_name') or repo_name)}</h1>
      <p class="summary">{esc(data.get('repo_summary'))}</p>
      <a class="repo-link" href="{esc(repo_url)}" target="_blank">{esc(repo_url)}</a>
    </div>
  </div>

  <div class="container">

    <section>
      <h2>技术栈</h2>
      <p class="section-sub">主语言：{esc(tech.get('primary_language') or '未知')}</p>
      <div class="card">
        <div style="margin-bottom:16px;">{lang_pills}</div>
        <div style="margin-bottom:16px;">{framework_pills}</div>
        <div class="dep-card"><ul>{dep_items}</ul></div>
      </div>
    </section>

    <section>
      <h2>需要多少性能</h2>
      <p class="section-sub">{esc(perf.get('summary'))}</p>
      <div class="stat-grid">{perf_tiles}</div>
      <div class="data-flow"><strong>扩展建议：</strong> {esc(perf.get('scaling_notes'))}</div>
    </section>

    <section>
      <h2>怎么实现的</h2>
      <div class="card impl-card">{impl_paragraphs}</div>
    </section>

    <section>
      <h2>代码架构</h2>
      <p class="section-sub">{esc(arch.get('summary'))}</p>
      {layer_cards}
      <div class="data-flow"><strong>数据流：</strong> {esc(arch.get('data_flow'))}</div>
    </section>

    <section>
      <h2>关键代码实现逻辑</h2>
      {logic_cards}
    </section>

  </div>


    <section>
      <h2>💰 投资人视角</h2>
      <div class="card" style="margin-bottom:16px;">
        <div class="data-flow"><strong>投资判断：</strong> {esc(inv.get('verdict'))}</div>
        <div style="margin-top:16px;"><strong>市场定位：</strong> {esc(inv.get('market_position'))}</div>
        <div style="margin-top:12px;"><strong>护城河：</strong> {esc(inv.get('moat'))}</div>
        <div style="margin-top:12px;"><strong>风险：</strong> {esc(inv.get('risks'))}</div>
      </div>
      <div class="card">
        <div><strong>估值信号：</strong> {esc(inv.get('valuation_signal'))}</div>
      </div>
    </section>

    <section>
      <h2>🏢 大厂视角</h2>
      <div class="card" style="margin-bottom:16px;">
        <div class="data-flow"><strong>结论：</strong> {esc(bt.get('verdict'))}</div>
        <div style="margin-top:16px;"><strong>威胁等级：</strong> {esc(bt.get('threat_level'))}</div>
        <div style="margin-top:12px;"><strong>抄还是收：</strong> {esc(bt.get('copy_or_buy'))}</div>
        <div style="margin-top:12px;"><strong>战略价值：</strong> {esc(bt.get('strategic_value'))}</div>
        <div style="margin-top:12px;"><strong>复刻成本：</strong> {esc(bt.get('time_to_replicate'))}</div>
      </div>
    </section>

  </div>

  <footer>
    由 repo_analyzer.py 生成 · 模型 {esc(model)} · {esc(generated_at)}
  </footer>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 主流程

def main() -> None:
    parser = argparse.ArgumentParser(description="GitHub 项目拆解工具（生成 HTML 报告）")
    parser.add_argument("repo", help="GitHub 仓库链接，或简写 owner/repo")
    parser.add_argument("--output", "-o", help="输出 HTML 文件路径，默认 <repo名>_analysis.html")
    parser.add_argument("--provider", choices=list(PROVIDERS), default="deepseek", help="LLM 提供方，默认 deepseek")
    parser.add_argument("--model", help="模型名，默认取 provider 的默认模型")
    parser.add_argument("--max-tokens", type=int, default=8000, help="模型输出最大 token 数")
    parser.add_argument("--api-key", help="API Key（不传则读环境变量/.env）")
    parser.add_argument("--no-open", action="store_true", help="生成后不自动打开浏览器")
    args = parser.parse_args()

    provider_cfg = PROVIDERS[args.provider]
    model = args.model or provider_cfg["default_model"]
    api_key = resolve_api_key(args.api_key, args.provider)
    repo_url = normalize_repo_url(args.repo)
    repo_name = repo_name_from_url(repo_url)

    print(f"[1/4] 克隆仓库 {repo_url} ...")
    tmp_dir = tempfile.mkdtemp(prefix="repo_analyzer_")
    try:
        clone_repo(repo_url, tmp_dir)
        files = list_tracked_files(tmp_dir)
        print(f"      共 {len(files)} 个受版本控制的文件")

        print("[2/4] 挑选关键文件并打包上下文 ...")
        bundle_text = build_bundle(tmp_dir, repo_url, repo_name, files)
        print(f"      打包上下文约 {len(bundle_text)} 字符")

        print(f"[3/4] 调用 {model} 分析中（可能需要 1-2 分钟）...")
        data = call_llm(bundle_text, api_key, provider_cfg["base_url"], model, args.max_tokens)

        print("[4/4] 渲染 HTML 报告 ...")
        html = render_html(data, repo_url, repo_name, model)

        output_path = args.output or f"{repo_name}_analysis.html"
        output_path = str(Path(output_path).resolve())
        Path(output_path).write_text(html, encoding="utf-8")
        print(f"完成：{output_path}")

        if not args.no_open:
            webbrowser.open(f"file://{output_path}")
    finally:
        _rmtree_force(tmp_dir)


if __name__ == "__main__":
    main()
