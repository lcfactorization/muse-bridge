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

真实接口（Muse2API 1.6.14，2026-12-04 核对）：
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
import shutil
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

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
# 写入白名单可独立于读取白名单配置；缺省时与读取白名单 + 输出目录一致。
_wroots = CFG.get("ALLOWED_WRITE_ROOTS") or [str(r) for r in INPUT_ROOTS] + [str(OUTPUT_DIR)]
WRITE_ROOTS = [Path(p).resolve() for p in _wroots]
PDF_FONT_PATH = str(CFG.get("PDF_FONT_PATH") or r"C:\Windows\Fonts\msyh.ttc")
PDF_FONT_BOLD_PATH = str(CFG.get("PDF_FONT_BOLD_PATH") or r"C:\Windows\Fonts\msyhbd.ttc")
TIMEOUT = float(CFG.get("REQUEST_TIMEOUT_SEC", 180))
POLL_INTERVAL = float(CFG.get("POLL_INTERVAL_SEC", 3))
MAX_POLL = float(CFG.get("MAX_POLL_SEC", 600))
MAX_FILE_BYTES = int(CFG.get("MAX_FILE_BYTES", 40 * 1024 * 1024))
MAX_TOTAL_BYTES = int(CFG.get("MAX_TOTAL_BYTES", 100 * 1024 * 1024))
MAX_FILES = int(CFG.get("MAX_FILES", 10))
# 自动落盘技能：只要用户意图是“写/改/生成/编辑”，代理就自动补上保存路径，
# 用户不必说“请调用 xxx”或“保存到 xxx”。参数放在 config.json，脚本本身零参数。
AUTO_WRITE_SKILL = bool(CFG.get("AUTO_WRITE_SKILL", True))
AUTO_DEFAULT_FORMAT = str(CFG.get("AUTO_DEFAULT_FORMAT", "md")).lower().lstrip(".")

SUBDIRS = {
    "images": OUTPUT_DIR / "images",
    "videos": OUTPUT_DIR / "videos",
    "documents": OUTPUT_DIR / "documents",
    "markdown": OUTPUT_DIR / "markdown",
    "other": OUTPUT_DIR,
}

