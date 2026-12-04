# Changelog

All notable changes to this project are documented here.

## [1.2.2] - 2026-12-04

### Added

- 常见格式全覆盖：读取/写入新增 `.svg/.json/.yaml/.yml/.xml/.toml/.ini/.log/.py/.js/.ts/.css`；图片意图自动走 `/v1/images/edits`（有本地参考图）或 `/v1/images/generations`（无参考图），结果以真实图片字节落盘，不再把文字写进 `.png/.jpg`。
- WorkBuddy AI 也注册了 `muse-spark`（`~/.workbuddy-ai/models.json`），与 WorkBuddy、ZCode 一起指向 `http://127.0.0.1:18611/v1`。

### Fixed

- 新增 `GET /v1/models`（透传上游，上游不可用时回退内置 muse-spark/muse-image/muse-video 清单）。此前桥接只注册了 chat/responses，客户端切换模型前探测模型列表会拿到 404，界面直接把 muse-spark 判成“不可用”。
- 自动落盘误触发：“只输出口令/只回答/逐行输出”等问答式指令不再触发写盘；裸“输出”不再算写作意图。
- 引用了本地文件但用户只是提问时，不再擅自把回复存进 `output`（此前会堆垃圾文件）。
- 流式请求保持 SSE 返回，不再强制改 JSON；新增回归覆盖。

## [1.2.1] - 2026-12-04

### Fixed

- 控制面板不再反复弹 cmd 窗口：彻底移除状态轮询里的 `netstat` 子进程，改用 `iphlpapi.GetExtendedTcpTable` 直接查监听 PID；`taskkill` 也带 `CREATE_NO_WINDOW`。
- 页面改为 Server-Sent Events 订阅一次，后端只在状态变化/日志文件变化时推送；日志监听用 `ReadDirectoryChangesW` 事件，不再每 2/5 秒定时请求。浏览器关闭页面不影响后台，重开自动续订阅。

## [1.2.0] - 2026-12-04

### Added

- 自动落盘技能（默认开启）：代理识别写/改/生成/编辑意图后自动补保存路径与“只输出正文”提示词；用户不必说“请调用工具”或“保存到 …”。提到了文件则沿用其目录/后缀生成新文件，未提到则按 PDF/Word/HTML 关键词或 `AUTO_DEFAULT_FORMAT` 决定；问句不触发。配置键 `AUTO_WRITE_SKILL` / `AUTO_DEFAULT_FORMAT`。
- 常驻网页控制面板：`bridge_ctl.py` + `control.html`，监听 `127.0.0.1:18612`；可启动/停止/重启两个服务、看状态与日志、打开输出目录、只退面板或关闭全部。关闭网页不影响后台，重开仍可操控。
- 零参数启动：`start.bat` 自动装依赖（仅首次）并启动面板，`open-panel.bat` 随时重开页面。

### Fixed

- 停止服务时 `taskkill` 输出按 GBK 解码，避免 Windows 中文系统下后台线程抛 UnicodeDecodeError。
- 回归测试改用临时端口，不再与真实运行的 Muse2API / Bridge 抢端口；新增自动落盘与误触发校验。

## [1.1.0] - 2026-12-04

### Added

- Local document generation: `muse.spark` writes the body, Bridge creates real `.md/.txt/.csv/.html/.docx/.pdf` files on Windows with BeautifulSoup, python-docx and reportlab (微软雅黑 CJK font). No download from the muse.ai workspace.
- File-aware OpenAI-compatible proxy (`/v1/chat/completions`, `/v1/responses`): injects real local file content into the prompt, recognizes "保存到 <path>", and writes the model reply in the format implied by the target extension.
- New MCP tools: `muse_read_file`, `muse_write_file`, `muse_generate_document`, `muse_convert_file`; `muse_chat_files` / `muse_rewrite_md` gained `output_format`; `muse_save_output` gained `path` / `overwrite`.
- Separate `ALLOWED_WRITE_ROOTS` from `ALLOWED_INPUT_ROOTS`, with opt-in overwrite plus `_bak_时间戳` backup; `PDF_FONT_PATH` / `PDF_FONT_BOLD_PATH` configuration.
- `install.ps1` now verifies/installs document dependencies and registers `muse-bridge` into `.workbuddy-ai/mcp.json` in addition to `.workbuddy/mcp.json` and ZCode.
- `tests/test_local_docs.py`: end-to-end regression test with a fake Muse upstream.

### Fixed

- Proxy routes were sync lambdas returning coroutines, which Starlette never awaited, causing HTTP 500 on every model request; replaced with real async endpoints.
- `.docx`/`.pdf` targets previously received raw Markdown text with a fake extension; now they are genuine Word/PDF documents.
- DOCX inline Markdown (`**bold**`, `*italic*`, links) now becomes real Word runs instead of literal asterisks.

## [1.0.0] - 2026-12-04

### Added

- Single-file MCP server `muse_bridge.py` with 7 tools:
  - `muse_status`, `muse_chat_files`, `muse_rewrite_md`
  - `muse_generate_image`, `muse_edit_image`, `muse_generate_video`, `muse_save_output`
- Streamable HTTP transport on `127.0.0.1:18611/mcp` with token auth; optional `--stdio` mode.
- Real local file handling: whitelist roots, extension/size limits, symlink-safe resolution, no overwrite.
- PDF (pypdf), DOCX (stdlib zipfile+XML), MD/TXT text extraction; real multipart image upload; video reference image via data URL.
- `install.ps1`: venv with system site-packages, dependency verification, backup-and-merge MCP registration for WorkBuddy and ZCode.
- `start-muse.ps1`: single entry point that reuses or starts Muse2API (18610) and MuseBridge (18611).
- Documentation: README, ARCHITECTURE, API_REFERENCE, TROUBLESHOOTING, config template, LICENSE.

### Notes

- Verified against Muse2API 1.6.14 (no `/v1/chat/attachments`) and ZCode 4.0.0 (`protocolVersion: legacy` pinned).
- Acceptance tested on Windows 11 with Python 3.14 / mcp 1.27.1.
