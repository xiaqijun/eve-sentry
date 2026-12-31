# Repository Guidelines

## Monorepo Ownership

This repository is the only source repository for the warning server, Windows
client, standalone ESI Gateway, bot, download site, web console, and published
wire contracts. Keep root deployment assets here. Do not recreate or update
the retired standalone component repositories.

Any HTTP, SSE, event, cursor, authentication, or ESI wire change must be reviewed
against the [monorepo development workflow](docs/monorepo-development.md)
and the API documentation in `docs/`.
Production changes must use the protected GitHub environments and the documented
deployment, health-check, and rollback workflows.

## Project Structure & Module Organization
`app/` contains the server and shared server-side domain code; the HTTP service lives in `app/server/`. The Windows client, including UI, capture/OCR, assets, packaging, and tests, lives in `client/`. The bot, ESI Gateway, download site, and web console live in `bot/`, `esi-gateway/`, `download-site/`, and `frontend/`. Root `tests/` cover the server; component tests stay under their component directory. Supporting server scripts belong in `scripts/`, and design notes or plans are kept in `docs/`.

## Build, Test, and Development Commands
For server development, run `python -m venv .venv` and `.\.venv\Scripts\python -m pip install -r requirements-server.txt pytest` at the root.

For a loopback-only demo without authentication, run `.\.venv\Scripts\python -m app.server --storage json --host 127.0.0.1 --port 8765`. The default PostgreSQL mode requires `--postgres-dsn`. Use PostgreSQL for authenticated console tests and keep credentials out of examples and logs.

Use a separate virtual environment under `client/`. From that directory, run `python -m venv .venv`, `.\.venv\Scripts\python -m pip install -r requirements-onnx.txt pytest` and start the desktop app with `.\.venv\Scripts\python main.py`.

Regenerate the alert sound asset from `client/` with `python scripts/generate_alert.py`.

## Coding Style & Naming Conventions
Use 4-space indentation, type hints where practical, and short module docstrings like the existing files. Keep modules snake_case, classes PascalCase, functions and variables snake_case, and prefer explicit imports from the current component's `app.*` package. Follow the current style of small, single-purpose classes and straightforward control flow over heavy abstraction.

## Testing Guidelines
Select tests for the change. Run the full server suite at the root with `.\.venv\Scripts\python -m pytest -q tests`.
From `client/`, use two separate processes because the integration module changes the Python package search path.

```powershell
.\.venv\Scripts\python -m pytest -q --ignore=tests/test_intel_client.py
.\.venv\Scripts\python -m pytest -q tests/test_intel_client.py
```

Expand coverage for shared behavior and follow the documented release checks.
Name pytest files `test_*.py` under `tests/` or `client/tests/`. Cover happy paths and
regressions, especially OCR parsing, threat cooldowns, and file-backed state.
Prefer stubs or in-memory paths when they keep tests deterministic.

## Commit & Pull Request Guidelines
Recent history uses Conventional Commit prefixes such as `feat:`, `fix:`, and `chore:`. Keep commit subjects imperative and concise, for example `fix: handle missing capture source`. Pull requests should describe the user-visible change, note test coverage, and link any related issue or design note. Include screenshots or short recordings for UI changes in `client/app/ui/`.

## Security & Configuration Tips
Do not commit local runtime data such as `whitelist.json`, virtual environments, or generated caches. Client OCR environment setup is handled in `client/main.py`; preserve that behavior when changing startup code so offline or restricted-network setups keep working.

# GitNexus 项目约定

仓库名为 `eve-sentry`。Codex 与 Claude 共用本文件。遵守用户指定的只读、先交方案和分阶段边界。只读检查不安装工具、不建索引、不改文件。

## 定位与核验

- 先用 `list_repos({})` 核对工作区路径、分支和 `git rev-parse HEAD`。仓库级调用显式传入 `repo: "eve-sentry"`。关联工作树还要核对实际目录。索引统计以工具实时输出为准。
- 陌生代码先用 `query({repo: "eve-sentry", search_query: "主题"})` 定位流程，再用 `context({repo: "eve-sentry", name: "符号", file_path: "相对路径"})` 核对调用关系。已知路径可直接读取源码。
- 在项目根目录使用已安装的 `gitnexus`。获准更新索引时用 `gitnexus analyze --index-only`，保留手写规则。索引结果异常时先核实路径、提交和源文件，获准重建后用 `gitnexus analyze --force --index-only`，再复查代表性调用链。不要自动安装或使用未固定的在线版本。
- 索引落后、符号 ID 为空、文件与符号不符、结果不完整或异常扩散时，用实际 diff、源码引用和测试交叉核对，说明证据缺口。不得以空结果断言安全，也不得把所有间接引用都当成缺陷。

## 修改和提交

- 修改已有符号之前必须运行 `impact({repo: "eve-sentry", target: "符号", file_path: "相对路径", direction: "upstream"})`，报告直接调用方、受影响流程与风险等级。HIGH 或 CRITICAL 必须在编辑前明确警告并核对影响。新符号检查其接入点。
- 符号改名必须先做影响分析，再用指定仓库的 `rename` 预览和执行。禁止全文替换式改名。
- 提交前必须执行 `detect_changes({repo: "eve-sentry", scope: "staged"})`，并与 `git diff --cached --check` 和 `git diff --cached` 核对。默认范围只含未暂存文件。检查整个工作区才用 `scope: "all"`，另查 `git status --short` 确认新文件。
- 回归审查用 `scope: "compare"` 并传入明确的 `base_ref`。分支相对主线用合并基点，在主线上审查一次变更用变更前的提交。不要把当前提交和自身比较。

## GitNexus 官方技能

本项目按下列路径读取 GitNexus 1.6.12 随包发布的官方原文。遇到同名全局技能时以这里的路径为准，保留全局文件不动。项目专用约束统一维护在本文件中。执行官方通用示例时遵守上面的仓库名、提交检查范围和索引更新要求。索引维护、清理、安装、提交与发布各自遵守授权范围。

- [工具与证据](.claude/skills/gitnexus-guide/SKILL.md)
- [索引维护](.claude/skills/gitnexus-cli/SKILL.md)
- [代码探索](.claude/skills/gitnexus-exploring/SKILL.md)
- [故障排查](.claude/skills/gitnexus-debugging/SKILL.md)
- [影响分析](.claude/skills/gitnexus-impact-analysis/SKILL.md)
- [安全重构](.claude/skills/gitnexus-refactoring/SKILL.md)
