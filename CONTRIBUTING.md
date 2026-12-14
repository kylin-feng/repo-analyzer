# Contributing

感谢愿意改进 repo-analyzer。提 Issue 或 PR 前，建议先看下面的开发与测试约定。

## 开发环境

- Python 3.10+。
- git（运行工具和部分测试需要）。
- 不需要 GPU；测试不访问网络，也不调用真实大模型。

```bash
git clone https://github.com/kylin-feng/repo-analyzer.git
cd repo-analyzer
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

如果只想跑源码：

```bash
python -m pip install -r requirements.txt
python repo_analyzer.py --version
```

## 跑测试

```bash
# 在 repo-analyzer 目录
python -m pytest -q tests
```

测试约束：

- 不发起网络请求，不调用 DeepSeek / 百炼，不需要 API Key。
- LLM 调用使用 `tests/helpers.py` 里的 `FakeClient`。
- 文件操作使用 pytest 的 `tmp_path`，不要写仓库目录。
- 修 bug 时优先补一个能复现问题的回归测试。

## 代码结构

- `repo_analyzer.py`：单文件实现。URL 校验、`git` 调用、文件挑选与打包、LLM 调用、HTML 渲染、CLI。
- `tests/`：按功能拆分的离线测试。
- `examples/`：示例报告。
- `docs/`：工作流与报告截图。

### 常见改动

**新增模型提供方**

1. 在 `PROVIDERS` 中增加配置（`base_url`、`default_model`、`env_key`）。
2. CLI 的 `--provider` 会自动包含新选项。
3. 在 README 的 provider 说明、环境变量小节和 `.env.example` 中补充。
4. 如果新接口不兼容 OpenAI 的 `response_format`，需要在 `call_llm` 里做适配。

**修改文件筛选**

- 入口在 `pick_files` / `is_skippable` / `_is_minified_name`。
- 任何新增的跳过规则都要补 `tests/test_files.py` 用例，并确认不会误伤正常源码。

**修改报告模板**

- 入口在 `render_html` 与 `REPORT_CSS`。
- 动态字段必须经过 `esc`（内部使用 `html.escape(quote=True)`）。
- 所有字段先过 `_as_dict` / `_as_list` / `_as_text`，不要假设模型一定返回正确类型。
- 新增区块后运行 `tests/test_render.py`，其中用 `HTMLParser` 检查标签配平，并检查投资人 / 大厂区块位于 `.container` 内。
- 同步更新 README 的“报告包含”和示例报告。

**更新示例与截图**

```bash
repo-analyzer stvlynn/quote-buddy --no-open --force -o examples/quote-buddy-analysis.html
```

用 1280px 宽视口打开报告，分别截取首屏（`docs/report-top.png`）和“需要多少性能”区块（`docs/report-body.png`）。提交前 `git status` 确认没有把临时报告、`.env` 或 `.json` 结果带进来。

## PR 检查清单

- [ ] `python -m py_compile repo_analyzer.py` 通过。
- [ ] `python -m pytest -q tests` 通过（或至少运行了受影响的测试文件，并在 PR 里说明）。
- [ ] 没有提交 API Key、`.env`、生成的报告或 JSON。
- [ ] 行为变化同步更新 README / `.env.example` / 测试。
- [ ] 新代码保持与现有代码一致的错误处理方式：可预期错误抛 `RepoAnalyzerError` 子类，由 CLI 转成非零退出码。

## 安全相关

- 不要弱化 URL 凭据校验、符号链接跳过、仓库外路径检查。
- 不要默认把本地文件或 `.env` 内容加入模型上下文。
- 如果发现安全问题，请先私下联系维护者，不要在公开 Issue 里贴可利用细节。