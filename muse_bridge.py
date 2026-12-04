#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MuseBridge - Muse2API 与本机的极简文件/MCP 桥接器

设计原则（最小路径）：
  1. 不修改、不重新部署 Muse2API；只调用其现有接口。
  2. 单一 Python 文件；依赖仅 mcp / httpx / pypdf(可选) / 标准库。
  3. 只做本地文件读写 + 真实上传/下载 + 结果另存，不做 Agent、不做队列。
  4. 所有输出写到固定 output 目录，永不覆盖原文件。
  5. MCP 只监听 127.0.0.1，并有独立访问令牌。

真实接口（D:\\muse2api 当前版本，2026-12-04 核对）：
  GET  /healthz                       健康检查（无需鉴权）
  GET  /v1/models                     鉴权检查
  POST /v1/chat/completions           纯文本对话（不支持图片附件）
  POST /v1/images/generations         文生图（可能返回 202 任务）
  POST /v1/images/edits               multipart 真实文件上传（image/file 字段可重复）
  GET  /v1/images/tasks/{id}          图片任务轮询
  POST /v1/videos                     视频任务（参考图用 data URL）
  GET  /v1/videos/{id}                视频任务轮询
  GET  /v1/media/{name}               下载生成结果

注意：当前 Muse2API 没有 /v1/chat/attachments。因此图片"问答"走 images/edits
真实 multipart 上传并返回生成结果图；PDF/DOCX 由本机抽取真实文本后走 chat
接口。工具返回值会明确说明实际采用的方式，不虚构"已看懂附件"。
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

import httpx
from mcp.server.fastmcp import FastMCP
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.is_file():
        raise RuntimeError(f"缺少配置文件：{CONFIG_PATH}")
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if not cfg.get("API_KEY"):
        raise RuntimeError("config.json 中 API_KEY 为空")
    if not cfg.get("BRIDGE_TOKEN"):
        raise RuntimeError("config.json 中 BRIDGE_TOKEN 为空")
    return cfg


CFG = load_config()
API_BASE = str(CFG.get("API_BASE_URL", "http://127.0.0.1:18610")).rstrip("/") + "/"
API_KEY = str(CFG["API_KEY"])
# 路径全部相对脚本自身位置推导：项目放在任意盘符均可，不硬编码任何盘符。
OUTPUT_DIR = Path(CFG.get("OUTPUT_DIR") or (ROOT / "output")).resolve()
_roots = CFG.get("ALLOWED_INPUT_ROOTS") or [str(ROOT / "input"), str(ROOT / "temp")]
INPUT_ROOTS = [Path(p).resolve() for p in _roots]
TIMEOUT = float(CFG.get("REQUEST_TIMEOUT_SEC", 180))
POLL_INTERVAL = float(CFG.get("POLL_INTERVAL_SEC", 3))
MAX_POLL = float(CFG.get("MAX_POLL_SEC", 600))
MAX_FILE_BYTES = int(CFG.get("MAX_FILE_BYTES", 40 * 1024 * 1024))
MAX_TOTAL_BYTES = int(CFG.get("MAX_TOTAL_BYTES", 100 * 1024 * 1024))
MAX_FILES = int(CFG.get("MAX_FILES", 10))

SUBDIRS = {
    "images": OUTPUT_DIR / "images",
    "videos": OUTPUT_DIR / "videos",
    "documents": OUTPUT_DIR / "documents",
    "markdown": OUTPUT_DIR / "markdown",
    "other": OUTPUT_DIR,
}

TEXT_EXT = {".md", ".txt", ".markdown"}
DOC_EXT = {".pdf", ".docx"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
ALL_EXT = TEXT_EXT | DOC_EXT | IMAGE_EXT

MIME_BY_EXT = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

mcp = FastMCP(
    "muse-bridge",
    instructions=(
        "MuseBridge 把本地文件真实交给 Muse2API 处理，并把结果保存到 "
        f"{OUTPUT_DIR}。调用图片/文档工具时，必须传入 Agent @ 引用得到的"
        "真实绝对路径，而不是文件名或描述。所有工具都不会覆盖原文件。"
    ),
)


# ---------------------------------------------------------------------------
# 通用工具函数
# ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _safe_name(name: str | None, default: str, ext: str) -> str:
    raw = (name or "").strip()
    raw = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw)
    raw = re.sub(r"\.+$", "", raw).strip(" .")
    if not raw:
        raw = default
    if not raw.lower().endswith(ext.lower()):
        raw += ext
    return raw[:120]


