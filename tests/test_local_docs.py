#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MuseBridge 本地文档链路回归测试。

不访问真实 muse.ai / muse2api：用本机假上游模拟 /v1/chat/completions，
验证模型代理与 MCP 工具确实把文件写在本地磁盘，且格式是真正可用的
MD / HTML / DOCX / PDF，而不是把纯文本改个后缀。

运行（<Bridge 目录> 为项目实际路径）：
    & "<Bridge 目录>\\.venv\\Scripts\\python.exe" "<Bridge 目录>\\tests\\test_local_docs.py"
"""

from __future__ import annotations

import base64
import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import muse_bridge as m  # noqa: E402

WORK = ROOT / "temp" / "test_local_docs"
SEEN: list[dict] = []

REPLY = (
    "# 代理生成标题\n\n"
    "这是一段来自 muse.spark 的中文正文，含 **加粗**。\n\n"
    "| 项目 | 值 |\n|---|---|\n| 格式 | 本地生成 |\n\n"
    "- 第一条\n- 第二条\n"
)
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)


class FakeMuse(BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        return

    def _send(self, obj: object, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path.startswith("/healthz"):
            self._send({"ok": True})
        elif self.path.startswith("/v1/models"):
            self._send({"data": [{"id": "muse-spark"}]})
        elif self.path.startswith("/media/"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(PNG)))
            self.end_headers()
            self.wfile.write(PNG)
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(size) or b"{}"
        if "/v1/images/" in self.path:
            # multipart 上传不是 JSON，只需要确认请求到达并返回一张真 PNG。
            SEEN.append({"image_request": self.path})
            port = self.server.server_address[1]
            self._send({"data": [{"url": f"http://127.0.0.1:{port}/media/test.png"}]})
            return
        body = json.loads(raw)
        SEEN.append(body)
        self._send({
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "model": "muse-spark",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": REPLY},
                         "finish_reason": "stop"}],
        })


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    return port


def wait_http(url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1.0).status_code < 500:
                return
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    raise TimeoutError(f"服务未就绪：{url}")


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    source = WORK / "source.html"
    source.write_text(
        "<html><head><title>素材标题</title></head>"
        "<body><h1>来自 HTML 的真实正文</h1><p>关键句：桥接器读取了本地 HTML。</p></body></html>",
        encoding="utf-8",
    )

    # 用临时端口，避免和真实运行的 Muse2API / Bridge 抢端口。
    fake_port, bridge_port = free_port(), free_port()
    m.API_BASE = f"http://127.0.0.1:{fake_port}/"
    m.CFG = dict(m.CFG)
    m.CFG["BRIDGE_PORT"] = bridge_port

    fake = ThreadingHTTPServer(("127.0.0.1", fake_port), FakeMuse)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    wait_http(str(m.API_BASE) + "healthz")

    import uvicorn

    app = m.build_http_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=bridge_port,
                                           log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    wait_http(f"http://127.0.0.1:{bridge_port}/health")

    headers = {"Authorization": f"Bearer {m.API_KEY}"}
    proxy_url = f"http://127.0.0.1:{bridge_port}/v1/chat/completions"
    outputs: dict[str, Path] = {}

    # 客户端切换模型前会探测模型列表；桥接必须转发而不是 404。
    models = httpx.get(f"http://127.0.0.1:{bridge_port}/v1/models",
                       headers=headers, timeout=10)
    assert models.status_code == 200, models.text
    assert "muse-spark" in [x["id"] for x in models.json()["data"]], models.text

    for ext in (".md", ".html", ".docx", ".pdf"):
        target = WORK / f"proxy{ext}"
        if target.exists():
            target.unlink()
        payload = {
            "model": "muse-spark",
            "messages": [
                {"role": "system", "content": "请用中文回答"},
                {"role": "user", "content":
                 f"参考本地文件 {source} 的内容，把结果保存到 {target}。"},
            ],
            "stream": False,
        }
        with httpx.Client(timeout=60) as client:
            response = client.post(proxy_url, headers=headers, json=payload)
        assert response.status_code == 200, response.text
        data = response.json()
        content = data["choices"][0]["message"]["content"]
        assert "保存到本地：" in content, content
        assert target.is_file(), f"未生成文件：{target}"
        assert target.stat().st_size > 100, f"文件过小：{target}"
        outputs[ext] = target

    def ask(prompt: str) -> dict:
        payload = {
            "model": "muse-spark",
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        }
        with httpx.Client(timeout=60) as client:
            r = client.post(proxy_url, headers=headers, json=payload)
        assert r.status_code == 200, r.text
        return r.json()

    def files_under(path: Path) -> set[Path]:
        return set(path.rglob("*.*")) if path.is_dir() else set()

    # 自动落盘技能：没有“请调用工具”/“保存到”也能自己决定路径并写盘
    md_dir = ROOT / "output" / "markdown"
    doc_dir = ROOT / "output" / "documents"
    md_dir.mkdir(parents=True, exist_ok=True)
    doc_dir.mkdir(parents=True, exist_ok=True)
    before_md, before_doc, before_work = files_under(md_dir), files_under(doc_dir), files_under(WORK)

    d = ask("帮我写一份关于合同审查的报告")
    new_md = files_under(md_dir) - before_md
    assert new_md and "自动落盘" in d["choices"][0]["message"]["content"]

    d = ask("生成 PDF 版的会议纪要")
    new_pdf = files_under(doc_dir) - before_doc
    assert any(p.suffix == ".pdf" for p in new_pdf), [str(p) for p in new_pdf]
    before_work = files_under(WORK)
    d = ask(f"把 {source} 改成正式说明")
    new_html = [p for p in files_under(WORK) - before_work if p.suffix == ".html"]
    assert new_html, "未自动改写本地 HTML"

    # 纯问答/问“怎么写”不应触发落盘
    before_md = files_under(md_dir)
    ask("总结一下这件事的要点")
    ask("怎么写一份报告？给我一些建议")
    ask(f"只输出口令本身，不要解释：{source}")
    assert files_under(md_dir) == before_md, "问句被误判为写文件"

    # SVG 与常见文本格式：真实读取 + 自动改写为真正的 .svg
    svg = WORK / "vector.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>MARK_SVG_OK</text></svg>',
                   encoding="utf-8")
    assert "MARK_SVG_OK" in m.muse_read_file(str(svg))
    before_work = files_under(WORK)
    ask(f"把 {svg} 改成蓝色标题")
    new_svg = [p for p in files_under(WORK) - before_work if p.suffix == ".svg"]
    assert new_svg and "代理生成标题" in new_svg[0].read_text(encoding="utf-8"), "SVG 未真实改写"
    assert any("MARK_SVG_OK" in json.dumps(s, ensure_ascii=False) for s in SEEN), "SVG 正文未注入上游"

    # 图片：本地参考图走 images/edits；无参考图走 generations；都是真 PNG
    png = WORK / "source.png"
    png.write_bytes(PNG)
    before_work = files_under(WORK)
    d = ask(f"把 {png} 改成红色")
    new_png = [p for p in files_under(WORK) - before_work if p.suffix == ".png"]
    assert new_png and new_png[0].read_bytes()[:8] == PNG[:8], "图片编辑未落盘为真 PNG"
    assert "图片" in d["choices"][0]["message"]["content"]

    img_dir = ROOT / "output" / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    before_img = files_under(img_dir)
    ask("生成一张科技主题海报")
    assert any(p.suffix == ".png" for p in files_under(img_dir) - before_img), "文生图未落盘"

    # 流式兼容：客户端请求 stream=true 时必须收到 SSE，而不是 JSON
    with httpx.Client(timeout=60) as client:
        r = client.post(proxy_url, headers=headers, json={
            "model": "muse-spark",
            "messages": [{"role": "user", "content": "帮我写一段流式测试说明"}],
            "stream": True,
        })
    assert r.status_code == 200 and "text/event-stream" in r.headers.get("content-type", "")
    assert "data: " in r.text and "[DONE]" in r.text, r.text[:200]

    # 注入必须来自本地真实文件，而不是只传路径字符串
    assert any("来自 HTML 的真实正文" in json.dumps(seen, ensure_ascii=False) for seen in SEEN)

    assert outputs[".html"].read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html>")
    assert "本地生成" in outputs[".md"].read_text(encoding="utf-8")

    from docx import Document
    doc = Document(str(outputs[".docx"]))
    assert any("代理生成标题" in p.text for p in doc.paragraphs)
    assert len(doc.tables) >= 1

    try:
        import fitz
        pdf = fitz.open(str(outputs[".pdf"]))
        assert pdf.page_count >= 1
        assert "代理生成标题" in pdf[0].get_text()
    except ImportError:
        assert outputs[".pdf"].read_bytes()[:5] == b"%PDF-"

    # MCP 工具直调：模型生成 + 本机落盘、格式转换、读取
    generated = WORK / "generated.docx"
    if generated.exists():
        generated.unlink()
    msg = m.muse_generate_document("写一篇 200 字的中文说明", str(generated))
    assert generated.is_file() and "本机文件" in msg

    converted = WORK / "converted.pdf"
    if converted.exists():
        converted.unlink()
    msg = m.muse_convert_file(str(source), str(converted))
    assert converted.is_file() and "已在本机转换" in msg

    read = m.muse_read_file(str(source))
    assert "关键句：桥接器读取了本地 HTML。" in read

    status = m.muse_status()
    assert "可生成本地格式" in status and ".pdf" in status

    server.should_exit = True
    fake.shutdown()
    print("PASS: 自动落盘技能 + 代理/MCP 工具已在本机真实生成 MD/HTML/DOCX/PDF，并真实读取 HTML。")
    for ext, path in outputs.items():
        print(f"  {ext}: {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
