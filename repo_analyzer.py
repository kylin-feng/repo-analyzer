"""
GitHub 项目拆解工具

输入一个 GitHub 链接，clone 到临时目录，抽取 README / 依赖清单 / 入口文件 /
核心源码，喂给大模型做架构级分析，输出一份 HTML 报告。

用法：
    repo-analyzer https://github.com/owner/repo
    repo-analyzer owner/repo --output report.html
    python -m repo_analyzer owner/repo

API Key 解析顺序：--api-key 参数 > 环境变量 > 当前目录下的 .env 文件
（也可用 --env-file 指定）。仓库内容会发送给你配置的模型服务商。

仅支持 github.com 的 HTTPS / SSH 地址；URL 中带用户名或密码会被拒绝。
本工具只读取 git 跟踪的普通文件，跳过符号链接和仓库外路径。
"""

from __future__ import annotations

import argparse
import html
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
from urllib.parse import urlsplit

__version__ = "0.2.0"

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

# 体积大、对架构分析几乎没有价值的锁文件与压缩产物
SKIP_FILE_NAMES = {
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
    "poetry.lock", "pipfile.lock", "cargo.lock", "composer.lock",
    "gemfile.lock", "go.sum",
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
MAX_TREE_CHARS = 40_000
MAX_FILE_BYTES = 2_000_000
GIT_TIMEOUT = 300
LLM_TIMEOUT = 120
LLM_MAX_RETRIES = 2
MIN_API_KEY_LEN = 8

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

GITHUB_HOSTS = {"github.com", "www.github.com"}
PLACEHOLDER_KEYS = {
    "your-api-key", "your_api_key", "api-key", "apikey", "changeme",
    "replaceme", "replace-me", "todo", "none",
}


# ---------------------------------------------------------------------------
# 异常

class RepoAnalyzerError(Exception):
    """工具可预期的错误：CLI 捕获后打印简短信息并以非零码退出。"""


class ConfigError(RepoAnalyzerError):
    """配置错误，例如缺少 API Key、仓库地址不合法。"""


class GitError(RepoAnalyzerError):
    """git 命令失败、超时或缺少 git。"""


class LLMError(RepoAnalyzerError):
    """模型调用失败或返回内容无法解析。"""


class OutputError(RepoAnalyzerError):
    """报告写出失败，例如目录不可写或文件已存在。"""


# ---------------------------------------------------------------------------
# API key 解析

def _strip_env_value(raw: str) -> str:
    value = raw.strip()
    if value[:1] in ("'", '"'):
        quote = value[0]
        end = value.find(quote, 1)
        if end != -1:
            return value[1:end].strip()
    # 去掉 `KEY=value # 注释` 形式的行内注释
    value = re.split(r"\s+#", value, maxsplit=1)[0]
    return value.strip().strip('"').strip("'").strip()


def _is_valid_api_key(value: str) -> bool:
    if not value or len(value) < MIN_API_KEY_LEN:
        return False
    lowered = value.lower()
    if lowered in PLACEHOLDER_KEYS:
        return False
    if lowered.startswith("<") and lowered.endswith(">"):
        return False
    if re.fullmatch(r"sk[-_]?x+", lowered):
        return False
    return True


def _read_env_file_status(
    key_name: str,
    env_file: str | os.PathLike | None = None,
) -> tuple[str | None, str]:
    path = Path(env_file).expanduser() if env_file else Path.cwd() / ".env"
    try:
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return None, "missing_file"
    found = False
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == key_name:
            found = True
            value = _strip_env_value(value)
            if _is_valid_api_key(value):
                return value, "ok"
    return None, ("invalid" if found else "missing_key")


def _read_env_file(key_name: str, env_file: str | os.PathLike | None = None) -> str | None:
    value, _ = _read_env_file_status(key_name, env_file)
    return value


def resolve_api_key(
    cli_key: str | None,
    provider: str,
    env_file: str | os.PathLike | None = None,
) -> str:
    if provider not in PROVIDERS:
        raise ConfigError(f"未知的模型提供方：{provider}")
    env_key_name = PROVIDERS[provider]["env_key"]

    for source, value in (
        ("--api-key", cli_key),
        (f"环境变量 {env_key_name}", os.environ.get(env_key_name)),
    ):
        if not value:
            continue
        value = value.strip().strip('"').strip("'").strip()
        if not _is_valid_api_key(value):
            raise ConfigError(
                f"{source} 的值看起来是占位符或长度不足，请填写真实的 API Key。"
            )
        return value

    from_file, status = _read_env_file_status(env_key_name, env_file)
    if from_file:
        return from_file

    env_path = Path(env_file).expanduser() if env_file else Path.cwd() / ".env"
    if status == "invalid":
        raise ConfigError(
            f"{env_path} 中的 {env_key_name} 看起来是占位符或长度不足，"
            "请填写真实的 API Key。"
        )
    raise ConfigError(
        f"未找到 {provider} 的 API Key。请用以下任一方式提供：\n"
        "  1) --api-key 你的key\n"
        f"  2) 设置环境变量 {env_key_name}\n"
        f"  3) 在 {env_path} 写入一行 {env_key_name}=你的key"
    )


# ---------------------------------------------------------------------------
# 仓库地址处理 & clone

def _split_owner_repo(path: str) -> tuple[str, str]:
    parts = [p for p in path.strip("/").split("/") if p]
    if len(parts) < 2:
        raise ValueError("仓库地址缺少 owner/repo 两段路径")
    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]
    if owner in (".", "..") or repo in (".", ".."):
        raise ValueError("仓库地址中的 owner/repo 不能是 . 或 ..")
    if not re.fullmatch(r"[\w.-]+", owner) or not re.fullmatch(r"[\w.-]+", repo):
        raise ValueError("仓库地址中的 owner 或 repo 含有不支持的字符")
    return owner, repo