def _unique_path(subdir: str, filename: str) -> Path:
    directory = SUBDIRS.get(subdir, OUTPUT_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    if not target.exists():
        return target
    stem, ext = os.path.splitext(filename)
    for i in range(1, 10000):
        candidate = directory / f"{stem}_{i}{ext}"
        if not candidate.exists():
            return candidate
    raise RuntimeError("无法生成不重复的输出文件名")


def _validate_input(raw_path: str, allowed_ext: set[str] | None = None) -> Path:
    """校验一个本地输入路径，返回解析后的安全 Path。

    依次执行：非空检查 -> resolve(strict=True) 要求文件真实存在并解析符号链接
    -> 必须落在 ALLOWED_INPUT_ROOTS 之一内（阻止路径穿越与符号链接逃逸）
    -> 必须是普通文件 -> 扩展名白名单 -> 单文件大小上限。

    这是整个项目的安全核心：任何工具在读取本地文件前都必须经过此函数。
    """
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("路径不能为空。请传入 Agent @ 引用得到的真实绝对路径。")
    p = Path(raw_path.strip()).expanduser()
    try:
        resolved = p.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"文件不存在或无法解析：{raw_path}（{exc}）") from exc
    if not resolved.is_file():
        raise ValueError(f"不是普通文件：{resolved}")
    if not any(resolved.is_relative_to(root) for root in INPUT_ROOTS):
        raise ValueError(
            f"路径不在 ALLOWED_INPUT_ROOTS 白名单内：{resolved}；"
            f"允许的根目录：{[str(r) for r in INPUT_ROOTS]}"
        )
    ext = resolved.suffix.lower()
    if allowed_ext is not None and ext not in allowed_ext:
        raise ValueError(f"不支持的扩展名 {ext}；允许：{sorted(allowed_ext)}")
    size = resolved.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError(f"文件超过单文件 {MAX_FILE_BYTES // (1024*1024)} MiB 限制：{resolved}")
    return resolved


def _validate_many(raw_paths: list[str], allowed_ext: set[str]) -> list[Path]:
    if not raw_paths:
        raise ValueError("至少需要一个本地文件路径。")
    if len(raw_paths) > MAX_FILES:
        raise ValueError(f"单次最多 {MAX_FILES} 个文件。")
    paths = [_validate_input(p, allowed_ext) for p in raw_paths]
    total = sum(p.stat().st_size for p in paths)
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f"文件总大小超过 {MAX_TOTAL_BYTES // (1024*1024)} MiB 限制。")
    return paths


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(TIMEOUT, connect=15.0),
        headers={"Authorization": f"Bearer {API_KEY}"},
        follow_redirects=True,
    )


def _api_get(path: str) -> Any:
    with _client() as c:
        r = c.get(urljoin(API_BASE, path.lstrip("/")))
    _raise_for_status(r)
    return r.json()


def _api_post_json(path: str, payload: dict[str, Any]) -> Any:
    with _client() as c:
        r = c.post(urljoin(API_BASE, path.lstrip("/")), json=payload)
    _raise_for_status(r)
    return r.json()


def _raise_for_status(r: httpx.Response) -> None:
    if r.status_code >= 400:
        detail = r.text[:600]
        raise RuntimeError(f"Muse2API 返回 HTTP {r.status_code}：{detail}")


