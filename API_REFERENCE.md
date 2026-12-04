# MuseBridge 工具 API 参考

7 个 MCP 工具的完整参数、返回值、内部调用链与错误处理。所有工具返回**人类可读的字符串**（不是 JSON 对象），便于 Agent 直接复述给用户。

通用约定：

- **路径参数必须是真实绝对路径**，来自 Agent 的 `@` 引用。传文件名或描述会被拒绝。
- 所有输出写入 `config.json` 的 `OUTPUT_DIR`（缺省为 Bridge 脚本所在目录下的 `output\`），同名自动改名为 `_1`、`_2`……
- 参数不合法时抛 `ValueError`；Muse2API 报错时抛 `RuntimeError`（含 HTTP 状态与响应片段）。
- **下文返回值示例中的 `D:\MuseBridge\...` 仅是本人实测时的路径示例**。项目可安装在任意盘符，实际路径取决于你的 `OUTPUT_DIR` / `ALLOWED_INPUT_ROOTS` 配置。

---

## 1. `muse_status`

检查 Muse2API 连通性与鉴权，报告本机配置。**不消耗额度**，排查问题第一步。

**参数**：无。

**调用链**：`GET /healthz` → `GET /v1/models`。

**返回示例**：

```
健康检查 /healthz：HTTP 200
鉴权 /v1/models：正常，模型数 3
输出目录：D:\MuseBridge\output
允许输入根目录：['D:\\MuseBridge\\input', 'D:\\MuseBridge\\temp']
MCP 地址：http://127.0.0.1:18611/mcp（仅本机 + 令牌鉴权）
说明：当前 Muse2API 无 /v1/chat/attachments；图片问答采用真实 multipart 上传至生图接口。
```

**错误**：连接失败时直接返回 `连接失败：...` 和 `API_BASE_URL=...`；鉴权失败单独一行显示。

---

## 2. `muse_chat_files`

把 Agent `@` 引用的本地文件真实读入并交给 Muse 处理，结果保存到 `output`。**核心工具**。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `paths` | `list[str]` | 是 | 真实绝对路径数组。支持 `.md/.txt/.markdown/.pdf/.docx/.jpg/.jpeg/.png/.webp/.gif/.bmp` |
| `question` | `str` | 是 | 对文件提出的问题或处理要求 |
| `output_name` | `str \| None` | 否 | 输出文件名 |

**处理方式（按扩展名自动分流）**：

| 文件类型 | 本机处理 | Muse 接口 | 输出 |
|---|---|---|---|
| `.md/.txt/.markdown` | 读取原文本 | `/v1/chat/completions` | `output\markdown\*.md` |
| `.docx` | 标准库解析正文 | `/v1/chat/completions` | `output\markdown\*.md` |
| `.pdf` | pypdf 抽取文本层 | `/v1/chat/completions` | `output\markdown\*.md` |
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
文本/文档处理完成（1 个文件）→ D:\MuseBridge\output\markdown\合同.md
备注：图片走 /v1/images/edits 真实附件上传并返回生成结果图；当前 Muse2API 不提供聊天附件接口，故不声称返回了基于图片的文字理解。
```

**注意事项**：

- 扫描版 PDF 无文本层时会明确报错，不会假装理解。
- 图片返回的是**生成结果图**，不是图片文字问答。返回值会如实说明。
- 混合传入文本和图片时，两条链路都会执行，分别返回路径。

---

## 3. `muse_rewrite_md`

读取本地 TXT/MD 的真实内容，交给 Muse 修改，**另存新文件，不覆盖原件**。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `path` | `str` | 是 | `@` 引用的 `.md`/`.txt` 真实绝对路径 |
| `instruction` | `str` | 是 | 修改要求 |
| `output_name` | `str \| None` | 否 | 输出文件名，默认自动加时间戳 |

**调用链**：`_validate_input(path, TEXT_EXT)` → `_extract_text()` → `_chat()` → `_save_text()`。

提示词要求"只输出修改后的完整正文，不要解释过程"，原文截断到 180,000 字符。系统提示为"你是严谨的中文文档编辑"。

**返回示例**：

```
原文未改动：D:\MuseBridge\input\other\文章.md
新文件：D:\MuseBridge\output\markdown\文章_rewritten.md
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
图片已保存到：D:\MuseBridge\output\images\muse_image_20261204-101500.webp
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
原图未改动：D:\MuseBridge\input\images\logo.png
新图：D:\MuseBridge\output\images\logo_edited.webp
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
视频已保存到：D:\MuseBridge\output\videos\小兔子唱儿歌.mp4
```

**实测案例**：参考图 1024×1024 WebP，`duration=20`、`resolution=480p`，生成 20.04 秒、960×960、H.264 + AAC、10.6 MB 的 MP4，耗时约 197 秒。

---

## 7. `muse_save_output`

把文本或已有结果保存到 `output` 固定目录，不覆盖同名文件。**不消耗额度**。

**参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `content` | `str` | 是 | 要保存的文本内容 |
| `filename` | `str \| None` | 否 | 文件名，缺省自动生成带时间戳名字 |
| `subdir` | `str` | 否 | `markdown` / `documents` / `images` / `videos`，默认 `markdown` |

**返回示例**：

```
已保存：D:\MuseBridge\output\markdown\验收测试.md
```

同名时自动改为 `验收测试_1.md`。

---

## 通用错误码与含义

| 错误 | 含义 | 处理 |
|---|---|---|
| `文件不存在或无法解析` | 路径写错或文件被移动 | 检查 `@` 引用是否给出真实绝对路径 |
| `路径不在 ALLOWED_INPUT_ROOTS 白名单内` | 文件在允许目录之外 | 把文件复制到 `input\` 或 `temp\` |
| `不是普通文件` | 传了目录或特殊文件 | 传具体文件 |
| `不支持的扩展名` | 类型不在白名单 | 转成支持的格式 |
| `文件超过单文件 40 MiB 限制` | 超过 Muse2API 限制 | 压缩或拆分 |
| `PDF 没有可抽取的文本层` | 扫描件 | 需要 OCR，本项目不支持 |
| `读取 PDF 需要 pypdf` | 缺依赖 | 运行 `install.ps1` |
| `Muse2API 返回 HTTP 401` | API Key 错误 | 核对 `config.json` 的 `API_KEY` |
| `MCP 401 unauthorized` | 客户端令牌错误 | 核对客户端 header 与 `config.json` 的 `BRIDGE_TOKEN` |
| `任务超时` | 超过 `MAX_POLL_SEC` | 调大配置或稍后重试 |
