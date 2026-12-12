# Repo Analyzer · GitHub 项目拆解工具

> 给它一个 GitHub 链接，几分钟后拿到一份能直接读的架构拆解报告：性能需求、技术路线、分层架构、数据流、关键代码逻辑。

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-7C3AED.svg)](LICENSE)
[![LLM](https://img.shields.io/badge/LLM-DeepSeek%20%7C%20Qwen-16A34A)](https://api-docs.deepseek.com/)
[![PRs](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](#contributing)

![Repo Analyzer 工作流](docs/flow.png)

读一个陌生的开源项目，最费时间的不是看代码，而是**先搞清楚它怎么跑起来、性能要多少、核心逻辑在哪**。这个工具把这段前置工作自动化：浅克隆仓库，自动挑出 README、依赖清单、入口文件和核心源码，交给大模型做架构级分析，最后生成一份单文件 HTML 报告，直接在浏览器里看。

适合：技术调研、竞品拆解、开源项目学习、外包项目评估、面试前快速摸清一个项目。

---

## 报告长什么样

<table>
  <tr>
    <td width="50%"><img src="docs/report-top.png" alt="报告首页"></td>
    <td width="50%"><img src="docs/report-body.png" alt="技术栈与架构"></td>
  </tr>
  <tr>
    <td align="center"><sub>项目概览 / 技术栈</sub></td>
    <td align="center"><sub>架构分层 / 关键实现</sub></td>
  </tr>
</table>

在线示例：[examples/quote-buddy-analysis.html](examples/quote-buddy-analysis.html)（下载后用浏览器打开）

## 功能

- **一键拆解**：`python repo_analyzer.py owner/repo` 就行，自动浅克隆，不拉全量历史。
- **自动挑文件**：优先读 README、`package.json` / `pyproject.toml` / `requirements.txt` 等依赖清单、入口文件，再补核心源码，避免把整个仓库塞给模型。
- **架构级分析**：不是简单总结 README，而是让模型输出结构化 JSON：性能预估、技术路线、架构分层、数据流、关键代码解释。
- **单文件 HTML 报告**：自带样式，离线可看，自动打开浏览器。
- **双模型支持**：DeepSeek（默认）和阿里云百炼 Qwen，OpenAI 兼容接口。
- **密钥不落盘**：优先命令行参数，其次环境变量，最后才读本地 `.env`，`.env` 已在 `.gitignore` 里。

## 快速开始

```bash
git clone https://github.com/kylin-feng/repo-analyzer.git
cd repo-analyzer
pip install -r requirements.txt

# 配置密钥（二选一）
export DEEPSEEK_API_KEY=sk-xxxx          # macOS / Linux
setx DEEPSEEK_API_KEY "sk-xxxx"          # Windows

python repo_analyzer.py openai/openai-python
```

运行结束会生成 `openai-python_analysis.html` 并自动打开。

## 用法

```bash
python repo_analyzer.py <owner/repo | GitHub URL> [options]
```

| 参数 | 说明 | 默认 |
| --- | --- | --- |
| `repo` | GitHub 仓库链接，或 `owner/repo` 简写 | 必填 |
| `-o, --output` | 输出 HTML 路径 | `<repo名>_analysis.html` |
| `--provider` | `deepseek` / `bailian` | `deepseek` |
| `--model` | 模型名 | `deepseek-chat` / `qwen-plus` |
| `--max-tokens` | 模型输出上限 | `8000` |
| `--api-key` | 直接传密钥（不推荐，优先环境变量） | - |
| `--no-open` | 生成后不自动打开浏览器 | 关闭 |

示例：

```bash
# 指定输出文件
python repo_analyzer.py vercel/next.js -o nextjs-report.html

# 用百炼 Qwen
python repo_analyzer.py kylin-feng/repo-analyzer --provider bailian --model qwen-plus
```

## 工作流程

1. **浅克隆**：`git clone --depth 1 --single-branch` 到临时目录。
2. **文件筛选**：跳过 `.git`、`node_modules`、构建产物、二进制文件；优先 README、依赖清单、入口文件，再按扩展名补核心源码。
3. **打包上下文**：把选中的文件拼成带路径标记的文本包，控制体积。
4. **模型分析**：要求模型返回固定结构的 JSON，包含项目概览、技术栈、性能需求、技术路线、架构分层、数据流、关键代码逻辑。
5. **渲染报告**：把 JSON 套进内置 HTML 模板，输出单文件报告。

## 报告包含

- 项目定位与一句话概览
- 语言 / 框架 / 关键依赖
- CPU、内存、GPU、存储、并发等性能预估
- 技术路线与核心实现思路
- 架构分层图与请求 / 数据流
- 关键文件与代码逻辑解释
- 上手与二次开发建议

## 环境变量

复制 `.env.example` 为 `.env`：

```bash
DEEPSEEK_API_KEY=sk-xxxx
# 可选：使用阿里云百炼
BAILIAN_API_KEY=sk-xxxx
```

## 安全说明

- 仓库只读取公开代码，不上传你的本地文件。
- API Key 只用于调用你配置的模型接口，不会写入报告。
- `.env`、`__pycache__`、生成的报告默认不提交。

## Contributing

欢迎提 Issue 和 PR：新增模型提供方、优化文件筛选、改进报告模板都可以。

## License

[MIT](LICENSE) © 2026 kylin-feng