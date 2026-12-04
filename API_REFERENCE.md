# MuseBridge 工具 API 参考

11 个 MCP 工具的完整参数、返回值、内部调用链与错误处理。所有工具返回**人类可读的字符串**（不是 JSON 对象），便于 Agent 直接复述给用户。

通用约定：

- **路径参数必须是真实绝对路径**，来自 Agent 的 `@` 引用。传文件名或描述会被拒绝。
- 读取路径必须在 `ALLOWED_INPUT_ROOTS` 内；写入路径必须在 `ALLOWED_WRITE_ROOTS` 内（留空时 = 输入白名单 + `OUTPUT_DIR`）。
- 输出默认写入 `config.json` 的 `OUTPUT_DIR`（缺省为 Bridge 脚本所在目录下的 `output\`），同名自动改名为 `_1`、`_2`……；显式 `overwrite=true` 时先备份再覆盖。
- `.md/.txt/.csv` 直接写文本，`.html` 生成完整 HTML 骨架，`.docx` 用 python-docx，`.pdf` 用 reportlab + 微软雅黑。**格式都在本机生成，不经过 muse.ai workspace**。
- 使用 OpenAI 兼容代理（`http://127.0.0.1:18611/v1`）时，**自动落盘技能默认开启**：用户只要表达写/改/生成意图，代理就自动补保存路径与“只输出正文”的提示词；不必说“请调用工具”或“保存到 …”。明确写了路径时以用户路径为准；问句与“怎么写”类问题不触发。配置键：`AUTO_WRITE_SKILL`、`AUTO_DEFAULT_FORMAT`。
- 参数不合法时抛 `ValueError`；Muse2API 报错时抛 `RuntimeError`（含 HTTP 状态与响应片段）。
- **下文返回值示例中的 `<Bridge 目录>\...` 仅是本人实测时的路径示例**。项目可安装在任意盘符，实际路径取决于你的 `OUTPUT_DIR` / `ALLOWED_INPUT_ROOTS` 配置。

---

## 1. `muse_status`

检查 Muse2API 连通性与鉴权，报告本机配置。**不消耗额度**，排查问题第一步。

**参数**：无。

**调用链**：`GET /healthz` → `GET /v1/models`。

**返回示例**：

```
健康检查 /healthz：HTTP 200
鉴权 /v1/models：正常，模型数 3
输出目录：<Bridge 目录>\output
允许输入根目录：['<Bridge 目录>\\input', '<Bridge 目录>\\temp']
允许写入根目录：['<Bridge 目录>\\output', '<Bridge 目录>\\input']
可生成本地格式：.csv, .docx, .htm, .html, .md, .markdown, .pdf, .txt
MCP 地址：http://127.0.0.1:18611/mcp（仅本机 + 令牌鉴权）
说明：MD/HTML/DOCX/PDF 均由本机生成并落盘，不从 muse.ai workspace 下载；图片问答采用真实 multipart 上传至生图接口。
```

**错误**：连接失败时直接返回 `连接失败：...` 和 `API_BASE_URL=...`；鉴权失败单独一行显示。

---

## 2. `muse_chat_files`

把 Agent `@` 引用的本地文件真实读入并交给 Muse 处理，结果保存到 `output`。**核心工具**。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `paths` | `list[str]` | 是 | 真实绝对路径数组。支持 `.md/.txt/.markdown/.csv/.html/.htm/.pdf/.docx/图片` |
| `question` | `str` | 是 | 对文件提出的问题或处理要求 |
| `output_name` | `str \| None` | 否 | 输出文件名 |
| `output_format` | `str` | 否 | `md` / `txt` / `html` / `docx` / `pdf`，默认 `md`；本机真实生成 |

**处理方式（按扩展名自动分流）**：

| 文件类型 | 本机处理 | Muse 接口 | 输出 |
|---|---|---|---|
| `.md/.txt/.markdown/.csv` | 读取原文本 | `/v1/chat/completions` | 按 `output_format` 生成 |
| `.html/.htm` | BeautifulSoup 抽正文 | `/v1/chat/completions` | 按 `output_format` 生成 |
| `.docx` | 标准库解析正文 | `/v1/chat/completions` | 按 `output_format` 生成 |
| `.pdf` | pypdf 抽取文本层 | `/v1/chat/completions` | 按 `output_format` 生成 |
| 图片 | 读取真实字节 | `/v1/images/edits` multipart | `output\images\*` |

**调用链（文本类）**：

```
_validate_many() → _extract_text() → 拼接 "文件内容 + 问题" → _chat() → _save_text()
```

提示词明确要求"仅依据文件内容回答"，系统提示为"你是严谨的文档助手，用中文回答"。单个文件正文截断到 180,000 字符以防超限。

**调用链（图片类）**：

```
_validate_many() → 读字节 → POST /v1/images/edits (files=[("image", ...)])
  → 若 202 则轮询 /v1/images/tasks/{id} → _download()
```