def normalize_repo_url(raw: str) -> str:
    """把 owner/repo、HTTPS、SSH 地址统一成 https://github.com/owner/repo。

    只允许 github.com；带用户名/密码的 URL 会被拒绝，避免凭据写进
    上下文包、终端输出或生成的报告。
    """
    raw = raw.strip()
    if not raw:
        raise ValueError("仓库地址不能为空")

    if re.fullmatch(r"[\w.-]+/[\w.-]+", raw):
        owner, repo = _split_owner_repo(raw)
        return f"https://github.com/{owner}/{repo}"

    if raw.startswith("git@"):
        match = re.fullmatch(r"git@([^:]+):(.+)", raw)
        if not match:
            raise ValueError(
                "无法识别的 SSH 仓库地址，应为 git@github.com:owner/repo 形式"
            )
        host, path = match.group(1).lower(), match.group(2)
        if host not in GITHUB_HOSTS:
            raise ValueError("仅支持 github.com 的仓库地址")
        owner, repo = _split_owner_repo(path)
        return f"https://github.com/{owner}/{repo}"

    parsed = urlsplit(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError("仓库地址只支持 HTTPS 或 git@github.com:owner/repo 形式")
    if parsed.username or parsed.password:
        raise ValueError("仓库 URL 中不能包含用户名或密码，请改用环境变量或 git 凭据管理器")
    host = (parsed.hostname or "").lower()
    if host not in GITHUB_HOSTS:
        raise ValueError("仅支持 github.com 的仓库地址")
    owner, repo = _split_owner_repo(parsed.path)
    return f"https://github.com/{owner}/{repo}"


def clone_url_from_repo(raw: str) -> str:
    """返回 git clone 使用的地址：SSH 输入保留 SSH，其余用 HTTPS 规范地址。

    normalize_repo_url 返回的是展示/上下文用的 HTTPS 地址；直接拿它 clone
    会丢掉用户对 SSH key 的依赖，因此这里单独保留 SSH 克隆方式。
    """
    raw = raw.strip()
    if raw.startswith("git@"):
        match = re.fullmatch(r"git@([^:]+):(.+)", raw)
        if not match:
            raise ValueError(
                "无法识别的 SSH 仓库地址，应为 git@github.com:owner/repo 形式"
            )
        host, path = match.group(1).lower(), match.group(2)
        if host not in GITHUB_HOSTS:
            raise ValueError("仅支持 github.com 的仓库地址")
        owner, repo = _split_owner_repo(path)
        return f"git@github.com:{owner}/{repo}.git"
    return normalize_repo_url(raw)


def repo_name_from_url(url: str) -> str:
    repo = ""
    if "://" in url:
        try:
            _, repo = _split_owner_repo(urlsplit(url).path)
        except ValueError:
            repo = ""
    else:
        match = re.match(r"^git@[^:]+:(.+)$", url)
        if match:
            try:
                _, repo = _split_owner_repo(match.group(1))
            except ValueError:
                repo = ""
    if not repo:
        parsed = urlsplit(url) if "://" in url else None
        if parsed is not None and parsed.netloc:
            segments = [p for p in parsed.path.split("/") if p]
            tail = segments[-1] if len(segments) >= 2 else ""
        else:
            tail = url.rstrip("/").split("/")[-1]
        tail = tail.split("?")[0].split("#")[0]
        if tail.endswith(".git"):
            tail = tail[: -len(".git")]
        repo = tail.split(":")[-1]
    name = re.sub(r"[^\w.-]+", "_", repo).strip("._")
    return name or "repo"


def _repo_arg(raw: str) -> str:
    """argparse 专用包装：校验地址但保留原始形式（SSH 仍需按 SSH clone）。

    同时避免 TypeError/ValueError 的原值被回显到终端。
    """
    value = raw.strip()
    try:
        normalize_repo_url(value)
        clone_url_from_repo(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return value


def _git_env() -> dict:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return env


def run_git(
    args: list[str],
    *,
    cwd: str | None = None,
    timeout: int = GIT_TIMEOUT,
    check: bool = True,
) -> subprocess.CompletedProcess:
    if shutil.which("git") is None:
        raise GitError("未检测到 git，请先安装 git 再运行本工具。")
    command = ["git"]
    if cwd:
        command += ["-C", cwd]
    command += args
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git 命令超时（{timeout} 秒）: {' '.join(command)}") from exc
    except OSError as exc:
        raise GitError(f"无法执行 git: {exc}") from exc
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:2000]
        raise GitError(f"git 命令失败（退出码 {result.returncode}）:\n{detail}")
    return result


def clone_repo(url: str, dest: str) -> None:
    run_git(["clone", "--depth", "1", "--single-branch", url, dest])


def list_tracked_files(repo_dir: str) -> list[str]:
    result = run_git(
        ["-c", "core.quotePath=false", "ls-files", "-z"],
        cwd=repo_dir,
    )
    return [item for item in result.stdout.split("\0") if item]


def _rmtree_force(path: str) -> None:
    def _warn(message: str) -> None:
        print(f"警告：{message}", file=sys.stderr)

    def _retry(func, target, exc) -> None:
        try:
            os.chmod(target, os.stat(target).st_mode | stat.S_IWRITE)
            func(target)
        except Exception as retry_exc:
            _warn(f"清理临时文件失败：{target}（{retry_exc}）")

    def _onerror(func, target, exc_info) -> None:
        _retry(func, target, exc_info[1] if exc_info else None)

    if not os.path.exists(path):
        return
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_retry)
        else:
            shutil.rmtree(path, onerror=_onerror)
    except Exception as exc:
        _warn(f"无法完全删除临时目录 {path}：{exc}")