def _extract_docx_text(path: Path) -> str:
    """用标准库读取 docx 正文（不依赖 python-docx）。"""
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as zf:
        xml = zf.read("word/document.xml")
    root = ET.fromstring(xml)
    paragraphs: list[str] = []
    for para in root.iter(f"{ns}p"):
        text = "".join(node.text or "" for node in para.iter(f"{ns}t"))
        if text.strip():
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _extract_text(path: Path) -> tuple[str, str]:
    """从本地文件抽取真实文本，返回 (文本, 处理方式说明)。

    MD/TXT 直接读原文本；DOCX 用标准库解析 word/document.xml；PDF 用 pypdf
    抽取文本层。缺库或无文本层时明确报错，绝不静默降级为"文件名"或空字符串。
    """
    ext = path.suffix.lower()
    if ext in TEXT_EXT:
        return path.read_text(encoding="utf-8", errors="replace"), "本地读取原文本"
    if ext == ".docx":
        return _extract_docx_text(path), "本地读取 DOCX 正文（标准库解析）"
    if ext == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore
        except ImportError as exc:  # 明确报错，不静默降级
            raise RuntimeError(
                "读取 PDF 需要 pypdf。请在虚拟环境执行：pip install pypdf"
            ) from exc
        reader = PdfReader(str(path))
        chunks = [(page.extract_text() or "") for page in reader.pages]
        text = "\n".join(chunks).strip()
        if not text:
            raise RuntimeError(
                f"PDF 没有可抽取的文本层（可能是扫描件）：{path}。"
                "Muse2API 当前无聊天附件接口，无法直接阅读扫描 PDF。"
            )
        return text, "本地抽取 PDF 文本层"
    raise ValueError(f"无法按文本读取：{path}")