**返回示例**：

```
文本/文档处理完成（1 个文件）→ <Bridge 目录>\output\markdown\合同.md
备注：图片走 /v1/images/edits 真实附件上传并返回生成结果图；当前 Muse2API 不提供聊天附件接口，故不声称返回了基于图片的文字理解。
```

**注意事项**：

- 扫描版 PDF 无文本层时会明确报错，不会假装理解。
- 图片返回的是**生成结果图**，不是图片文字问答。返回值会如实说明。
- 混合传入文本和图片时，两条链路都会执行，分别返回路径。

---

## 3. `muse_rewrite_md`

读取本地 MD/TXT/CSV/HTML 的真实内容，交给 Muse 修改，**另存新文件，不覆盖原件**。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `path` | `str` | 是 | `@` 引用的 `.md`/`.txt`/`.csv`/`.html` 真实绝对路径 |
| `instruction` | `str` | 是 | 修改要求 |
| `output_name` | `str \| None` | 否 | 输出文件名，默认自动加时间戳 |
| `output_format` | `str` | 否 | `md` / `txt` / `html` / `docx` / `pdf`，默认 `md` |

**调用链**：`_validate_input(path, TEXT_EXT)` → `_extract_text()` → `_chat()` → `_save_text()`。

提示词要求"只输出修改后的完整正文，不要解释过程"，原文截断到 180,000 字符。系统提示为"你是严谨的中文文档编辑"。

**返回示例**：

```
原文未改动：<Bridge 目录>\input\other\文章.md
新文件：<Bridge 目录>\output\markdown\文章_rewritten.md
```

---

## 4. `muse_generate_image`

用 Muse 额度文生图，自动下载结果到 `output\images`。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `prompt` | `str` | 是 | 中文或英文提示词 |
| `aspect_ratio` | `str \| None` | 否 | 比例，如 `16:9`、`1:1`、`9:16` |
| `output_name` | `str \| None` | 否 | 输出文件名 |

**调用链**：`POST /v1/images/generations` → `_image_result()`（必要时轮询）→ `_download()`。

**返回示例**：

```
图片已保存到：<Bridge 目录>\output\images\muse_image_20261204-101500.webp
```

---

## 5. `muse_edit_image`

上传 `@` 引用的本地图片**真实文件内容**给 Muse 编辑，下载新图到 `output\images`。原图不变。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `image_paths` | `list[str]` | 是 | 一个或多个本地图片真实绝对路径 |
| `instruction` | `str` | 是 | 编辑要求 |
| `output_name` | `str \| None` | 否 | 输出文件名（仅单图时生效） |
| `aspect_ratio` | `str \| None` | 否 | 比例 |

**调用链**：`_validate_many(IMAGE_EXT)` → 读字节 → `POST /v1/images/edits`（multipart，`image` 字段可重复）→ 必要时轮询 → `_download()`。

**返回示例**：

```
原图未改动：<Bridge 目录>\input\images\logo.png
新图：<Bridge 目录>\output\images\logo_edited.webp
```

**实测**：上传前后原图 SHA-256 一致，确认未改动。

---

## 6. `muse_generate_video`

用 Muse 额度生成视频；可选上传本地参考图（转成 data URL）；自动轮询任务并下载 MP4 到 `output\videos`。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `prompt` | `str` | 是 | 视频提示词 |
| `reference_image_path` | `str \| None` | 否 | `@` 引用的本地图片真实绝对路径，作为第一帧参考 |
| `duration` | `int \| None` | 否 | 时长秒数，写入 Muse 提示词，实际以成片为准 |
| `aspect_ratio` | `str \| None` | 否 | 比例，如 `16:9`、`1:1` |
| `resolution` | `str \| None` | 否 | 画质规格，如 `480p`、`720p`（低分辨率省额度/体积） |
| `output_name` | `str \| None` | 否 | 输出文件名 |

**调用链**：

```
_validate_input(IMAGE_EXT) → 读字节 → base64 → data URL
  → POST /v1/videos → 得到 task id
  → _wait_task(/v1/videos/{id}) 轮询（间隔 3s，最长 600s）
  → 取 url（兼容 result.url）→ _download()
```

参考图必须用 data URL：Muse2API README 明确说明回环地址/内网图片 URL 会被拒绝（防 SSRF），本机图片只能先转 data URL。

**返回示例**：

```
视频已保存到：<Bridge 目录>\output\videos\小兔子唱儿歌.mp4
```

**实测案例**：参考图 1024×1024 WebP，`duration=20`、`resolution=480p`，生成 20.04 秒、960×960、H.264 + AAC、10.6 MB 的 MP4，耗时约 197 秒。

---

## 7. `muse_save_output`