# ---------------------------------------------------------------------------
# 文件挑选 & 打包

def is_skippable(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    return any(p.lower() in SKIP_DIR_PARTS for p in parts[:-1])


def _is_minified_name(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    return name in SKIP_FILE_NAMES or name.endswith(
        (".min.js", ".min.css", ".map")
    )


def _is_safe_regular_file(repo_dir: str, rel_path: str) -> bool:
    """只接受仓库内的普通文件：拒绝符号链接、目录和越界路径。"""
    if not rel_path:
        return False
    rel = os.path.normpath(rel_path)
    parts = Path(rel).parts
    if os.path.isabs(rel) or os.path.splitdrive(rel)[0]:
        return False
    if parts and parts[0] == "..":
        return False
    full = os.path.join(repo_dir, rel)
    try:
        lst = os.lstat(full)
    except (OSError, ValueError):
        return False
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
        return False
    repo_real = os.path.realpath(os.path.abspath(repo_dir))
    full_real = os.path.realpath(full)
    try:
        return os.path.normcase(
            os.path.commonpath([repo_real, full_real])
        ) == os.path.normcase(repo_real)
    except ValueError:
        return False


def _safe_size(repo_dir: str, rel_path: str) -> int:
    if not _is_safe_regular_file(repo_dir, rel_path):
        return -1
    try:
        return os.path.getsize(os.path.join(repo_dir, rel_path))
    except OSError:
        return -1


def _looks_minified(text: str) -> bool:
    sample = text[:20_000]
    lines = sample.splitlines()
    if not lines:
        return False
    if max((len(line) for line in lines), default=0) > 2000:
        return True
    return len(lines) <= 2 and len(sample) > 4000


def pick_files(files: list[str]) -> dict:
    readme, manifests, entrypoints = None, [], []

    candidates = [
        f for f in files
        if not is_skippable(f) and not _is_minified_name(f)
    ]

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
        if Path(f).name.lower() in MANIFEST_NAMES:
            manifests.append(f)

    for f in candidates:
        if Path(f).name.lower() in ENTRYPOINT_NAMES:
            entrypoints.append(f)

    chosen_so_far = {readme, *manifests, *entrypoints} - {None}
    source_candidates = [
        f for f in candidates
        if f not in chosen_so_far and Path(f).suffix.lower() in SOURCE_EXTS
    ]

    return {
        "readme": readme,
        "manifests": manifests,
        "entrypoints": entrypoints,
        "source_candidates": source_candidates,
    }


def read_capped(
    path: str,
    cap: int,
    *,
    repo_dir: str | None = None,
    max_bytes: int = MAX_FILE_BYTES,
) -> str:
    """只读取普通文件的前若干字符；超大文件、符号链接和越界路径返回空串。"""
    if cap <= 0:
        return ""
    if repo_dir is not None:
        try:
            rel = os.path.relpath(path, repo_dir)
        except ValueError:
            return ""
        if not _is_safe_regular_file(repo_dir, rel):
            return ""
    else:
        try:
            if os.path.islink(path):
                return ""
            lst = os.lstat(path)
        except (OSError, ValueError):
            return ""
        if not stat.S_ISREG(lst.st_mode):
            return ""
    try:
        if os.path.getsize(path) > max_bytes:
            return ""
        with open(path, "rb") as handle:
            raw = handle.read(max_bytes + 1)
    except (OSError, ValueError):
        return ""
    if len(raw) > max_bytes:
        return ""
    if b"\x00" in raw:
        return ""
    text = raw.decode("utf-8", errors="replace")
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

    header = (
        f"# 仓库: {repo_name}\n"
        f"# 地址: {repo_url}\n"
        f"# 追踪文件总数: {len(files)}\n"
        f"# 检测到的主要语言: {', '.join(languages) if languages else '未知'}\n"
    )
    # 预留 header、段落分隔符和每个 block 的截断提示，保证最终不超过总预算
    budget = TOTAL_CHAR_BUDGET - len(header) - 2 - 2 * MAX_FILES
    sections: list[str] = []

    tree_lines = [
        f.replace("\n", "\\n").replace("\r", "\\r")
        for f in files[:TREE_LINE_CAP]
    ]
    tree_text = "\n".join(tree_lines)
    if len(files) > TREE_LINE_CAP:
        tree_text += f"\n... 共 {len(files)} 个受版本控制的文件，已截断 ..."
    tree_text = tree_text[:MAX_TREE_CHARS]
    tree_section = f"## 文件树（git ls-files）\n{tree_text}"
    tree_section = tree_section[: max(budget, 0)]
    sections.append(tree_section)
    budget -= len(tree_section)

    def add_file_section(label: str, rel_path: str) -> bool:
        nonlocal budget
        prefix = f"## {label}: {rel_path}\n```\n"
        suffix = "\n```"
        overhead = len(prefix) + len(suffix) + 120
        allowed = min(PER_FILE_CHAR_CAP, budget - overhead)
        if allowed <= 0 or budget <= 0:
            return False
        content = read_capped(
            os.path.join(repo_dir, rel_path),
            allowed,
            repo_dir=repo_dir,
        )
        if not content.strip():
            return False
        if label == "核心源码" and _looks_minified(content):
            return False
        block = prefix + content + suffix
        if len(block) > budget:
            return False
        sections.append(block)
        budget -= len(block)
        return True

    if picked["readme"]:
        add_file_section("README", picked["readme"])

    for manifest in picked["manifests"][:12]:
        add_file_section("依赖/构建清单", manifest)

    for entrypoint in picked["entrypoints"][:8]:
        add_file_section("入口文件", entrypoint)

    file_count_used = (
        (1 if picked["readme"] else 0)
        + len(picked["manifests"][:12])
        + len(picked["entrypoints"][:8])
    )
    remaining_slots = max(MAX_FILES - file_count_used, 0)

    ranked = sorted(
        (
            (rel, _safe_size(repo_dir, rel))
            for rel in picked["source_candidates"]
        ),
        key=lambda pair: pair[1],
        reverse=True,
    )
    used_slots = 0
    for rel, size in ranked:
        if used_slots >= remaining_slots or budget <= 0:
            break
        if size <= 0 or size > MAX_FILE_BYTES:
            continue
        if add_file_section("核心源码", rel):
            used_slots += 1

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


def _strip_code_fence(text: str) -> str:
    match = re.match(r"^```[\w-]*\s*\n(.*?)\n```\s*$", text.strip(), re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.strip()


def _iter_json_objects(text: str):
    """按出现顺序产出文本中括号配平的 JSON 对象（忽略字符串内的括号）。"""
    search_from = 0
    while search_from < len(text):
        start = text.find("{", search_from)
        if start == -1:
            return
        depth = 0
        in_string = False
        escaped = False
        end = None
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end is None:
            search_from = start + 1
            continue
        yield text[start : end + 1]
        search_from = end + 1


def _extract_json_object(text: str) -> str | None:
    return next(_iter_json_objects(text), None)


def parse_llm_json(content: str) -> dict:
    if not isinstance(content, str) or not content.strip():
        raise LLMError("模型返回内容为空，未获得分析结果。")
    text = _strip_code_fence(content)

    parsed: list[dict] = []
    seen: set[str] = set()
    for candidate in [text, *_iter_json_objects(text)]:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, RecursionError, ValueError):
            continue
        if isinstance(data, dict):
            parsed.append(data)
        elif candidate == text:
            raise LLMError("模型返回的 JSON 顶层不是对象（object）。")

    def _size(item) -> int:
        try:
            return len(json.dumps(item, ensure_ascii=False))
        except (TypeError, ValueError, RecursionError):
            return 0

    if parsed:
        # 文本里可能先出现空对象占位，取信息量最大的那个对象
        return max(parsed, key=_size)
    raise LLMError(
        "模型返回内容无法解析为 JSON。原始输出（截断）：\n" + text[:4000]
    )


def call_llm(
    bundle_text: str,
    api_key: str,
    base_url: str,
    model: str,
    max_tokens: int,
    *,
    client=None,
    timeout: int = LLM_TIMEOUT,
    max_retries: int = LLM_MAX_RETRIES,
) -> dict:
    if client is None:
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise LLMError("缺少依赖，请先运行: pip install openai") from exc
        try:
            client = OpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=timeout,
                max_retries=max_retries,
            )
        except Exception as exc:
            raise LLMError(f"初始化模型客户端失败：{exc}") from exc

    try:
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
    except Exception as exc:
        raise LLMError(f"调用模型 API 失败：{exc}") from exc

    choices = getattr(response, "choices", None) or []
    if not choices:
        raise LLMError("模型返回了空的 choices，未获得分析结果。")
    choice = choices[0]
    if getattr(choice, "finish_reason", None) == "length":
        raise LLMError(
            "模型输出因达到 max_tokens 被截断（finish_reason=length），"
            "请增大 --max-tokens 后重试。"
        )
    message = getattr(choice, "message", None)
    content = getattr(message, "content", "") if message is not None else ""
    return parse_llm_json(content)


# ---------------------------------------------------------------------------
# HTML 渲染

def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "\n".join(
            item for item in (_as_text(v) for v in value) if item
        )
    return ""


def _as_text_list(value) -> list[str]:
    items = _as_list(value)
    if items:
        return [
            item for item in (_as_text(v).strip() for v in items) if item
        ]
    text = _as_text(value).strip()
    return [text] if text else []


def esc(value) -> str:
    return html.escape(_as_text(value), quote=True)


def pill(text: str) -> str:
    return f'<span class="pill">{esc(text)}</span>'


def _section_sub(value) -> str:
    text = _as_text(value)
    if not text:
        return ""
    return f'<p class="section-sub">{esc(text)}</p>'


REPORT_CSS = """
  :root {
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
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
      "Microsoft YaHei", "Noto Sans SC", sans-serif;
    font-weight: 300;
    color: var(--ink);
    background: var(--canvas);
    line-height: 1.5;
  }
  .hero {
    position: relative;
    padding: 64px 24px 56px;
    background: var(--brand-dark);
    color: #fff;
    overflow: hidden;
  }
  .hero::before {
    content: '';
    position: absolute;
    inset: 0;
    background:
      radial-gradient(circle at 15% 20%, rgba(245,233,212,0.25), transparent 40%),
      radial-gradient(circle at 85% 10%, rgba(234,34,97,0.30), transparent 45%),
      radial-gradient(circle at 60% 80%, rgba(83,58,253,0.45), transparent 50%),
      radial-gradient(circle at 30% 90%, rgba(249,107,238,0.20), transparent 40%);
    filter: blur(40px);
  }
  .hero-inner { position: relative; max-width: 960px; margin: 0 auto; }
  .hero-eyebrow {
    display: inline-block;
    font-size: 10px;
    font-weight: 400;
    letter-spacing: 0.1px;
    text-transform: uppercase;
    background: rgba(255,255,255,0.12);
    padding: 4px 10px;
    border-radius: 9999px;
    margin-bottom: 16px;
  }
  .hero h1 {
    font-size: 40px;
    font-weight: 300;
    letter-spacing: -0.9px;
    line-height: 1.1;
    margin: 0 0 16px;
  }
  .hero p.summary {
    font-size: 16px;
    font-weight: 300;
    color: rgba(255,255,255,0.82);
    max-width: 720px;
    margin: 0 0 20px;
  }
  .hero a.repo-link {
    color: #fff;
    font-size: 13px;
    text-decoration: none;
    border-bottom: 1px solid rgba(255,255,255,0.4);
  }
  .container { max-width: 960px; margin: 0 auto; padding: 48px 24px; }
  section { margin-bottom: 48px; }
  h2 {
    font-size: 26px;
    font-weight: 300;
    letter-spacing: -0.26px;
    margin: 0 0 8px;
  }
  .section-sub { color: var(--ink-mute); font-size: 15px; margin: 0 0 24px; }
  .pill {
    display: inline-block;
    background: var(--pill-bg);
    color: var(--pill-text);
    font-size: 12px;
    font-weight: 400;
    padding: 4px 10px;
    border-radius: 9999px;
    margin: 0 6px 6px 0;
  }
  .card {
    background: #fff;
    border: 1px solid var(--hairline);
    border-radius: 12px;
    padding: 24px 28px;
  }
  .stat-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 16px;
  }
  .stat-tile {
    background: var(--canvas-soft);
    border: 1px solid var(--hairline);
    border-radius: 12px;
    padding: 20px 20px;
  }
  .stat-label {
    font-size: 11px;
    font-weight: 400;
    text-transform: uppercase;
    letter-spacing: 0.4px;
    color: var(--ink-mute);
    margin-bottom: 8px;
  }
  .stat-value { font-size: 15px; font-weight: 400; }
  .impl-card p { margin: 0 0 14px; font-size: 15px; }
  .impl-card p:last-child { margin-bottom: 0; }
  .layer-card {
    display: flex;
    gap: 16px;
    border: 1px solid var(--hairline);
    border-radius: 12px;
    padding: 20px 24px;
    margin-bottom: 12px;
  }
  .layer-index {
    font-size: 20px;
    font-weight: 300;
    color: var(--primary);
    min-width: 32px;
  }
  .layer-name { font-size: 17px; font-weight: 400; margin-bottom: 6px; }
  .layer-desc { font-size: 14px; color: var(--ink); margin-bottom: 10px; }
  .data-flow {
    background: var(--canvas-cream);
    border-radius: 12px;
    padding: 20px 24px;
    font-size: 14px;
    margin-top: 16px;
  }
  .logic-card {
    border: 1px solid var(--hairline);
    border-radius: 12px;
    padding: 18px 22px;
    margin-bottom: 12px;
  }
  .logic-file {
    font-family: ui-monospace, 'SF Mono', Consolas, monospace;
    font-size: 12px;
    color: var(--primary-deep);
    background: #ecebff;
    display: inline-block;
    padding: 2px 8px;
    border-radius: 4px;
    margin-bottom: 8px;
  }
  .logic-symbol { font-size: 15px; font-weight: 400; margin-bottom: 6px; }
  .logic-explain { font-size: 14px; color: var(--ink); }
  .dep-card ul { margin: 0; padding-left: 18px; font-size: 14px; }
  .dep-card li { margin-bottom: 6px; }
  footer {
    border-top: 1px solid var(--hairline);
    padding: 24px;
    text-align: center;
    color: var(--ink-mute);
    font-size: 12px;
  }
  @media (prefers-color-scheme: dark) {
    body { background: #0d1117; color: #e6edf3; }
    .card, .stat-tile, .layer-card, .logic-card { background: #161b22; border-color: #2a313c; }
    .data-flow { background: #2a2418; color: #e6edf3; }
    .logic-file { background: #1f1a4d; color: #b9b9f9; }
    .section-sub, .stat-label, footer { color: #8b98a5; }
  }
"""


def render_html(data: dict, repo_url: str, repo_name: str, model: str) -> str:
    data = _as_dict(data)
    tech = _as_dict(data.get("tech_stack"))
    perf = _as_dict(data.get("performance_requirements"))
    arch = _as_dict(data.get("architecture"))
    layers = _as_list(arch.get("layers"))
    key_logic = _as_list(data.get("key_code_logic"))
    inv = _as_dict(data.get("investor_perspective"))
    bt = _as_dict(data.get("bigtech_perspective"))

    project_name = _as_text(data.get("project_name")) or repo_name or "repo"

    lang_pills = "".join(
        pill(x) for x in _as_text_list(tech.get("languages"))
    )
    framework_pills = "".join(
        pill(x) for x in _as_text_list(tech.get("frameworks"))
    )
    dep_items = "".join(
        f"<li>{esc(x)}</li>" for x in _as_text_list(tech.get("key_dependencies"))
    )

    perf_tiles = ""
    for label, key in [
        ("CPU", "cpu"), ("内存", "memory"), ("GPU", "gpu"),
        ("存储", "storage"), ("网络", "network"), ("并发/吞吐", "concurrency"),
    ]:
        val = _as_text(perf.get(key)) or "未提及"
        perf_tiles += f"""
        <div class="stat-tile">
          <div class="stat-label">{label}</div>
          <div class="stat-value">{esc(val)}</div>
        </div>"""

    layer_cards = ""
    for index, raw_layer in enumerate(layers, 1):
        layer = _as_dict(raw_layer)
        modules = "".join(
            pill(m) for m in _as_text_list(layer.get("key_modules"))
        )
        layer_cards += f"""
        <div class="layer-card">
          <div class="layer-index">{index:02d}</div>
          <div class="layer-body">
            <div class="layer-name">{esc(layer.get('name'))}</div>
            <div class="layer-desc">{esc(layer.get('description'))}</div>
            <div class="layer-modules">{modules}</div>
          </div>
        </div>"""

    logic_cards = ""
    for raw_item in key_logic:
        item = _as_dict(raw_item)
        logic_cards += f"""
        <div class="logic-card">
          <div class="logic-file">{esc(item.get('file'))}</div>
          <div class="logic-symbol">{esc(item.get('symbol'))}</div>
          <div class="logic-explain">{esc(item.get('explanation'))}</div>
        </div>"""

    impl_paragraphs = "".join(
        f"<p>{esc(p)}</p>"
        for p in _as_text(data.get("implementation_approach")).split("\n\n")
        if p.strip()
    )

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{esc(project_name)} · 项目拆解报告</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>{REPORT_CSS}</style>
</head>
<body>
  <div class="hero">
    <div class="hero-inner">
      <span class="hero-eyebrow">项目拆解报告</span>
      <h1>{esc(project_name)}</h1>
      <p class="summary">{esc(data.get('repo_summary'))}</p>
      <a class="repo-link" href="{esc(repo_url)}" target="_blank" rel="noopener noreferrer">{esc(repo_url)}</a>
    </div>
  </div>

  <div class="container">

    <section>
      <h2>技术栈</h2>
      <p class="section-sub">主语言：{esc(tech.get('primary_language')) or '未知'}</p>
      <div class="card">
        <div style="margin-bottom:16px;">{lang_pills}</div>
        <div style="margin-bottom:16px;">{framework_pills}</div>
        <div class="dep-card"><ul>{dep_items}</ul></div>
      </div>
    </section>

    <section>
      <h2>需要多少性能</h2>
      {_section_sub(perf.get('summary'))}
      <div class="stat-grid">{perf_tiles}
      </div>
      <div class="data-flow"><strong>扩展建议：</strong> {esc(perf.get('scaling_notes'))}</div>
    </section>

    <section>
      <h2>怎么实现的</h2>
      <div class="card impl-card">{impl_paragraphs}</div>
    </section>

    <section>
      <h2>代码架构</h2>
      {_section_sub(arch.get('summary'))}
      {layer_cards}
      <div class="data-flow"><strong>数据流：</strong> {esc(arch.get('data_flow'))}</div>
    </section>

    <section>
      <h2>关键代码实现逻辑</h2>
      {logic_cards}
    </section>

    <section>
      <h2>投资人视角</h2>
      {_section_sub(inv.get('summary'))}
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
      <h2>大厂视角</h2>
      {_section_sub(bt.get('summary'))}
      <div class="card">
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
# 输出 & 主流程

def write_report(html_text: str, output_path: str | os.PathLike, *, force: bool = False) -> Path:
    out = Path(output_path).expanduser()
    if out.exists() and not force:
        raise OutputError(f"输出文件已存在：{out}；如需覆盖请加 --force")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html_text, encoding="utf-8")
    except OSError as exc:
        raise OutputError(f"写入报告失败：{out}（{exc}）") from exc
    return out.resolve()


