# Changelog

All notable changes to this project are documented here.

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