把文本保存到本机文件，按扩展名真实生成 MD/TXT/HTML/DOCX/PDF。**不消耗额度**。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `content` | `str` | 是 | 要保存的文本内容（Markdown 或 HTML） |
| `filename` | `str \| None` | 否 | 文件名，缺省自动生成带时间戳名字；可用后缀决定格式 |
| `subdir` | `str` | 否 | `markdown` / `documents` / `images` / `videos`，默认 `markdown` |
| `path` | `str \| None` | 否 | 明确的本机绝对路径；给了就忽略 `subdir`/`filename` |
| `overwrite` | `bool` | 否 | 默认 `False`；`True` 时先备份旧文件再覆盖 |

**返回示例**：

```
已保存：<Bridge 目录>\output\markdown\验收测试.md
```

同名时自动改为 `验收测试_1.md`。

---

## 8. `muse_read_file`

在本机真实读取文件正文并返回。**不消耗额度**。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `path` | `str` | 是 | 白名单内的真实绝对路径 |
| `max_chars` | `int` | 否 | 最多返回字符数，默认 120000，超出会标注截断 |

支持 `.md/.txt/.markdown/.csv/.html/.htm/.docx/.pdf`。HTML 由 BeautifulSoup 去脚本/样式后抽正文；PDF 需文本层。返回形如 `[本地读取 HTML 正文（BeautifulSoup，已去除脚本/样式）] D:\...\a.html\n...`。

---

## 9. `muse_write_file`

把内容写到明确的本机路径，按扩展名生成真实格式。**不消耗额度**。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `content` | `str` | 是 | Markdown 或 HTML 正文 |
| `path` | `str` | 是 | 目标绝对路径，必须在 `ALLOWED_WRITE_ROOTS` 内 |
| `overwrite` | `bool` | 否 | 默认 `False`（另存新文件）；`True` 先复制 `*_bak_时间戳` 再覆盖 |
| `title` | `str \| None` | 否 | 文档标题 |

返回 `已写入：<绝对路径>`。这是"编辑到指定位置"的推荐工具。

---

## 10. `muse_generate_document`

**核心工具**：调用 muse.spark 生成正文，文件在本机生成。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `prompt` | `str` | 是 | 写作/改写要求 |
| `path` | `str` | 是 | 目标绝对路径，扩展名决定 MD/HTML/DOCX/PDF |
| `title` | `str \| None` | 否 | 文档标题 |
| `source_paths` | `list[str] \| None` | 否 | 本地素材，会真实读取内容后一并注入提示词 |
| `overwrite` | `bool` | 否 | 默认 `False`；`True` 覆盖前先备份 |

**调用链**：`_target_path()` → `_validate_many()` + `_extract_text()` → `_chat()` → `_write_document()`。

提示词强制模型"只输出正文、用 Markdown 结构、不要代码块包裹"，避免拿到解释性废话。返回 `muse.spark 已生成正文；本机文件：<路径>（N 字符）`。

---

## 11. `muse_convert_file`

本机格式转换，**不消耗额度**。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `path` | `str` | 是 | 源绝对路径，须在读取白名单内 |
| `output_path` | `str` | 是 | 目标绝对路径，须在写入白名单内 |
| `overwrite` | `bool` | 否 | 默认 `False`；`True` 覆盖前先备份 |

调用链：`_validate_input()` → `_extract_text()` → `_write_document()`。返回 `已在本机转换：<源> → <目标>`。

---

## 通用错误码与含义

| 错误 | 含义 | 处理 |
|---|---|---|
| `文件不存在或无法解析` | 路径写错或文件被移动 | 检查 `@` 引用是否给出真实绝对路径 |
| `路径不在 ALLOWED_INPUT_ROOTS 白名单内` | 文件在允许目录之外 | 把文件复制到 `input\`/`temp\`，或把所在目录加入配置 |
| `写入路径不在 ALLOWED_WRITE_ROOTS 白名单内` | 目标目录未授权写入 | 把目标目录加入 `ALLOWED_WRITE_ROOTS` 后重启 Bridge |
| `不是普通文件` | 传了目录或特殊文件 | 传具体文件 |
| `不支持的扩展名` | 类型不在白名单 | 转成支持的格式 |
| `文件超过单文件 40 MiB 限制` | 超过 Muse2API 限制 | 压缩或拆分 |
| `PDF 没有可抽取的文本层` | 扫描件 | 需要 OCR，本项目不支持 |
| `读取 PDF 需要 pypdf` / `读取 HTML 需要 beautifulsoup4` | 缺依赖 | 运行 `install.ps1` |
| `目标文件扩展名不支持` | 想写的格式不在白名单 | 用 `.md/.txt/.csv/.html/.htm/.docx/.pdf` |
| `Muse2API 返回 HTTP 401` | API Key 错误 | 核对 `config.json` 的 `API_KEY` |
| `MCP 401 unauthorized` | 客户端令牌错误 | 核对客户端 header 与 `config.json` 的 `BRIDGE_TOKEN` |
| `任务超时` | 超过 `MAX_POLL_SEC` | 调大配置或稍后重试 |