def analysis_json_path(output_path: str | os.PathLike) -> Path:
    return Path(str(Path(output_path).expanduser().resolve()) + ".json")


def save_analysis_json(
    data: dict,
    output_path: str | os.PathLike,
    *,
    force: bool = False,
) -> Path:
    path = analysis_json_path(output_path)
    if path.exists() and not force:
        raise OutputError(
            f"原始分析 JSON 已存在：{path}；如需覆盖请加 --force"
        )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        raise OutputError(f"写入原始分析 JSON 失败：{path}（{exc}）") from exc
    return path


def analyze_repo(
    repo_url: str,
    output_path: str | os.PathLike | None = None,
    *,
    provider: str = "deepseek",
    model: str | None = None,
    api_key: str | None = None,
    max_tokens: int = 8000,
    force: bool = False,
    save_json: bool = True,
    open_browser: bool = True,
    env_file: str | os.PathLike | None = None,
    timeout: int = LLM_TIMEOUT,
    max_retries: int = LLM_MAX_RETRIES,
    clone_fn=None,
    list_fn=None,
    llm_client=None,
    opener=None,
) -> Path:
    """执行完整分析流程，返回生成的 HTML 路径。

    clone_fn / list_fn / llm_client / opener 可注入，便于离线测试。
    """
    if provider not in PROVIDERS:
        raise ConfigError(f"未知的模型提供方：{provider}")
    provider_cfg = PROVIDERS[provider]
    model = model or provider_cfg["default_model"]

    raw_repo_url = str(repo_url).strip()
    try:
        repo_url = normalize_repo_url(raw_repo_url)
        clone_url = clone_url_from_repo(raw_repo_url)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc

    repo_name = repo_name_from_url(repo_url)
    out = Path(output_path).expanduser() if output_path else Path(
        f"{repo_name}_analysis.html"
    )
    try:
        out = out.resolve()
    except (OSError, ValueError) as exc:
        raise OutputError(f"无法解析输出路径：{out}（{exc}）") from exc
    if out.is_dir():
        raise OutputError(f"输出路径是一个目录：{out}")
    if out.exists() and not force:
        raise OutputError(f"输出文件已存在：{out}；如需覆盖请加 --force")
    if save_json:
        sidecar = analysis_json_path(out)
        if sidecar.exists() and not force:
            raise OutputError(
                f"原始分析 JSON 已存在：{sidecar}；如需覆盖请加 --force"
            )

    api_key = resolve_api_key(api_key, provider, env_file=env_file)
    clone_fn = clone_fn or clone_repo
    list_fn = list_fn or list_tracked_files

    print(f"[1/4] 克隆仓库 {clone_url} ...")
    try:
        tmp_dir = tempfile.mkdtemp(prefix="repo_analyzer_")
    except OSError as exc:
        raise RepoAnalyzerError(f"无法创建临时目录：{exc}") from exc
    try:
        clone_fn(clone_url, tmp_dir)
        files = list_fn(tmp_dir)
        print(f"      共 {len(files)} 个受版本控制的文件")
        if not files:
            raise RepoAnalyzerError(
                "仓库为空或分支不正确（git ls-files 没有返回文件），已停止，未调用模型。"
            )

        print("[2/4] 挑选关键文件并打包上下文 ...")
        bundle_text = build_bundle(tmp_dir, repo_url, repo_name, files)
        print(f"      打包上下文约 {len(bundle_text)} 字符")

        print(f"[3/4] 调用 {model} 分析中（可能需要 1-2 分钟）...")
        data = call_llm(
            bundle_text,
            api_key,
            provider_cfg["base_url"],
            model,
            max_tokens,
            client=llm_client,
            timeout=timeout,
            max_retries=max_retries,
        )

        json_path = None
        if save_json:
            json_path = save_analysis_json(data, out, force=force)
            print(f"      原始分析 JSON 已保存：{json_path}")

        print("[4/4] 渲染 HTML 报告 ...")
        try:
            html_text = render_html(data, repo_url, repo_name, model)
        except Exception as exc:
            hint = (
                f"，原始分析结果已保存到 {json_path}"
                if json_path is not None
                else ""
            )
            raise RepoAnalyzerError(f"渲染报告失败：{exc}{hint}") from exc

        final_path = write_report(html_text, out, force=force)
        print(f"完成：{final_path}")

        if open_browser:
            opener = opener or webbrowser.open
            try:
                opened = bool(opener(final_path.as_uri()))
            except Exception:
                opened = False
            if not opened:
                print(
                    f"未能自动打开浏览器，请手动打开：{final_path}",
                    file=sys.stderr,
                )
        return final_path
    finally:
        try:
            _rmtree_force(tmp_dir)
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo-analyzer",
        description="GitHub 项目拆解工具（生成 HTML 报告）",
    )
    parser.add_argument(
        "repo",
        type=_repo_arg,
        help="GitHub 仓库链接或 owner/repo 简写（仅支持 github.com）",
    )
    parser.add_argument(
        "--output", "-o",
        help="输出 HTML 文件路径，默认 <repo名>_analysis.html",
    )
    parser.add_argument(
        "--provider",
        choices=list(PROVIDERS),
        default="deepseek",
        help="LLM 提供方，默认 deepseek",
    )
    parser.add_argument(
        "--model",
        help="模型名，默认取 provider 的默认模型",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=8000,
        help="模型输出最大 token 数（默认 8000）",
    )
    parser.add_argument(
        "--api-key",
        help="直接传 API Key；会进入 shell 历史和进程列表，推荐改用环境变量或 .env",
    )
    parser.add_argument(
        "--env-file",
        help="指定 .env 文件路径（默认读取当前目录下 .env）",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=LLM_TIMEOUT,
        help=f"模型请求超时秒数（默认 {LLM_TIMEOUT}）",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=LLM_MAX_RETRIES,
        help=f"模型请求失败重试次数（默认 {LLM_MAX_RETRIES}）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="输出文件已存在时覆盖",
    )
    parser.set_defaults(save_json=True)
    parser.add_argument(
        "--no-save-json",
        dest="save_json",
        action="store_false",
        help="不保存原始分析 JSON（默认会保存 <output>.json）",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="生成后不自动打开浏览器",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        analyze_repo(
            args.repo,
            args.output,
            provider=args.provider,
            model=args.model,
            api_key=args.api_key,
            max_tokens=args.max_tokens,
            force=args.force,
            save_json=args.save_json,
            open_browser=not args.no_open,
            env_file=args.env_file,
            timeout=args.timeout,
            max_retries=args.retries,
        )
    except RepoAnalyzerError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已取消。", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())