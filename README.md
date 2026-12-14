![Repo Analyzer](docs/hero.png)

# Repo Analyzer · GitHub 项目拆解工具

> 给它一个 GitHub 链接，几分钟后拿到一份能直接读的架构拆解报告：性能需求、技术路线、分层架构、数据流、关键代码逻辑，以及投资人与大厂视角。

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![CI](https://github.com/kylin-feng/repo-analyzer/actions/workflows/ci.yml/badge.svg)](https://github.com/kylin-feng/repo-analyzer/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-MIT-7C3AED.svg)](LICENSE)
[![LLM](https://img.shields.io/badge/LLM-DeepSeek%20%7C%20Qwen-16A34A)](https://api-docs.deepseek.com/)
[![PRs](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

![Repo Analyzer 工作流示意](docs/flow.png)

> 示意图只画了主流程；实际报告还会包含“投资人视角”和“大厂视角”两个章节。

读一个陌生的开源项目，最费时间的不是看代码，而是**先搞清楚它怎么跑起来、性能要多少、核心逻辑在哪**。这个工具把这段前置工作自动化：浅克隆仓库，自动挑出 README、依赖清单、入口文件和核心源码，交给大模型做架构级分析，最后生成一份单文件 HTML 报告，直接在浏览器里看。

适合：技术调研、竞品拆解、开源项目学习、外包项目评估、面试前快速摸清一个项目。

## 目录

- [报告长什么样](#报告长什么样)
- [功能](#功能)
- [安装](#安装)
- [快速开始](#快速开始)
- [用法](#用法)
- [工作流程](#工作流程)
- [报告包含](#报告包含)
- [安全与隐私](#安全与隐私)
- [测试](#测试)
- [Contributing](#contributing)

---

## 报告长什么样

<table>
  <tr>
    <td width="50%"><img src="docs/report-top.png" alt="项目概览与技术栈"></td>
    <td width="50%"><img src="docs/report-body.png" alt="性能需求预估"></td>
  </tr>
  <tr>
    <td align="center"><sub>项目概览 / 技术栈</sub></td>
    <td align="center"><sub>性能需求预估</sub></td>
  </tr>
</table>

示例报告：[examples/quote-buddy-analysis.html](examples/quote-buddy-analysis.html)（下载后用浏览器打开；该文件由早期版本的 qwen-plus 生成，用于展示报告版式，当前模板可能略有差异）。

## 功能

- **一键拆解**：`repo-analyzer owner/repo` 就行，自动浅克隆，不拉全量历史。
- **自动挑文件**：优先读 README、`package.json` / `pyproject.toml` / `requirements.txt` 等依赖清单、入口文件，再按体积补核心源码；最多 35 个文件，跳过锁文件、压缩产物、测试目录和二进制文件。
- **架构级分析**：不是简单总结 README，而是让模型输出结构化 JSON：性能预估、技术路线、架构分层、数据流、关键代码解释，以及投资人视角与大厂视角。
- **单文件 HTML 报告**：样式内联、不引用外部字体，离线可读；生成后自动打开浏览器（可关闭）。
- **双模型支持**：DeepSeek（默认）和阿里云百炼 Qwen，OpenAI 兼容接口。
- **原始结果可追溯**：默认把模型返回的 JSON 另存为 `<output>.json`，渲染失败或想二次加工时不会丢结果；已有 JSON 时需 `--force` 才会覆盖。
- **密钥管理**：优先命令行参数，其次环境变量，最后读当前目录 `.env`；密钥不会写入报告或 JSON。
- **安装即用**：提供 `pyproject.toml` 与 `repo-analyzer` console script，也支持 `python -m repo_analyzer`。

## 前置条件

- Python 3.10+（代码使用 `str | None` 等 3.10 语法）。
- git（浅克隆依赖它）。
- 能访问 GitHub 和所选模型服务商的 API。
- 一个可用的模型 API Key（DeepSeek 或阿里云百炼）。
- 私有仓库需自行配置 SSH key/agent 或非交互 git 凭据；工具会禁用终端凭据提示。

## 安装

```bash
git clone https://github.com/kylin-feng/repo-analyzer.git
cd repo-analyzer

# 方式一：安装为命令（推荐）
python -m pip install .
repo-analyzer --version

# 方式二：开发模式，附带 pytest
python -m pip install -e ".[dev]"

# 方式三：只装依赖，用源码运行
python -m pip install -r requirements.txt
python repo_analyzer.py --version
```

## 快速开始

先配置 API Key（三种方式任选其一）。

```bash
# macOS / Linux
export DEEPSEEK_API_KEY="你的key"
```

```bat
@REM Windows CMD（当前窗口有效）
set "DEEPSEEK_API_KEY=你的key"
```

```powershell
# Windows PowerShell（当前会话有效）
$env:DEEPSEEK_API_KEY="你的key"
```

也可以复制 `.env.example` 为 `.env`，填入真实 Key（`.env` 已被 `.gitignore` 忽略）：

```bash
DEEPSEEK_API_KEY=你的key
```

> Windows 的 `setx` 只对之后新开的终端生效，且会把变量写进用户注册表；如果使用 `setx`，请重开终端再运行。

然后执行：

```bash
repo-analyzer openai/openai-python
# 或
python -m repo_analyzer openai/openai-python
```

运行结束会生成 `openai-python_analysis.html` 和 `openai-python_analysis.html.json`，并自动打开报告。

## 用法

```bash
repo-analyzer <owner/repo | GitHub URL> [options]
```

| 参数 | 说明 | 默认 |
| --- | --- | --- |
| `repo` | GitHub 仓库链接或 `owner/repo`，仅支持 github.com | 必填 |
| `-o, --output` | 输出 HTML 路径 | `<repo名>_analysis.html` |
| `--provider` | `deepseek` / `bailian` | `deepseek` |
| `--model` | 模型名 | `deepseek-chat` / `qwen-plus` |
| `--max-tokens` | 模型输出上限 | `8000` |
| `--api-key` | 直接传密钥；会进入 shell 历史和进程列表，不推荐 | - |
| `--env-file` | 指定 `.env` 路径 | 当前目录 `.env` |
| `--timeout` | 模型请求超时（秒） | `120` |
| `--retries` | 模型请求失败重试次数 | `2` |
| `--force` | 输出 HTML 或 `<output>.json` 已存在时覆盖 | 关闭 |
| `--no-save-json` | 不保存 `<output>.json` | 关闭（默认保存） |
| `--no-open` | 生成后不自动打开浏览器 | 关闭 |
| `--version` | 打印版本并退出 | - |

密钥优先级：`--api-key` > 环境变量 `DEEPSEEK_API_KEY` / `BAILIAN_API_KEY` > `.env`。

示例：

```bash
# 指定输出文件
repo-analyzer vercel/next.js -o nextjs-report.html

# 覆盖已有报告
repo-analyzer openai/openai-python -o report.html --force

# 用百炼 Qwen，并显式指定 .env
repo-analyzer kylin-feng/repo-analyzer --provider bailian --model qwen-plus --env-file .env.local

# 只在 CI / 脚本里生成，不打开浏览器
repo-analyzer owner/repo --no-open --no-save-json
```

## 工作流程

1. **校验与浅克隆**：只接受 github.com 的 HTTPS / SSH 地址；拒绝带用户名或密码的 URL。执行 `git clone --depth 1 --single-branch` 到临时目录，禁用终端凭据提示并设置超时。
2. **文件筛选**：通过 `git ls-files` 取受版本控制的文件；跳过 `node_modules`、构建产物、测试目录、锁文件、`.min.js` / `.map`、符号链接和仓库外路径；优先 README、依赖清单、入口文件，再按体积补核心源码。
3. **打包上下文**：把选中的文件拼成带路径标记的文本包，单文件最多 10000 字符、总计不超过约 15 万字符，超大文件（>2MB）直接跳过。
4. **模型分析**：要求模型返回固定结构 JSON，包含项目概览、技术栈、性能需求、技术路线、架构分层、数据流、关键代码逻辑、投资人视角、大厂视角；校验 `finish_reason`、空 `choices`，以及 JSON 可解析且顶层为对象。
5. **保存与渲染**：先保存原始 JSON，再套内置 HTML 模板生成单文件报告；HTML 的所有动态字段都做类型兜底与转义。

## 报告包含

- 项目定位与一句话概览
- 语言 / 框架 / 关键依赖
- CPU、内存、GPU、存储、网络、并发等性能预估与扩展建议
- 技术路线与核心实现思路
- 架构分层与请求 / 数据流
- 关键文件与代码逻辑解释
- 投资人视角：市场定位、护城河、风险、估值信号、投资结论
- 大厂视角：威胁等级、抄还是收、战略价值、复刻成本、结论

## 环境变量

复制 `.env.example` 为 `.env`，或通过 `--env-file` 指定任意路径：

```bash
DEEPSEEK_API_KEY=你的key
# 可选：使用阿里云百炼
BAILIAN_API_KEY=你的key
```

`.env` 支持 `export KEY=value`、引号和行内注释；占位符（如 `sk-xxxx`、`你的key`）会被视为无效，不会拿去调用接口。

## 安全与隐私

- **仓库内容会发送给模型服务商**：工具会把你指定的仓库中选中的文件（最多约 35 个、约 15 万字符）以及文件树（最多 400 个路径）发送给所配置的 DeepSeek / 百炼接口。分析私有仓库或敏感代码前，请确认你能接受这一点。
- **不读取仓库外文件**：只处理 `git ls-files` 返回的普通文件；符号链接、目录、越界路径（`../`）一律跳过，超大文件不读取。
- **URL 凭据会被拒绝**：`https://token@github.com/...` 之类的地址直接报错，避免 token 进入上下文包、终端输出或报告。
- **报告不含密钥**：API Key 不会写入 HTML 或 JSON；`--api-key` 会出现在 shell 历史和进程列表里，推荐使用环境变量或 `.env`。
- `.env`、`__pycache__`、默认输出 `*_analysis.html` 及其 `.json` 已被 `.gitignore` 忽略；自定义输出路径仍建议手动检查后再提交。

## 项目结构

```text
repo-analyzer/
├── repo_analyzer.py              # 主程序：URL 校验、克隆、选文件、LLM、HTML 渲染、CLI
├── pyproject.toml                # 打包配置与 repo-analyzer console script
├── requirements.txt              # 运行依赖
├── requirements-dev.txt          # 运行依赖 + pytest
├── tests/
│   ├── conftest.py               # 把仓库根目录加入 sys.path
│   ├── helpers.py                # HTML 配平检查、假 LLM 客户端
│   ├── test_url.py
│   ├── test_api_key.py
│   ├── test_files.py
│   ├── test_git.py
│   ├── test_llm.py
│   ├── test_render.py
│   ├── test_cli.py
│   ├── test_packaging.py
│   ├── test_docs.py
│   └── test_example.py
├── .github/workflows/ci.yml      # Python 3.10 / 3.12，安装依赖后跑 pytest
├── examples/quote-buddy-analysis.html
├── docs/                         # 工作流与报告截图
├── .env.example
├── .gitignore
├── CONTRIBUTING.md
├── LICENSE
└── README.md
```

## 测试

测试完全离线：不访问网络、不调用真实大模型、不需要 GPU；文件操作都在临时目录，LLM 使用假客户端，部分用例会用本地 `git init` 验证文件名处理。

```bash
# 在 repo-analyzer 目录
python -m pytest -q tests
```

CI 在 Python 3.10 和 3.12 上安装 pytest、`requirements.txt` 和包本身，运行 `repo-analyzer --version`、`python -c "import repo_analyzer"`、`python -m py_compile repo_analyzer.py` 和 `python -m pytest -q tests`。

## 截图生成

`docs/report-top.png` 与 `docs/report-body.png` 来自示例报告的早期版本，统一使用 1280px 宽视口截取：

- `report-top.png`：首屏，包含 hero 与技术栈。
- `report-body.png`：`需要多少性能` 区块。

重新生成示例报告：

```bash
repo-analyzer stvlynn/quote-buddy --no-open --force -o examples/quote-buddy-analysis.html
```

生成后把浏览器窗口设为 1280px 宽，分别截取首屏和性能区块，覆盖 `docs/` 下两张图即可。提交前检查 `git status`，不要把临时报告、`.env` 或生成的 JSON 带进来。

## Contributing

欢迎提 Issue 和 PR：新增模型提供方、优化文件筛选、改进报告模板都可以。开发环境、测试和截图更新步骤见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## License

[MIT](LICENSE) © 2026 kylin-feng

---

如果这个工具帮你省下了半天调研时间，点个 Star 就是最好的支持。

[![Star](https://img.shields.io/github/stars/kylin-feng/repo-analyzer?style=social)](https://github.com/kylin-feng/repo-analyzer)