HTML_EXT = {".html", ".htm"}
# 常见纯文本/标记/代码格式：本机按原始文本读取与写入，不经过远端 workspace。
TEXT_EXT = {
    ".md", ".txt", ".markdown", ".csv", ".svg",
    ".json", ".yaml", ".yml", ".xml", ".toml", ".ini", ".log",
    ".py", ".js", ".ts", ".css",
}
DOC_EXT = {".pdf", ".docx"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
ALL_EXT = TEXT_EXT | HTML_EXT | DOC_EXT | IMAGE_EXT
# 本地真实可写格式：由 _write_document 按扩展名做真正的格式生成。
# 图片不在此表：图片走 /v1/images/edits|generations，不能拿文本覆盖 .png。
WRITABLE_EXT = TEXT_EXT | HTML_EXT | {".docx", ".pdf"}

MIME_BY_EXT = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".html": "text/html", ".htm": "text/html", ".csv": "text/csv",
    ".svg": "image/svg+xml", ".json": "application/json", ".xml": "application/xml",
    ".yaml": "text/yaml", ".yml": "text/yaml", ".txt": "text/plain",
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
        # 关键：Windows 上 httpx 只读系统代理（注册表 Internet Settings），
        # 不遵守 ProxyOverride 的绕过列表。用户开着 Clash 等本地代理时，
        # 连 127.0.0.1:18610 也会被塞进代理，代理对裸 HTTP 上游一律回
        # 「502 Bad Gateway + 空 body」，表现为 muse-spark 永远连不上。
        # 本服务只与本机 Muse2API 通信，必须直连。
        trust_env=False,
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

    MD/TXT/CSV 直接读原文本；HTML 用 BeautifulSoup 抽正文；DOCX 用标准库解析
    word/document.xml；PDF 用 pypdf 抽取文本层。缺库或无文本层时明确报错，
    绝不静默降级为"文件名"或空字符串。
    """
    ext = path.suffix.lower()
    if ext in TEXT_EXT:
        return path.read_text(encoding="utf-8", errors="replace"), "本地读取原文本"
    if ext in HTML_EXT:
        try:
            from bs4 import BeautifulSoup  # type: ignore
        except ImportError as exc:  # 明确报错，不静默降级
            raise RuntimeError(
                "读取 HTML 需要 beautifulsoup4。请在虚拟环境执行：pip install beautifulsoup4"
            ) from exc
        raw = path.read_text(encoding="utf-8", errors="replace")
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        body = soup.body or soup
        text = body.get_text("\n", strip=True)
        if title:
            text = f"# {title}\n\n{text}"
        return re.sub(r"\n{3,}", "\n\n", text), "本地读取 HTML 正文（BeautifulSoup，已去除脚本/样式）"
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


# ---------------------------------------------------------------------------
# 本地文档生成：MD / HTML / DOCX / PDF 都在 Windows 本机生成
# ---------------------------------------------------------------------------
# 目标：muse.spark 只负责"写内容"，文件本身由 Bridge 在本机落盘。
# 这样生成物不需要从 muse.ai 的 workspace 下载，也不依赖 Muse 调工具。

_PDF_FONT_NAME: str | None = None


def _ensure_pdf_font() -> str:
    """注册中文字体（微软雅黑）；缺字体时回退 Helvetica 并在正文里如实体现。"""
    global _PDF_FONT_NAME
    if _PDF_FONT_NAME:
        return _PDF_FONT_NAME
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    try:
        pdfmetrics.registerFont(TTFont("ZCJK", PDF_FONT_PATH, subfontIndex=0))
        bold = "ZCJK"
        if Path(PDF_FONT_BOLD_PATH).is_file():
            try:
                pdfmetrics.registerFont(TTFont("ZCJKB", PDF_FONT_BOLD_PATH, subfontIndex=0))
                bold = "ZCJKB"
            except Exception:  # noqa: BLE001
                pass
        pdfmetrics.registerFontFamily("ZCJK", normal="ZCJK", bold=bold,
                                      italic="ZCJK", boldItalic=bold)
        _PDF_FONT_NAME = "ZCJK"
    except Exception:  # noqa: BLE001
        _PDF_FONT_NAME = "Helvetica"
    return _PDF_FONT_NAME


def _looks_like_html(text: str) -> bool:
    head = (text or "").lstrip()[:800].lower()
    return bool(re.search(r"<(!doctype|html|body|div|p[ >]|h[1-6][ >]|table|ul|ol|section|article|br\s*/?>)", head))


def _html_to_text(html: str) -> str:
    """把 HTML 正文抽成干净文本（供写入 .md/.txt 或喂给模型）。"""
    try:
        from bs4 import BeautifulSoup  # type: ignore
    except ImportError:
        return html
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    body = soup.body or soup
    return re.sub(r"\n{3,}", "\n\n", body.get_text("\n", strip=True))


def _md_to_html(text: str) -> str:
    """Markdown -> HTML；缺 markdown 库时用 <pre> 保真兜底。"""
    try:
        import markdown  # type: ignore
        return markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])
    except Exception:  # noqa: BLE001
        return "<pre>" + xml_escape(text) + "</pre>"


def _docx_set_cjk(doc: Any) -> None:
    """让 python-docx 生成的中文不落到 Calibri 默认字体。"""
    from docx.oxml.ns import qn  # type: ignore
    for style_name in ("Normal", "Title", "Heading 1", "Heading 2", "Heading 3"):
        try:
            st = doc.styles[style_name]
        except KeyError:
            continue
        st.font.name = "微软雅黑"
        rpr = st.element.get_or_add_rPr()
        rfonts = rpr.get_or_add_rFonts()
        rfonts.set(qn("w:eastAsia"), "微软雅黑")


def _write_docx(text: str, target: Path, title: str = "") -> None:
    from docx import Document  # type: ignore

    doc = Document()
    _docx_set_cjk(doc)
    if title:
        doc.add_heading(title, level=0)

    def add_inline(par: Any, value: str) -> None:
        """把行内 Markdown 标记（粗体/斜体/代码/链接）转成真正的 DOCX run。"""
        pattern = re.compile(
            r"(\*\*|__)(.+?)\1|(\*|_)(.+?)\3|`([^`]+)`|\[([^\]]+)\]\(([^)]+)\)"
        )
        pos = 0
        for match in pattern.finditer(value):
            if match.start() > pos:
                par.add_run(value[pos:match.start()])
            if match.group(2):
                run = par.add_run(match.group(2))
                run.bold = True
            elif match.group(4):
                run = par.add_run(match.group(4))
                run.italic = True
            elif match.group(5):
                par.add_run(match.group(5))
            elif match.group(6):
                par.add_run(match.group(6))
            pos = match.end()
        if pos < len(value):
            par.add_run(value[pos:])

    def add_md() -> None:
        lines = text.splitlines()
        code: list[str] = []
        in_code = False
        i = 0
        while i < len(lines):
            line = lines[i]
            if line.strip().startswith("```"):
                if in_code and code:
                    p = doc.add_paragraph("\n".join(code))
                    p.style = doc.styles["Normal"]
                in_code = not in_code
                code = []
                i += 1
                continue
            if in_code:
                code.append(line)
                i += 1
                continue
            m = re.match(r"^(#{1,6})\s+(.*)$", line)
            if m:
                doc.add_heading(m.group(2).strip(), level=min(len(m.group(1)) - 1, 9))
                i += 1
                continue
            m = re.match(r"^\s*([-*+]|\d+[.)])\s+(.*)$", line)
            if m:
                style = "List Number" if re.match(r"\d", m.group(1)) else "List Bullet"
                par = doc.add_paragraph(style=style)
                add_inline(par, m.group(2).strip())
                i += 1
                continue
            if line.startswith("> "):
                par = doc.add_paragraph(style="Quote")
                add_inline(par, line[2:].strip())
                i += 1
                continue
            if (line.strip().startswith("|") and i + 1 < len(lines)
                    and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1])):
                header = [c.strip() for c in line.strip().strip("|").split("|")]
                i += 2
                rows: list[list[str]] = []
                while i < len(lines) and lines[i].strip().startswith("|"):
                    rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                    i += 1
                tbl = doc.add_table(rows=1, cols=len(header))
                tbl.style = "Table Grid"
                for j, cell in enumerate(header):
                    tbl.rows[0].cells[j].text = cell
                for row in rows:
                    cells = tbl.add_row().cells
                    for j, cell in enumerate(row[:len(header)]):
                        cells[j].text = cell
                continue
            if line.strip():
                par = doc.add_paragraph()
                add_inline(par, line.strip())
            i += 1
        if in_code and code:
            doc.add_paragraph("\n".join(code))

    def add_html() -> None:
        from bs4 import BeautifulSoup  # type: ignore
        soup = BeautifulSoup(text, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        def walk(node: Any) -> None:
            for child in node.children:
                name = getattr(child, "name", None)
                if name in (None, "span", "strong", "b", "em", "i", "a", "code"):
                    s = str(child).strip() if name is None else child.get_text(" ", strip=True)
                    if s:
                        doc.add_paragraph(s)
                elif name and re.fullmatch(r"h[1-6]", name):
                    doc.add_heading(child.get_text(" ", strip=True), level=int(name[1]) - 1)
                elif name == "p":
                    if child.get_text(strip=True):
                        doc.add_paragraph(child.get_text(" ", strip=True))
                elif name in ("ul", "ol"):
                    for li in child.find_all("li", recursive=False):
                        doc.add_paragraph(li.get_text(" ", strip=True),
                                          style="List Number" if name == "ol" else "List Bullet")
                elif name == "pre":
                    doc.add_paragraph(child.get_text())
                elif name == "table":
                    rows = child.find_all("tr")
                    if not rows:
                        continue
                    ncols = max(len(r.find_all(["td", "th"])) for r in rows)
                    tbl = doc.add_table(rows=0, cols=ncols)
                    tbl.style = "Table Grid"
                    for r in rows:
                        cells = tbl.add_row().cells
                        for j, c in enumerate(r.find_all(["td", "th"])[:ncols]):
                            cells[j].text = c.get_text(" ", strip=True)
                elif name in ("div", "section", "article", "body", "html", "blockquote", "main"):
                    walk(child)

        walk(soup)

    if _looks_like_html(text):
        add_html()
    else:
        add_md()
    doc.save(str(target))


def _write_pdf(text: str, target: Path, title: str = "") -> None:
    from reportlab.lib import colors  # type: ignore
    from reportlab.lib.enums import TA_LEFT  # type: ignore
    from reportlab.lib.pagesizes import A4  # type: ignore
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet  # type: ignore
    from reportlab.lib.units import mm  # type: ignore
    from reportlab.platypus import (HRFlowable, PageBreak, Paragraph, Preformatted,  # type: ignore
                                    SimpleDocTemplate, Spacer, Table, TableStyle)

    font = _ensure_pdf_font()
    base = getSampleStyleSheet()
    body = ParagraphStyle("zcBody", parent=base["BodyText"], fontName=font,
                          fontSize=10.5, leading=18, alignment=TA_LEFT, wordWrap="CJK",
                          spaceAfter=6)
    cell = ParagraphStyle("zcCell", parent=body, fontSize=9, leading=13, spaceAfter=0)
    code = ParagraphStyle("zcCode", parent=body, fontName=font, fontSize=9, leading=13,
                          backColor=colors.HexColor("#F3F4F6"), leftIndent=6, wordWrap="CJK")
    heading_styles = [
        ParagraphStyle(f"zcH{n}", parent=body, fontSize=[20, 17, 15, 13, 12, 11][n - 1],
                       leading=[28, 24, 21, 19, 17, 16][n - 1], spaceBefore=12, spaceAfter=8)
        for n in range(1, 7)
    ]

    html = text if _looks_like_html(text) else _md_to_html(text)
    story: list[Any] = []

    try:
        from bs4 import BeautifulSoup, NavigableString  # type: ignore
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        def inline(node: Any) -> str:
            out: list[str] = []
            for child in node.children:
                if isinstance(child, NavigableString):
                    out.append(xml_escape(str(child)))
                    continue
                name = child.name
                inner = inline(child)
                if name in ("strong", "b"):
                    out.append(f"<b>{inner}</b>")
                elif name in ("em", "i"):
                    out.append(f"<i>{inner}</i>")
                elif name == "u":
                    out.append(f"<u>{inner}</u>")
                elif name == "br":
                    out.append("<br/>")
                else:
                    out.append(inner)
            return "".join(out)

        def walk(node: Any) -> None:
            for child in node.children:
                name = getattr(child, "name", None)
                if name is None:
                    s = str(child).strip()
                    if s:
                        story.append(Paragraph(xml_escape(s), body))
                elif name and re.fullmatch(r"h[1-6]", name):
                    story.append(Paragraph(inline(child), heading_styles[int(name[1]) - 1]))
                elif name == "p":
                    if child.get_text(strip=True):
                        story.append(Paragraph(inline(child), body))
                elif name in ("ul", "ol"):
                    for idx, li in enumerate(child.find_all("li", recursive=False), 1):
                        mark = f"{idx}." if name == "ol" else "•"
                        story.append(Paragraph(f"{mark} {inline(li)}", body))
                elif name == "pre":
                    story.append(Preformatted(child.get_text(), code))
                elif name == "blockquote":
                    st = ParagraphStyle("zcQuote", parent=body, leftIndent=16,
                                        textColor=colors.HexColor("#444444"))
                    story.append(Paragraph(inline(child), st))
                elif name == "table":
                    rows = child.find_all("tr")
                    data: list[list[Any]] = []
                    ncols = 1
                    for r in rows:
                        cs = r.find_all(["td", "th"])
                        ncols = max(ncols, len(cs))
                        data.append([Paragraph(inline(c), cell) for c in cs])
                    if data:
                        avail = A4[0] - 36 * mm
                        tbl = Table(data, colWidths=[avail / ncols] * ncols)
                        tbl.setStyle(TableStyle([
                            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#AAAAAA")),
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF2F7")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 4),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ]))
                        story.append(tbl)
                        story.append(Spacer(1, 8))
                elif name == "hr":
                    story.append(HRFlowable(width="100%", thickness=0.6,
                                             color=colors.HexColor("#BBBBBB")))
                elif name == "br":
                    story.append(Spacer(1, 6))
                elif name in ("div", "section", "article", "body", "html", "main", "header", "footer"):
                    walk(child)

        walk(soup)
    except Exception:  # noqa: BLE001
        story = []

    if not story:
        for para in text.splitlines():
            if para.strip():
                story.append(Paragraph(xml_escape(para), body))

    doc = SimpleDocTemplate(str(target), pagesize=A4, title=title or "MuseBridge Document",
                            author="MuseBridge", leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm)
    doc.build(story)


def _write_document(text: str, target: Path, title: str = "") -> Path:
    """按目标扩展名在本机真正生成文件；返回实际写入路径。"""
    ext = target.suffix.lower()
    if ext not in WRITABLE_EXT:
        raise ValueError(f"不支持写入的扩展名 {ext}；可用：{sorted(WRITABLE_EXT)}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if ext in HTML_EXT:
        out = text if _looks_like_html(text) else (
            "<!doctype html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            f"<title>{xml_escape(title or target.stem)}</title></head><body>\n"
            + _md_to_html(text) + "\n</body></html>\n"
        )
        target.write_text(out, encoding="utf-8")
    elif ext in TEXT_EXT:
        out = _html_to_text(text) if _looks_like_html(text) else text
        target.write_text(out, encoding="utf-8")
    elif ext == ".docx":
        _write_docx(text, target, title)
    else:
        _write_pdf(text, target, title)
    return target


def _target_path(raw: str | None, default_dir: Path, default_stem: str,
                 ext: str | None = None, overwrite: bool = False) -> Path:
    """解析写入目标：必须落在 WRITE_ROOTS 内；默认不覆盖，覆盖时先留备份。"""
    if not raw or not str(raw).strip():
        base = _safe_name(f"{default_stem}_{_now()}", "muse_output", ext or ".md")
        target = default_dir / base
    else:
        target = Path(str(raw).strip()).expanduser().resolve()
    if target.suffix.lower() not in WRITABLE_EXT:
        raise ValueError(f"目标文件扩展名不支持：{target.name}；可用：{sorted(WRITABLE_EXT)}")
    if ext and target.suffix.lower() != ext.lower():
        raise ValueError(f"目标扩展名必须是 {ext}，实际是 {target.suffix}")
    if not any(target.is_relative_to(root) for root in WRITE_ROOTS):
        raise ValueError(
            f"写入路径不在 ALLOWED_WRITE_ROOTS 白名单内：{target}；"
            f"允许：{[str(r) for r in WRITE_ROOTS]}"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if not overwrite:
            stem, suffix = os.path.splitext(target.name)
            for i in range(1, 10000):
                candidate = target.with_name(f"{stem}_{i}{suffix}")
                if not candidate.exists():
                    return candidate
            raise RuntimeError("无法生成不重复的输出文件名")
        backup = target.with_name(f"{target.stem}_bak_{_now()}{target.suffix}")
        if backup.exists():
            backup = _unique_path("other", backup.name)
        shutil.copy2(target, backup)
    return target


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
    return _write_document(text, target)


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
    lines.append(f"允许写入根目录：{[str(r) for r in WRITE_ROOTS]}")
    lines.append("可生成本地格式：" + ", ".join(sorted(WRITABLE_EXT)))
    lines.append(f"Muse2API 地址：{API_BASE}")
    lines.append(f"MCP 地址：http://{CFG.get('BRIDGE_HOST', '127.0.0.1')}:{CFG.get('BRIDGE_PORT', 18611)}/mcp（仅本机 + 令牌鉴权）")
    lines.append("说明：MD/HTML/DOCX/PDF 均由本机生成并落盘，不从 muse.ai workspace 下载；"
                 "图片问答采用真实 multipart 上传至生图接口。")
    return "\n".join(lines)


@mcp.tool()
def muse_chat_files(
    paths: list[str],
    question: str,
    output_name: str | None = None,
    output_format: str = "md",
) -> str:
    """把 Agent @ 引用的本地文件真实读入并交给 Muse 处理，结果保存到 output。

    参数：
      paths         - 真实绝对路径数组（如 <Bridge 目录>\\input\\合同.pdf）。必须是实际文件路径，
                      不要只传文件名或描述；Python 会先在本地读取真实内容再发送。
      question      - 对文件提出的问题或处理要求。
      output_name   - 可选，输出文件名。
      output_format - 可选：md / txt / html / docx / pdf（默认 md），本机真实生成。

    处理方式（如实返回，不虚构"已理解附件"）：
      .md/.txt/.csv/.html/.docx/.pdf -> 本机抽取真实文本，走 /v1/chat/completions，
                                        回答按 output_format 在本机生成文件。
      .jpg/.png/.webp -> 真实 multipart 上传到 /v1/images/edits，以 question 为提示词，
                         下载生成结果图到 output/images。
    """
    if not question or not question.strip():
        raise ValueError("question 不能为空。")
    fmt = (output_format or "md").lower().lstrip(".")
    if fmt not in {"md", "txt", "html", "htm", "docx", "pdf"}:
        raise ValueError("output_format 只能是 md / txt / html / docx / pdf")
    ext = ".html" if fmt == "htm" else "." + fmt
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
        subdir = "markdown" if ext in {".md", ".txt"} else "documents"
        out = _save_text(answer, subdir, output_name, stem, ext)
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
    output_format: str = "md",
) -> str:
    """读取本地 MD/TXT/CSV/HTML 的真实内容，交给 Muse 修改，另存为新文件（不覆盖原件）。

    参数：
      path          - @ 引用的本地 .md/.txt/.csv/.html 真实绝对路径。
      instruction   - 修改要求，例如"精简为 500 字并保留结论"。
      output_name   - 可选，输出文件名（默认自动加时间戳）。
      output_format - 可选：md / txt / html / docx / pdf（默认 md），本机真实生成。
    """
    p = _validate_input(path, TEXT_EXT | HTML_EXT)
    if not instruction or not instruction.strip():
        raise ValueError("instruction 不能为空。")
    fmt = (output_format or "md").lower().lstrip(".")
    if fmt not in {"md", "txt", "html", "htm", "docx", "pdf"}:
        raise ValueError("output_format 只能是 md / txt / html / docx / pdf")
    ext = ".html" if fmt == "htm" else "." + fmt
    content, _ = _extract_text(p)
    prompt = (
        "以下是用户提供的本地文本文档原文。请按用户要求修改，只输出修改后的完整正文，"
        "不要解释过程。\n\n===== 原文 =====\n" + content[:180000] +
        "\n\n===== 修改要求 =====\n" + instruction.strip()
    )
    answer = _chat(prompt, system="你是严谨的中文文档编辑。")
    subdir = "markdown" if ext in {".md", ".txt"} else "documents"
    out = _save_text(answer, subdir, output_name, f"{p.stem}_rewritten", ext)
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
    path: str | None = None,
    overwrite: bool = False,
) -> str:
    """把文本保存为本地文件；按扩展名真实生成 MD/TXT/HTML/DOCX/PDF。

    参数：
      content  - 要保存的文本内容（Markdown 或 HTML 均可）。
      filename - 可选，文件名；缺省自动生成带时间戳的文件名。
      subdir   - 可选：markdown / documents / images / videos（默认 markdown）。
      path     - 可选，明确的目标绝对路径；给了就忽略 subdir/filename。
      overwrite- 可选，True 表示覆盖目标（会先自动留一份 _bak 备份）。
    """
    if subdir not in SUBDIRS:
        raise ValueError(f"subdir 必须是 {sorted(SUBDIRS)} 之一")
    if path:
        stem = Path(str(path)).stem or f"saved_{_now()}"
        target = _target_path(path, SUBDIRS[subdir], stem, overwrite=overwrite)
        _write_document(content, target, title=stem)
        return f"已保存：{target}"
    ext = Path(filename).suffix.lower() if filename else ".md"
    if ext not in WRITABLE_EXT:
        ext = ".md"
    if ext in {".docx", ".pdf"} and subdir == "markdown":
        subdir = "documents"
    out = _save_text(content, subdir, filename, f"saved_{_now()}", ext)
    return f"已保存：{out}"


@mcp.tool()
def muse_read_file(path: str, max_chars: int = 120000) -> str:
    """在本机真实读取一个文件的文本/正文并原样返回，不依赖远端 workspace。

    支持 .md/.txt/.markdown/.csv/.html/.htm/.docx/.pdf；PDF 需文本层，
    扫描件会明确报错。路径必须落在 ALLOWED_INPUT_ROOTS 白名单内。
    """
    p = _validate_input(path, ALL_EXT)
    text, method = _extract_text(p)
    truncated = len(text) > max_chars
    head = text[:max_chars]
    return (f"[{method}] {p}\n{head}"
            + (f"\n\n[内容已截断，共 {len(text)} 字符]" if truncated else ""))


@mcp.tool()
def muse_write_file(
    content: str,
    path: str,
    overwrite: bool = False,
    title: str | None = None,
) -> str:
    """把内容写到本机指定路径；按扩展名真实生成 MD/TXT/HTML/DOCX/PDF。

    与 muse_save_output 的区别：本工具用于"编辑/生成到明确位置"，支持 overwrite。
    目标必须落在 ALLOWED_WRITE_ROOTS 白名单内；覆盖前会自动留 _bak 备份。
    """
    target = _target_path(path, OUTPUT_DIR, f"muse_{_now()}", overwrite=overwrite)
    _write_document(content, target, title or target.stem)
    return f"已写入：{target}"


@mcp.tool()
def muse_generate_document(
    prompt: str,
    path: str,
    title: str | None = None,
    source_paths: list[str] | None = None,
    overwrite: bool = False,
) -> str:
    """调用 muse.spark 生成正文，并【在本机】写成 MD/HTML/DOCX/PDF 文件。

    这是"不用从 muse.ai workspace 下载"的主工具：模型只产出文字，
    文件格式与落盘全部由 Bridge 在 Windows 本机完成。

    参数：
      prompt       - 要写什么 / 改写要求。
      path         - 本机目标绝对路径，扩展名决定格式（.md/.html/.docx/.pdf 等）。
      title        - 可选，文档标题。
      source_paths - 可选，@ 引用的本地素材文件；会真实读取内容后一并交给 Muse。
      overwrite    - 可选，True 覆盖目标（自动留备份）。
    """
    if not prompt or not prompt.strip():
        raise ValueError("prompt 不能为空。")
    target = _target_path(path, OUTPUT_DIR, f"muse_{_now()}", overwrite=overwrite)
    sections: list[str] = []
    if source_paths:
        for p in _validate_many(source_paths, ALL_EXT):
            content, method = _extract_text(p)
            sections.append(f"===== 素材：{p.name}（{method}）=====\n{content[:120000]}")
    parts = [
        "你是文档撰写助手。只输出文档正文，不要解释过程，不要用代码块包裹全文。",
        "使用 Markdown 结构（# 标题、## 小节、列表、表格）以便桥接器转换为目标格式。",
    ]
    if sections:
        parts.append("下面素材均为本机真实读取的内容，请严格依据它们：\n" + "\n\n".join(sections))
    parts.append("===== 写作要求 =====\n" + prompt.strip())
    body = _chat("\n\n".join(parts), system="你是严谨的中文文档撰写助手。")
    if not body.strip():
        raise RuntimeError("muse.spark 返回了空内容，未写入文件。")
    _write_document(body, target, title or target.stem)
    return f"muse.spark 已生成正文；本机文件：{target}（{len(body)} 字符）"


@mcp.tool()
def muse_convert_file(path: str, output_path: str, overwrite: bool = False) -> str:
    """本机格式转换，不消耗模型额度：MD/HTML/TXT <-> HTML/DOCX/PDF/MD/TXT。

    例：把 .html 转成 .docx、把 .md 转成 .pdf、把 .docx 抽成 .md。
    """
    src = _validate_input(path, ALL_EXT)
    text, _ = _extract_text(src)
    target = _target_path(output_path, OUTPUT_DIR, f"{src.stem}_converted", overwrite=overwrite)
    _write_document(text, target, title=target.stem)
    return f"已在本机转换：{src} → {target}"


# ---------------------------------------------------------------------------
# 文件感知 OpenAI 兼容代理
# ---------------------------------------------------------------------------
# 背景：Muse2API 的 function calling 是尽力适配，实测模型不会可靠返回
# tool_calls（甚至虚构"已写入"）。因此不能把 muse.spark 当作会调 apply_patch
# 的 Agent 主模型。本代理换一条可靠路径：
#   1. 客户端把 muse.spark 指向本代理（而非 Muse2API 直连）；
#   2. 代理扫描消息里的本地绝对路径，在 Windows 本机【真实读取文件内容】；
#   3. 把真实内容注入 prompt 后转发给 Muse2API；
#   4. Muse 的回复按用户"保存到 <路径>"的意图落盘，或自动存到 output。
# 这样即使主模型是 Muse，也能真实引用本地文件、并把处理/生成结果写回磁盘。

FILE_PATH_RE = re.compile(
    r'([A-Za-z]:[\\/][^\s"\'<>|\r\n]{1,240}?\.(?:pdf|docx?|md|txt|markdown|'
    r'html?|csv|svg|json|ya?ml|xml|toml|ini|log|py|js|ts|css|'
    r'jpg|jpeg|png|webp|gif|bmp))',
    re.I,
)
# 显式保存路径允许常见文本/代码与文档；图片由图片接口单独处理，不走文本落盘。
SAVE_RE = re.compile(
    r'(?:保存到|另存为|另存到|写入|输出到|保存至|生成到|写成)\s*[:：]?\s*'
    r'([A-Za-z]:[\\/][^\s"\'<>|\r\n]{1,240}?\.(?:md|txt|markdown|html?|'
    r'docx|pdf|csv|svg|json|ya?ml|xml|toml|ini|log|py|js|ts|css))',
    re.I,
)

# ---- 自动落盘技能 -----------------------------------------------------------
# 用户只要表达“写/改/生成/编辑”的意图，就自动补上隐藏的保存路径。
# 不需要用户说“请调用 xxx”或“保存到 xxx”。路径与格式由脚本里的规则决定。
WRITE_INTENT_RE = re.compile(
    r"(?:帮我|请|麻烦|帮忙)?\s*(?:"
    r"写|撰写|起草|生成|创建|新建|编制|制作|整理成|扩写成|缩写成|改写成|改成|"
    r"调整为|优化成|改写|重写|修改|编辑|修订|润色|精简|压缩成|翻译成|转成|转换为|导出为|"
    r"输出为|输出成|输出到|输出一份|输出文档|输出报告|输出文件|"
    r"总结成|写成|做一份|来一份|出一份|拟一份|起草一份|生成一个|写一份|写个"
    r")|\b(?:write|draft|generate|create|produce|edit|modify|rewrite|revise|"
    r"save|export|convert|compose|compile)\b",
    re.I,
)
NO_WRITE_RE = re.compile(
    r"(?:怎么写|如何写|怎么写好|怎么改|如何改|写作建议|是什么意思|解释一下|"
    r"讲讲|讲解|什么是|为什么|能不能|是否可以|举例说明|举个例子|教程|"
    r"只输出|仅输出|逐行输出|只回答|仅回答|只列出|仅列出|不要写文件|不要保存)",
    re.I,
)
FORMAT_HINT_RE = re.compile(
    r"\bpdf\b|\.pdf|word|\bdocx?\b|\.docx?|html?|网页|markdown|\.md\b",
    re.I,
)
IMAGE_INTENT_RE = re.compile(
    r"图片|图像|插图|配图|海报|图标|照片|画图|画一张|生成.*图|做.*图|"
    r"\bimage\b|\bpicture\b|\bphoto\b|\bposter\b|\bdraw\b",
    re.I,
)


def _msg_text(messages: list[Any]) -> str:
    """把 messages/input 里的文本拼出来，用于扫描路径与保存意图。"""
    parts: list[str] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, str):
            parts.append(c)
        elif isinstance(c, list):
            for item in c:
                if isinstance(item, dict) and item.get("type") in (None, "text", "input_text", "output_text"):
                    parts.append(str(item.get("text") or ""))
        if isinstance(m.get("input"), str):
            parts.append(m["input"])
    return "\n".join(parts)


def _last_user_text(messages: list[Any]) -> str:
    """只取**最后一条用户消息**的文本。

    落盘意图必须只看当前这一轮：Agent 客户端（ZCode 等）每轮都会把完整
    历史一起发过来，若在全部历史上判断，历史上任何一句话都会污染结果。
    实测踩过的坑：历史里有一句「为什么仍然不能把…放本地」，命中了
    NO_WRITE_RE 的 `为什么`，于是之后每轮都被判成「不想落盘」。
    """
    for m in reversed(messages or []):
        if not isinstance(m, dict):
            continue
        if str(m.get("role", "")).lower() not in ("user", ""):
            continue
        c = m.get("content")
        if isinstance(c, str) and c.strip():
            return c
        if isinstance(c, list):
            parts = [str(it.get("text") or "") for it in c
                     if isinstance(it, dict)
                     and it.get("type") in (None, "text", "input_text")]
            text = "\n".join(p for p in parts if p)
            if text.strip():
                return text
        if isinstance(m.get("input"), str) and m["input"].strip():
            return m["input"]
    return ""


def _has_write_intent(text: str) -> bool:
    """判断用户是否真的要落盘，而不是在问‘怎么写’这类问题。"""
    if not text:
        return False
    if NO_WRITE_RE.search(text):
        return False
    return bool(WRITE_INTENT_RE.search(text))


def _topic_slug(text: str, limit: int = 40) -> str:
    """从用户这句话里提炼一个可用作文件名的主体词。

    优先《书名》《标题》里的内容，其次去掉指令性套话后的主干。
    Windows 文件名非法字符统一替换，避免落盘时才失败。
    """
    t = text or ""
    m = re.search(r"《([^》]{1,30})》", t)
    if m:
        # 书名后面的文体词一并带上："《X》…简介" -> "X简介"，
        # 单用书名会和原书重名，落盘后分不清是书还是文档。
        tail = t[m.end():m.end() + 12]
        kind = re.search(r"(简介|介绍|简述|概述|说明|总结|书评|读后感|分析|报告)", tail)
        core = m.group(1) + (kind.group(1) if kind else "")
    else:
        core = re.sub(
            r"请|帮我|麻烦|写一段|写一篇|写个|写一份|撰写|生成|一段|一篇|"
            r"简介|介绍|简述|概述|说明|总结|内容|文字|正文|文档|文件|"
            r"\d+\s*字左右|\d+\s*字|左右|"
            r"写入|保存到|另存为|输出到|存成|存为|导出为|"
            r"用|这些|这份|该|把|将|的|并|然后|md|markdown|"
            r"[，。、：:；;！!？?（）()【】\[\]\"'“”‘’]",
            " ", t, flags=re.I)
        core = " ".join(core.split())
    core = re.sub(r'[\\/:*?"<>|]', "", core).strip(" .-_")
    core = " ".join(core.split())[:limit].strip()
    return core or ""


def _auto_target(text: str) -> tuple[Path, bool]:
    """按用户话语自动决定目标路径与格式，返回 (目标, 是否覆盖原文件)。"""
    existing = [p for p in _scan_input_paths(text)]
    source = existing[-1] if existing else None
    overwrite = False

    if source and re.search(r"(?:覆盖原文件|直接改原文件|原地修改|替换原文件|overwrite)", text, re.I):
        return source, True

    if source:
        ext = source.suffix.lower()
        # 图片走 /v1/images/edits 真生成，不写文本；保留后缀供图片分支使用。
        if ext not in WRITABLE_EXT and ext not in IMAGE_EXT:
            ext = ".md"
        base = source.parent if any(source.is_relative_to(r) for r in WRITE_ROOTS) else OUTPUT_DIR
        target = base / f"{source.stem}_muse_{_now()}{ext}"
        return target, False

    if IMAGE_INTENT_RE.search(text or ""):
        return OUTPUT_DIR / "images" / f"muse_auto_{_now()}.png", False

    hint = FORMAT_HINT_RE.search(text or "")
    token = hint.group(0).lower() if hint else AUTO_DEFAULT_FORMAT
    if "pdf" in token:
        ext, subdir = ".pdf", "documents"
    elif "doc" in token or "word" in token:
        ext, subdir = ".docx", "documents"
    elif "htm" in token:
        ext, subdir = ".html", "documents"
    elif "md" in token or "markdown" in token:
        ext, subdir = ".md", "markdown"
    else:
        ext = "." + AUTO_DEFAULT_FORMAT if AUTO_DEFAULT_FORMAT in {"md", "txt", "html", "docx", "pdf", "csv"} else ".md"
        subdir = "markdown" if ext in {".md", ".txt", ".csv"} else "documents"
    # 用户要求「用这些文字的内容简述命名」时，用主题词而不是时间戳，
    # 否则输出目录会堆满 muse_auto_2026xxxx.md，根本认不出哪份是哪份。
    stem = _topic_slug(text) if re.search(r"命名|文件名|标题命名|name", text or "", re.I) else ""
    if not stem:
        stem = f"muse_auto_{_now()}"
    return OUTPUT_DIR / subdir / f"{stem}{ext}", False


def _apply_auto_skill(body: dict[str, Any], all_text: str) -> tuple[dict[str, Any], Path | None, bool]:
    """把自动落盘指令注入上游请求；用户无需显式写保存提示词。"""
    if not AUTO_WRITE_SKILL or not _has_write_intent(all_text):
        return body, None, False
    # 用户已经明确写了路径：走原有显式逻辑，不重复注入。
    if SAVE_RE.search(all_text):
        return body, None, False
    target, overwrite = _auto_target(all_text)
    # 图片由 /v1/images/* 直接生成，不走文本补全，无需注入写作指令。
    if target.suffix.lower() in IMAGE_EXT:
        return body, target, overwrite
    directive = (
        "\n\n【MuseBridge 自动落盘技能已触发】\n"
        f"用户要求生成/修改文档，但没有指定保存位置。桥接器已在本机选定目标：{target}。\n"
        f"请只输出该文档的【完整正文】（Markdown 结构：# 标题、## 小节、列表、表格），"
        "不要输出解释、过程、询问，也不要用代码块包裹整篇正文。"
        "桥接器会自动把你的正文写成目标格式并保存到上述本机路径。"
    )
    out = dict(body)
    if "messages" in out:
        msgs = [dict(m) if isinstance(m, dict) else m for m in (out.get("messages") or [])]
        sys_idx = next((i for i, m in enumerate(msgs)
                        if str(m.get("role", "")).lower() == "system"), None)
        if sys_idx is None:
            msgs.insert(0, {"role": "system", "content": directive.strip()})
        else:
            cur = msgs[sys_idx].get("content")
            msgs[sys_idx]["content"] = (cur + "\n" + directive) if isinstance(cur, str) else directive.strip()
        out["messages"] = msgs
    else:
        out["instructions"] = str(out.get("instructions") or "") + directive
    return out, target, overwrite


def _scan_input_paths(text: str) -> list[Path]:
    """从文本里找出白名单内、真实存在、大小合规的本地文件。"""
    found: list[Path] = []
    for m in FILE_PATH_RE.finditer(text or ""):
        try:
            p = Path(m.group(1)).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not any(p.is_relative_to(root) for root in INPUT_ROOTS):
            continue
        if not p.is_file() or p.stat().st_size > MAX_FILE_BYTES:
            continue
        if p not in found:
            found.append(p)
    return found


def _inject_file_content(messages: list[Any], input_text: str) -> tuple[list[Any], list[str]]:
    """把本地文件的真实内容注入到最后一条 user 消息；返回 (新消息, 说明)。"""
    paths = _scan_input_paths(input_text)
    if not paths:
        return messages, []
    blocks: list[dict[str, Any]] = []
    notes: list[str] = []
    for p in paths:
        notes.append(f"已真实读取本地文件：{p}")
        ext = p.suffix.lower()
        if ext in IMAGE_EXT:
            mime = MIME_BY_EXT.get(ext, "image/png")
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            blocks.append({"type": "text", "text": f"===== 本地图片 {p.name} ====="})
            blocks.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        else:
            try:
                text, method = _extract_text(p)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"读取失败（{p.name}）：{exc}")
                continue
            blocks.append({
                "type": "text",
                "text": f"\n===== 本地文件 {p.name}（{method}；真实路径 {p}）=====\n{text[:120000]}\n===== 文件结束 =====\n",
            })
    if not blocks:
        return messages, notes
    new_msgs = [dict(m) if isinstance(m, dict) else m for m in messages]
    idx = None
    for i in range(len(new_msgs) - 1, -1, -1):
        if isinstance(new_msgs[i], dict) and str(new_msgs[i].get("role", "")).lower() == "user":
            idx = i
            break
    if idx is None:
        new_msgs.append({"role": "user", "content": blocks})
        return new_msgs, notes
    cur = new_msgs[idx].get("content")
    if isinstance(cur, str):
        new_msgs[idx]["content"] = ([{"type": "text", "text": cur}] if cur else []) + blocks
    elif isinstance(cur, list):
        new_msgs[idx]["content"] = list(cur) + blocks
    else:
        new_msgs[idx]["content"] = blocks
    return new_msgs, notes


async def _proxy_to_muse(body: dict[str, Any], api_path: str) -> dict[str, Any]:
    """把（已注入文件内容的）请求转发给 Muse2API，返回 JSON。

    注意：api_path 传进来时**不带** `/v1` 前缀（如 "chat/completions"），
    但 Muse2API 只把这些接口挂在 `/v1/` 下面。以前用
    `urljoin(API_BASE, api_path.lstrip("/"))` 会拼成 `/chat/completions`，
    上游 404、再被打包成 502，ZCode 里 muse-spark 因此永远连不上。

    muse.ai 网页偶发「页面加载超时」会返回 502；这类故障几秒后自愈，
    所以这里在桥内做退避重试，避免把瞬时抖动放大成客户端侧的整轮失败。
    """
    url = urljoin(API_BASE, "v1/" + api_path.lstrip("/"))
    attempts = max(1, int(CFG.get("PROXY_RETRIES", 3)))
    delay = float(CFG.get("PROXY_RETRY_DELAY_SEC", 2.0))
    # 无论客户端要流式还是非流式，向 Muse2API 一律要**非流式**响应：
    # 桥需要完整文本才能做落盘判断，SSE 一旦开始就无法回头解析成 JSON。
    upstream_body = dict(body)
    upstream_body["stream"] = False
    last: str = ""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(TIMEOUT, connect=15.0),
        trust_env=False,   # 同上：本机回环流量绝不能被系统代理接管
    ) as c:
        for i in range(attempts):
            try:
                r = await c.post(
                    url,
                    json=upstream_body,
                    headers={"Authorization": f"Bearer {API_KEY}"},
                )
            except Exception as exc:  # noqa: BLE001
                last = f"{type(exc).__name__}: {exc}"
            else:
                if r.status_code < 400:
                    try:
                        return r.json()
                    except Exception as exc:  # noqa: BLE001
                        # 上游声称成功却不是 JSON（极少数代理/网关会回 HTML），
                        # 当作可重试的上游故障处理，而不是抛到客户端。
                        last = f"上游返回非 JSON（{exc}）：{r.text[:300]}"
                else:
                    last = f"Muse2API HTTP {r.status_code}: {r.text[:400]}"
                    # 4xx 是请求本身的问题，重试没有意义。
                    if 400 <= r.status_code < 500:
                        break
            if i + 1 < attempts:
                import asyncio as _asyncio
                await _asyncio.sleep(delay * (i + 1))
    raise RuntimeError(last or "Muse2API 请求失败")


def _reply_text(data: dict[str, Any], api_path: str) -> str:
    """从 chat.completions / responses 响应里取文本。"""
    if api_path.endswith("responses"):
        for o in data.get("output", []):
            if isinstance(o, dict) and o.get("type") == "message":
                for c in o.get("content", []):
                    if isinstance(c, dict) and c.get("type") in ("output_text", "text"):
                        return str(c.get("text") or "")
        return ""
    try:
        return str(data["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError):
        return ""


def _body_from_reply(reply: str) -> str:
    """模型若用代码围栏包住整篇文档，取最长的一块作为正文。"""
    blocks = re.findall(r"```(?:markdown|md|html)?\s*\n(.*?)\n```", reply or "", re.S | re.I)
    if blocks:
        best = max(blocks, key=len).strip()
        if best:
            return best
    return (reply or "").strip()


def _save_reply(
    text: str,
    all_text: str,
    source_paths: list[Path],
    auto_target: Path | None = None,
    auto_overwrite: bool = False,
) -> str | None:
    """按保存意图在本机真实落盘；自动技能已选好路径时优先使用。"""
    m = SAVE_RE.search(all_text or "") or SAVE_RE.search(_body_from_reply(text))
    if m:
        target = _target_path(m.group(1), OUTPUT_DIR, f"muse_proxy_{_now()}")
        body = _body_from_reply(text)
        if not body:
            raise RuntimeError("模型回复为空，无法写入文件")
        return str(_write_document(body, target, title=target.stem))
    if auto_target is not None:
        target = _target_path(str(auto_target), OUTPUT_DIR, auto_target.stem,
                              overwrite=auto_overwrite)
        body = _body_from_reply(text)
        if not body:
            raise RuntimeError("模型回复为空，无法写入文件")
        return str(_write_document(body, target, title=target.stem))
    # 引用了文件 ≠ 要写文件。没有明确保存路径、也没有自动落盘意图时，
    # 绝不擅自把回答存盘，否则每次问答都会在 output 里堆垃圾文件。
    return None


def _resolve_image_target(target: Path, overwrite: bool) -> Path:
    """图片目标也要过写白名单；默认不覆盖，覆盖前留备份。"""
    if target.suffix.lower() not in IMAGE_EXT:
        raise ValueError(f"图片目标扩展名不支持：{target.name}")
    if not any(target.is_relative_to(root) for root in WRITE_ROOTS):
        raise ValueError(f"写入路径不在 ALLOWED_WRITE_ROOTS 白名单内：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if not overwrite:
            stem, ext = os.path.splitext(target.name)
            for i in range(1, 10000):
                candidate = target.with_name(f"{stem}_{i}{ext}")
                if not candidate.exists():
                    return candidate
            raise RuntimeError("无法生成不重复的图片文件名")
        backup = target.with_name(f"{target.stem}_bak_{_now()}{target.suffix}")
        if backup.exists():
            backup = _unique_path("other", backup.name)
        shutil.copy2(target, backup)
    return target


async def _auto_image(target: Path, prompt: str, source_paths: list[Path], overwrite: bool) -> str:
    """图片意图：本地参考图走 /v1/images/edits，文生图走 /v1/images/generations。"""
    dest = _resolve_image_target(target, overwrite)
    endpoint = "v1/images/edits"
    files: list[tuple[str, tuple[str, bytes, str]]] = []
    for p in source_paths:
        if p.suffix.lower() in IMAGE_EXT:
            mime = MIME_BY_EXT.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or "image/png"
            files.append(("image", (p.name, p.read_bytes(), mime)))
    if not files:
        endpoint = "v1/images/generations"
    form: dict[str, Any] = {"prompt": prompt.strip(), "response_format": "url"}
    with _client() as c:
        r = c.post(urljoin(API_BASE, endpoint), data=form, files=files or None)
    _raise_for_status(r)
    downloaded = _download_from_payload(r.json(), "images", None, dest.stem, 0)
    # 用上游返回文件的真实后缀，避免 webp 字节被命名成 .png。
    final = dest.with_suffix(downloaded.suffix.lower() or ".png")
    if final.exists():
        stem, ext = os.path.splitext(final.name)
        for i in range(1, 10000):
            candidate = final.with_name(f"{stem}_{i}{ext}")
            if not candidate.exists():
                final = candidate
                break
    if downloaded.resolve() != final.resolve():
        shutil.copy2(downloaded, final)
    return str(final)


async def handle_proxy(request: Any, api_path: str) -> Any:
    """OpenAI 兼容代理入口：注入真实文件 -> 转发 Muse -> 落盘回复。"""
    try:
        return await _handle_proxy_inner(request, api_path)
    except Exception as exc:  # noqa: BLE001
        # 代理层任何未捕获异常都不能抛出：直接抛出会让 Starlette 返回裸 500，
        # 客户端拿不到原因、也没法区分"上游问题"和"桥自己的 bug"。
        return JSONResponse(
            {"error": {"message": f"MuseBridge 内部错误：{type(exc).__name__}: {exc}",
                       "type": "server_error", "code": 500}},
            status_code=500,
        )


async def _handle_proxy_inner(request: Any, api_path: str) -> Any:
    try:
        body = await request.json()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": f"invalid JSON: {exc}"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "body must be object"}, status_code=400)

    messages = body.get("messages") or body.get("input") or []
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    all_text = _msg_text(messages)
    # 落盘意图只看本轮最后一条用户消息：历史里的字眼不能左右当前判断。
    turn_text = _last_user_text(messages if isinstance(messages, list) else [])
    injected, notes = _inject_file_content(messages if isinstance(messages, list) else [], all_text)
    if "messages" in body:
        body["messages"] = injected
    else:
        body["input"] = injected
    # 自动落盘技能：写/改/生成意图 -> 自动补路径与提示词，用户无需专门写调用指令。
    body, auto_target, auto_overwrite = _apply_auto_skill(body, turn_text)

    # 图片意图直接调用 Muse2API 图片接口，绝不能把模型文字写进 .png/.jpg。
    if AUTO_WRITE_SKILL and auto_target is not None and auto_target.suffix.lower() in IMAGE_EXT:
        image_sources = [p for p in _scan_input_paths(turn_text) if p.suffix.lower() in IMAGE_EXT]
        try:
            saved = await _auto_image(auto_target, turn_text, image_sources, auto_overwrite)
            data = {"id": "muse-image", "model": "muse-spark",
                    "choices": [{"index": 0, "message": {
                        "role": "assistant",
                        "content": f"已用 muse.spark 生成/编辑图片并保存到本机：{saved}",
                    }, "finish_reason": "stop"}]}
            if bool(body.get("stream")):
                return _as_sse(data, api_path, "")
            return JSONResponse(data)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": {"message": f"图片生成失败：{exc}",
                                           "type": "server_error", "code": 500}}, status_code=500)

    # 客户端要流式就保持流式：ZCode 等 Agent 依赖 SSE 增量渲染与超时判定，
    # 强行改成非流式会让它们一直等到全文才收到内容，长文极易被判定超时并重试。
    want_stream = bool(body.get("stream"))

    try:
        data = await _proxy_to_muse(body, api_path)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        # 上游只会笼统报「页面加载超时」，但实际最常见的原因是 muse.ai 会话失效：
        # 页面被重定向到登录页，于是永远等不到聊天输入框。这里给出可执行的下一步，
        # 否则用户会以为是自己网络或桥的问题，反复重试。
        if "页面加载超时" in msg or "未出现聊天输入框" in msg:
            msg = (msg + "\n\n【排查建议】这通常是 muse.ai 登录会话已失效："
                   "浏览器被重定向到登录页，因此等不到聊天输入框。"
                   "请打开 http://127.0.0.1:18610/admin 用浏览器扩展重新导入 cookie 后重试。"
                   "（MuseBridge 与网络正常；本地文件读写工具 muse_write_file / "
                   "muse_save_output 不受此问题影响。）")
        return JSONResponse(
            {"error": {"message": msg, "type": "server_error", "code": 502}},
            status_code=502,
        )

    reply = _reply_text(data, api_path)
    # 模型返回工具调用时由客户端自己执行，代理不重复落盘。
    choices = data.get("choices") or []
    message = choices[0].get("message", {}) if choices else {}
    has_tool_calls = bool(message.get("tool_calls")) if isinstance(message, dict) else False
    try:
        saved = None if has_tool_calls else _save_reply(
            reply, turn_text, _scan_input_paths(turn_text), auto_target, auto_overwrite
        )
        save_error = None
    except Exception as exc:  # noqa: BLE001
        saved = None
        save_error = str(exc)
    if saved:
        label = "自动落盘" if auto_target is not None else "保存到本地"
        suffix = f"\n\n\n[结果已由 MuseBridge {label}：{saved}]"
    elif save_error:
        suffix = f"\n\n\n[MuseBridge 本地写入失败：{save_error}]"
    else:
        suffix = ""
    if suffix:
        if api_path.endswith("responses"):
            for o in data.get("output", []):
                if isinstance(o, dict) and o.get("type") == "message":
                    for c in o.get("content", []):
                        if isinstance(c, dict) and c.get("type") in ("output_text", "text"):
                            c["text"] = str(c.get("text") or "") + suffix
                            break
        else:
            try:
                data["choices"][0]["message"]["content"] = str(
                    data["choices"][0]["message"].get("content") or "") + suffix
            except (KeyError, IndexError, TypeError):
                pass

    if want_stream:
        return _as_sse(data, api_path, suffix)
    return JSONResponse(data)


def _as_sse(data: dict[str, Any], api_path: str, suffix: str) -> Any:
    """把已经拿到的完整结果重新封装成 OpenAI 风格的 SSE 流。

    上游 muse2api 的非流式响应是一次性返回的，这里把它切片回吐给客户端，
    让 Agent 侧仍然走 SSE 解析路径，同时保证落盘提示只追加在最后一帧。
    """
    import json as _json

    from starlette.responses import StreamingResponse

    text = _reply_text(data, api_path)
    body_text = text + suffix
    chunk_id = str(data.get("id") or "chatcmpl-bridge")
    created = int(data.get("created") or time.time())
    model = str(data.get("model") or "muse-spark")

    if api_path.endswith("responses"):
        def gen():
            for i in range(0, len(body_text), 64):
                piece = body_text[i:i + 64]
                payload = {"type": "response.output_text.delta", "delta": piece}
                yield f"data: {_json.dumps(payload, ensure_ascii=False)}\n\n"
            done = {"type": "response.completed",
                    "response": {"status": "completed", "output_text": body_text}}
            yield f"data: {_json.dumps(done, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    def gen():
        head = {"id": chunk_id, "object": "chat.completion.chunk", "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]}
        yield f"data: {_json.dumps(head, ensure_ascii=False)}\n\n"
        for i in range(0, len(body_text), 64):
            piece = body_text[i:i + 64]
            chunk = {"id": chunk_id, "object": "chat.completion.chunk", "created": created,
                     "model": model,
                     "choices": [{"index": 0, "delta": {"content": piece},
                                  "finish_reason": None}]}
            yield f"data: {_json.dumps(chunk, ensure_ascii=False)}\n\n"
        tail = {"id": chunk_id, "object": "chat.completion.chunk", "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        yield f"data: {_json.dumps(tail, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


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
        path = scope.get("path", "")
        if path == "/health":
            await PlainTextResponse("ok")(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        auth = headers.get(b"authorization", b"").decode("latin-1")
        token_header = headers.get(b"x-bridge-token", b"").decode("latin-1")
        # 模型代理端点：接受客户端配置的 Muse API Key（即 Muse2API 的 key）
        if path.startswith("/v1/"):
            if auth != f"Bearer {API_KEY}":
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return
        # MCP 端点：接受 Bridge 令牌
        if auth != self.expected and token_header != CFG["BRIDGE_TOKEN"]:
            await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
            return
        await self.app(scope, receive, send)


# 上游不可达时的兜底模型清单，保证客户端"切换模型"探测不会因为一个 404 直接判定不可用。
_FALLBACK_MODELS: list[dict[str, Any]] = [
    {"id": "muse-spark", "object": "model", "owned_by": "muse",
     "description": "Muse Spark —— 文本 / 代码对话"},
    {"id": "muse-image", "object": "model", "owned_by": "muse",
     "description": "Muse Image —— 文生图 / 图像编辑"},
    {"id": "muse-video", "object": "model", "owned_by": "muse",
     "description": "Muse Video —— 文生视频 / 图生视频"},
]


async def _models_endpoint(request: Any) -> Any:
    """透传上游 /v1/models；上游暂时不可用时返回内置清单。

    客户端（WorkBuddy / WorkBuddy AI / ZCode / Cherry 等）在切换模型前普遍会
    先探测这个端点。桥接早期只注册了 chat/completions 与 responses，探测直接
    404，界面就把 muse-spark 标成"不可用"，与上游是否健康无关。
    """
    import asyncio

    def _fetch() -> dict[str, Any]:
        try:
            with _client() as c:
                r = c.get(API_BASE + "v1/models", timeout=5.0)
            if r.status_code < 400:
                data = r.json()
                if isinstance(data, dict) and data.get("data"):
                    return data
        except Exception:  # noqa: BLE001
            pass
        return {"object": "list", "data": _FALLBACK_MODELS}

    return JSONResponse(await asyncio.to_thread(_fetch))


async def _chat_endpoint(request: Any) -> Any:
    return await handle_proxy(request, "chat/completions")


async def _responses_endpoint(request: Any) -> Any:
    return await handle_proxy(request, "responses")


def build_http_app() -> TokenGuard:
    app = mcp.streamable_http_app()
    app.routes.append(Route("/health", lambda request: PlainTextResponse("ok")))
    # 必须是 async 端点：同步 lambda 返回 coroutine 时 Starlette 不会 await，会直接 500。
    app.routes.append(Route("/v1/models", _models_endpoint, methods=["GET"]))
    app.routes.append(Route("/v1/chat/completions", _chat_endpoint, methods=["POST"]))
    app.routes.append(Route("/v1/responses", _responses_endpoint, methods=["POST"]))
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