def _chat(prompt: str, system: str | None = None) -> str:
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    data = _api_post_json("/v1/chat/completions", {
        "model": "muse-spark", "messages": messages, "stream": False,
        "timeout": int(TIMEOUT),
    })
    try:
        return str(data["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"聊天接口返回格式异常：{str(data)[:400]}") from exc


def _save_text(text: str, subdir: str, filename: str | None, default_stem: str, ext: str) -> Path:
    name = _safe_name(filename, f"{default_stem}_{_now()}", ext)
    target = _unique_path(subdir, name)
    target.write_text(text, encoding="utf-8")
    return target


def _resolve_media_url(url: str) -> str:
    if url.startswith(("http://", "https://")):
        return url
    return urljoin(API_BASE, url.lstrip("/"))


def _download(url: str, subdir: str, filename: str | None, default_stem: str) -> Path:
    final_url = _resolve_media_url(url)
    ext = Path(final_url.split("?", 1)[0]).suffix.lower() or ".bin"
    if ext not in IMAGE_EXT and ext not in {".mp4", ".webm", ".mov"}:
        ext = ".bin"
    with _client() as c:
        r = c.get(final_url)
    _raise_for_status(r)
    name = _safe_name(filename, f"{default_stem}_{_now()}", ext)
    target = _unique_path(subdir, name)
    target.write_bytes(r.content)
    return target


def _wait_task(get_path: str, kind: str) -> dict[str, Any]:
    deadline = time.monotonic() + MAX_POLL
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        data = _api_get(get_path)
        last = data
        status = str(data.get("status", "")).lower()
        if status in {"completed", "succeeded", "success", "done"}:
            return data
        if status in {"failed", "error", "cancelled", "canceled"}:
            raise RuntimeError(f"{kind}任务失败：{str(data.get('error') or data)[:500]}")
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f"{kind}任务超过 {int(MAX_POLL)} 秒仍未完成：{str(last)[:400]}")


def _image_result(data: dict[str, Any], subdir: str, filename: str | None) -> Path:
    """从图片接口/任务结果中取 URL 并下载。"""
    if data.get("status") == "queued" or "id" in data and "data" not in data:
        task_id = data.get("id") or data.get("task_id")
        if not task_id:
            raise RuntimeError(f"图片任务缺少 id：{str(data)[:400]}")
        data = _wait_task(f"/v1/images/tasks/{task_id}", "图片")
    try:
        url = data["data"][0]["url"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"图片接口返回格式异常：{str(data)[:500]}") from exc
    return _download(url, subdir, filename, "muse_image")


# ---------------------------------------------------------------------------
# MCP 工具（7 个）
# ---------------------------------------------------------------------------


@mcp.tool()
def muse_status() -> str:
    """检查 Muse2API 是否可连接、鉴权是否正常，并报告本机输出目录。

    无需参数。这是排查问题的第一步；不消耗生成额度。
    """
    lines: list[str] = []
    try:
        with _client() as c:
            health = c.get(urljoin(API_BASE, "healthz"), timeout=10.0)
        lines.append(f"健康检查 /healthz：HTTP {health.status_code}")
    except Exception as exc:  # noqa: BLE001
        return f"连接失败：{exc}\nAPI_BASE_URL={API_BASE}"
    try:
        models = _api_get("/v1/models")
        count = len(models.get("data", [])) if isinstance(models, dict) else "?"
        lines.append(f"鉴权 /v1/models：正常，模型数 {count}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"鉴权失败：{exc}")
    lines.append(f"Bridge 目录：{ROOT}")
    lines.append(f"输出目录：{OUTPUT_DIR}")
    lines.append(f"允许输入根目录：{[str(r) for r in INPUT_ROOTS]}")
    lines.append(f"Muse2API 地址：{API_BASE}")
    lines.append("MCP 地址：http://127.0.0.1:18611/mcp（仅本机 + 令牌鉴权）")
    lines.append("说明：当前 Muse2API 无 /v1/chat/attachments；图片问答采用真实 multipart 上传至生图接口。")
    return "\n".join(lines)


@mcp.tool()
def muse_chat_files(
    paths: list[str],
    question: str,
    output_name: str | None = None,
) -> str:
    """把 Agent @ 引用的本地文件真实读入并交给 Muse 处理，结果保存到 output。

    参数：
      paths       - 真实绝对路径数组（如 D:\\MuseBridge\\input\\合同.pdf）。必须是实际文件路径，
                    不要只传文件名或描述；Python 会先在本地读取真实内容再发送。
      question    - 对文件提出的问题或处理要求。
      output_name - 可选，输出文件名。

    处理方式（如实返回，不虚构"已理解附件"）：
      .md/.txt/.markdown -> 本地读取原文本，走 /v1/chat/completions，回答另存为 MD。
      .docx              -> 本地解析正文文本，走 chat，回答另存为 MD。
      .pdf               -> 本地抽取文本层，走 chat，回答另存为 MD（扫描件会明确报错）。
      .jpg/.png/.webp    -> 真实 multipart 上传到 /v1/images/edits，以 question 为提示词，
                            下载生成结果图到 output/images。
    """
    if not question or not question.strip():
        raise ValueError("question 不能为空。")
    all_paths = _validate_many(paths, ALL_EXT)
    text_paths = [p for p in all_paths if p.suffix.lower() in (TEXT_EXT | DOC_EXT)]
    image_paths = [p for p in all_paths if p.suffix.lower() in IMAGE_EXT]
    if not text_paths and not image_paths:
        raise ValueError("没有可处理的文件。")

    results: list[str] = []

    if text_paths:
        sections: list[str] = []
        for p in text_paths:
            content, method = _extract_text(p)
            sections.append(
                f"===== 文件：{p.name}（{method}）=====\n{content[:180000]}"
            )
        joined = "\n\n".join(sections)
        prompt = (
            "以下是用户提供的本地文件真实内容。请仅依据这些内容回答问题；"
            "若内容不足以回答，请明确说明。\n\n" + joined +
            "\n\n===== 用户问题 =====\n" + question.strip()
        )
        answer = _chat(prompt, system="你是严谨的文档助手，用中文回答。")
        stem = "muse_answer" if len(text_paths) > 1 else text_paths[0].stem
        out = _save_text(answer, "markdown", output_name, stem, ".md")
        results.append(f"文本/文档处理完成（{len(text_paths)} 个文件）→ {out}")

    if image_paths:
        files = []
        for p in image_paths:
            mime = MIME_BY_EXT.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            files.append(("image", (p.name, p.read_bytes(), mime)))
        with _client() as c:
            r = c.post(urljoin(API_BASE, "v1/images/edits"), data={
                "prompt": question.strip(), "response_format": "url",
            }, files=files)
        _raise_for_status(r)
        data = r.json()
        for idx, p in enumerate(image_paths):
            stem = f"{p.stem}_muse"
            name = output_name if (output_name and len(image_paths) == 1) else None
            out = _download_from_payload(data, "images", name, stem, idx)
            results.append(f"图片真实上传并处理完成 → {out}")

    results.append(
        "备注：图片走 /v1/images/edits 真实附件上传并返回生成结果图；"
        "当前 Muse2API 不提供聊天附件接口，故不声称返回了基于图片的文字理解。"
    )
    return "\n".join(results)


def _download_from_payload(
    data: dict[str, Any], subdir: str, filename: str | None, stem: str, index: int
) -> Path:
    if data.get("status") == "queued" or ("id" in data and "data" not in data):
        task_id = data.get("id") or data.get("task_id")
        data = _wait_task(f"/v1/images/tasks/{task_id}", "图片")
    try:
        url = data["data"][index]["url"]
    except (KeyError, IndexError, TypeError):
        url = data["data"][0]["url"]
    return _download(url, subdir, filename, stem)


@mcp.tool()
def muse_rewrite_md(
    path: str,
    instruction: str,
    output_name: str | None = None,
) -> str:
    """读取本地 TXT/MD 的真实内容，交给 Muse 修改，另存为新文件（不覆盖原件）。

    参数：
      path        - @ 引用的本地 .md/.txt 真实绝对路径。
      instruction - 修改要求，例如"精简为 500 字并保留结论"。
      output_name - 可选，输出文件名（默认自动加时间戳）。
    """
    p = _validate_input(path, TEXT_EXT)
    if not instruction or not instruction.strip():
        raise ValueError("instruction 不能为空。")
    content, _ = _extract_text(p)
    prompt = (
        "以下是用户提供的本地文本文档原文。请按用户要求修改，只输出修改后的完整正文，"
        "不要解释过程。\n\n===== 原文 =====\n" + content[:180000] +
        "\n\n===== 修改要求 =====\n" + instruction.strip()
    )
    answer = _chat(prompt, system="你是严谨的中文文档编辑。")
    out = _save_text(answer, "markdown", output_name, f"{p.stem}_rewritten", ".md")
    return f"原文未改动：{p}\n新文件：{out}"


@mcp.tool()
def muse_generate_image(
    prompt: str,
    aspect_ratio: str | None = None,
    output_name: str | None = None,
) -> str:
    """用 Muse 额度文生图，自动下载结果到 output/images。

    参数：
      prompt       - 中文或英文提示词。
      aspect_ratio - 可选，比例，如 16:9、1:1、9:16。
      output_name  - 可选，输出文件名。
    """
    if not prompt or not prompt.strip():
        raise ValueError("prompt 不能为空。")
    data = _api_post_json("/v1/images/generations", {
        "prompt": prompt.strip(),
        "aspect_ratio": aspect_ratio,
        "response_format": "url",
    })
    out = _image_result(data, "images", output_name)
    return f"图片已保存到：{out}"


@mcp.tool()
def muse_edit_image(
    image_paths: list[str],
    instruction: str,
    output_name: str | None = None,
    aspect_ratio: str | None = None,
) -> str:
    """上传 @ 引用的本地图片（真实文件内容）给 Muse 编辑，下载新图到 output/images。

    参数：
      image_paths  - 一个或多个本地 .jpg/.png/.webp 真实绝对路径。
      instruction  - 编辑要求，例如"改成鲜艳明亮的彩色风格，保留构图"。
      output_name  - 可选，输出文件名。
      aspect_ratio - 可选，比例。
    """
    paths = _validate_many(image_paths, IMAGE_EXT)
    if not instruction or not instruction.strip():
        raise ValueError("instruction 不能为空。")
    files = []
    for p in paths:
        mime = MIME_BY_EXT.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        files.append(("image", (p.name, p.read_bytes(), mime)))
    form: dict[str, Any] = {"prompt": instruction.strip(), "response_format": "url"}
    if aspect_ratio:
        form["aspect_ratio"] = aspect_ratio
    with _client() as c:
        r = c.post(urljoin(API_BASE, "v1/images/edits"), data=form, files=files)
    _raise_for_status(r)
    data = r.json()
    results: list[str] = []
    for idx, p in enumerate(paths):
        name = output_name if (output_name and len(paths) == 1) else None
        out = _download_from_payload(data, "images", name, f"{p.stem}_edited", idx)
        results.append(f"原图未改动：{p}\n新图：{out}")
    return "\n".join(results)


@mcp.tool()
def muse_generate_video(
    prompt: str,
    reference_image_path: str | None = None,
    duration: int | None = None,
    aspect_ratio: str | None = None,
    resolution: str | None = None,
    output_name: str | None = None,
) -> str:
    """用 Muse 额度生成视频；可选上传本地参考图；自动轮询并下载 MP4。

    参数：
      prompt              - 视频提示词。
      reference_image_path - 可选，@ 引用的本地图片真实绝对路径（本机转 data URL 上传）。
      duration            - 可选，时长秒数（会写入 Muse 提示词，实际时长以成片为准）。
      aspect_ratio        - 可选，比例，如 16:9 / 1:1。
      resolution          - 可选，画质规格，如 "480p" / "720p"（低分辨率可省额度/体积）。
      output_name         - 可选，输出文件名。
    """
    if not prompt or not prompt.strip():
        raise ValueError("prompt 不能为空。")
    payload: dict[str, Any] = {"prompt": prompt.strip()}
    if duration is not None:
        payload["duration"] = int(duration)
    if aspect_ratio:
        payload["aspect_ratio"] = aspect_ratio
    if resolution:
        payload["resolution"] = resolution
    if reference_image_path:
        p = _validate_input(reference_image_path, IMAGE_EXT)
        mime = MIME_BY_EXT.get(p.suffix.lower()) or "image/png"
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        payload["image"] = f"data:{mime};base64,{b64}"
    task = _api_post_json("/v1/videos", payload)
    task_id = task.get("id") or task.get("task_id")
    if not task_id:
        raise RuntimeError(f"视频任务缺少 id：{str(task)[:400]}")
    done = _wait_task(f"/v1/videos/{task_id}", "视频")
    url = done.get("url")
    if not url and isinstance(done.get("result"), dict):
        url = done["result"].get("url")
    if not url:
        raise RuntimeError(f"视频任务完成但没有下载地址：{str(done)[:500]}")
    out = _download(url, "videos", output_name, "muse_video")
    return f"视频已保存到：{out}"


@mcp.tool()
def muse_save_output(
    content: str,
    filename: str | None = None,
    subdir: str = "markdown",
) -> str:
    """把文本或已有结果保存到 output 固定目录（不覆盖同名文件）。

    参数：
      content  - 要保存的文本内容。
      filename - 可选，文件名；缺省自动生成带时间戳的文件名。
      subdir   - 可选：markdown / documents / images / videos（默认 markdown）。
    """
    if subdir not in SUBDIRS:
        raise ValueError(f"subdir 必须是 {sorted(SUBDIRS)} 之一")
    ext = ".md" if subdir == "markdown" else ".txt"
    out = _save_text(content, subdir, filename, f"saved_{_now()}", ext)
    return f"已保存：{out}"


# ---------------------------------------------------------------------------
# 传输层：Streamable HTTP（令牌鉴权）+ stdio
# ---------------------------------------------------------------------------


class TokenGuard:
    """极简 ASGI 鉴权中间件：只放行带正确令牌的本地请求。"""

    def __init__(self, app: Any, token: str):
        self.app = app
        self.expected = f"Bearer {token}"

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("path") == "/health":
            await PlainTextResponse("ok")(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        auth = headers.get(b"authorization", b"").decode("latin-1")
        token_header = headers.get(b"x-bridge-token", b"").decode("latin-1")
        if auth != self.expected and token_header != CFG["BRIDGE_TOKEN"]:
            await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def build_http_app() -> TokenGuard:
    app = mcp.streamable_http_app()
    app.routes.append(Route("/health", lambda request: PlainTextResponse("ok")))
    return TokenGuard(app, str(CFG["BRIDGE_TOKEN"]))


def main() -> None:
    parser = argparse.ArgumentParser(description="MuseBridge - Muse2API 本地文件/MCP 桥")
    parser.add_argument("--stdio", action="store_true", help="使用 stdio 传输（默认 streamable-http）")
    args = parser.parse_args()
    if args.stdio:
        mcp.run(transport="stdio")
        return
    import uvicorn
    host = str(CFG.get("BRIDGE_HOST", "127.0.0.1"))
    port = int(CFG.get("BRIDGE_PORT", 18611))
    print(f"MuseBridge 启动：http://{host}:{port}/mcp", flush=True)
    print(f"输出目录：{OUTPUT_DIR}", flush=True)
    uvicorn.run(build_http_app(), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
