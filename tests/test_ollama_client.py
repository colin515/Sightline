"""Tests for native OllamaClient against a real loopback HTTP server simulating Ollama /api/*."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from sightline.brain.ollama_client import OllamaClient
from sightline.config import OllamaConfig


class _MockOllamaServer:
    """Minimal loopback HTTP/1.1 server speaking Ollama's native /api/chat, /api/tags, /api/ps."""

    def __init__(self, fail_first_chat_xml: bool = False, drop_before_done: bool = False) -> None:
        self.fail_first_chat_xml = fail_first_chat_xml
        self.drop_before_done = drop_before_done
        self.received_payloads: list[dict[str, Any]] = []
        self._chat_attempts = 0
        self._server: asyncio.AbstractServer | None = None
        self.port = 0

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return f"http://127.0.0.1:{self.port}"

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            req_line = (await reader.readline()).decode("utf-8", errors="replace")
            if not req_line:
                return
            parts = req_line.strip().split(" ")
            path = parts[1] if len(parts) > 1 else "/"
            content_len = 0
            while True:
                hdr = await reader.readline()
                if hdr in (b"\r\n", b"\n", b""):
                    break
                name, _, val = hdr.decode("utf-8", errors="replace").partition(":")
                if name.lower() == "content-length":
                    content_len = int(val.strip())
            body = await reader.readexactly(content_len) if content_len > 0 else b""
            payload = json.loads(body.decode("utf-8")) if body else {}

            if path == "/api/tags":
                resp_body = json.dumps({"models": [{"name": "qwen3.5:9b"}]}).encode("utf-8")
                self._write_response(writer, 200, "application/json", resp_body)
            elif path == "/api/ps":
                resp_body = json.dumps(
                    {
                        "models": [
                            {
                                "name": "qwen3.5:9b",
                                "size": 7_100_000_000,
                                "size_vram": 7_100_000_000,
                            }
                        ]
                    }
                ).encode("utf-8")
                self._write_response(writer, 200, "application/json", resp_body)
            elif path == "/api/chat":
                self.received_payloads.append(payload)
                if not payload.get("stream", True):
                    self._write_response(writer, 200, "application/json", b'{"done":true}')
                    return
                self._chat_attempts += 1
                if self.fail_first_chat_xml and self._chat_attempts == 1:
                    self._write_response(
                        writer,
                        500,
                        "application/json",
                        b'{"error":"xml syntax error: tool call parsing failed"}',
                    )
                    return
                chunks: list[dict[str, Any]] = [
                    {"message": {"role": "assistant", "content": "click #1\n"}, "done": False},
                ]
                if not self.drop_before_done:
                    chunks.append(
                        {
                            "message": {"role": "assistant", "content": 'done "Clicked"'},
                            "done": True,
                            "eval_count": 12,
                            "prompt_eval_count": 150,
                            "done_reason": "stop",
                        }
                    )
                ndjson = "\n".join(json.dumps(c) for c in chunks) + "\n"
                self._write_response(writer, 200, "application/x-ndjson", ndjson.encode("utf-8"))
            else:
                self._write_response(writer, 404, "application/json", b'{"error":"not found"}')
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    def _write_response(
        self, writer: asyncio.StreamWriter, status: int, ctype: str, body: bytes
    ) -> None:
        head = (
            f"HTTP/1.1 {status} OK\r\n"
            f"Content-Type: {ctype}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(head + body)


@pytest.mark.asyncio
async def test_ollama_client_streaming_think_toggle_warmup_health_and_xml_retry() -> None:
    srv = _MockOllamaServer(fail_first_chat_xml=True)
    base_url = await srv.start()
    client = OllamaClient(OllamaConfig(base_url=base_url, model="qwen3.5:9b"))
    try:
        assert await client.warm_up() is True
        health = await client.health()
        assert health["reachable"] is True
        assert health["model_installed"] is True
        assert health["vram_fully_resident"] is True

        # Streaming chat with automatic retry after Ollama's Qwen XML tool-call glitch
        deltas: list[str] = []
        async for d in client.stream_chat(
            system_prompt="sys",
            user_prompt="user",
            image_jpeg=b"\xff\xd8\xff\xd9",
            enable_thinking=False,
        ):
            deltas.append(d)
        assert "".join(deltas) == 'click #1\ndone "Clicked"'
        assert client.last_stats.eval_count == 12
        assert client.last_stats.truncated is False

        # Verify think=False was sent on fast turn, then think=True on recovery turn
        chat_payloads = [p for p in srv.received_payloads if p.get("stream") is True]
        assert chat_payloads[-1]["think"] is False
        assert "images" in chat_payloads[-1]["messages"][1]

        async for _ in client.stream_chat("sys", "recover", enable_thinking=True):
            pass
        chat_payloads2 = [p for p in srv.received_payloads if p.get("stream") is True]
        assert chat_payloads2[-1]["think"] is True
    finally:
        await client.aclose()
        await srv.stop()


@pytest.mark.asyncio
async def test_ollama_premature_eof_marks_truncated_and_rejects_non_loopback_restart() -> None:
    srv = _MockOllamaServer(drop_before_done=True)
    base_url = await srv.start()
    client = OllamaClient(OllamaConfig(base_url=base_url, model="qwen3.5:9b"))
    try:
        chunks = [d async for d in client.stream_chat("sys", "click #1")]
        assert "".join(chunks) == "click #1\n"
        assert client.last_stats.truncated is True
    finally:
        await client.aclose()
        await srv.stop()

    remote_lookalike = OllamaClient(
        OllamaConfig(base_url="http://localhost.evil.example:11434", model="qwen3.5:9b")
    )
    try:
        assert await remote_lookalike.try_restart_ollama(wait_s=0.1) is False
    finally:
        await remote_lookalike.aclose()


@pytest.mark.asyncio
async def test_ollama_health_matches_quantized_tag_and_prefers_exact_vram() -> None:
    """Verify qwen3.5:9b matches qwen3.5:9b-q4_K_M and selects configured model over qwen3.5:0.8b in /api/ps."""

    class _CustomModelsServer(_MockOllamaServer):
        async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                req_line = (await reader.readline()).decode("utf-8", errors="replace")
                if not req_line:
                    return
                path = req_line.strip().split(" ")[1]
                while True:
                    hdr = await reader.readline()
                    if hdr in (b"\r\n", b"\n", b""):
                        break
                if path == "/api/tags":
                    resp = {"models": [{"name": "qwen3.5:0.8b"}, {"name": "qwen3.5:9b-q4_K_M"}]}
                    self._write_response(writer, 200, "application/json", json.dumps(resp).encode("utf-8"))
                elif path == "/api/ps":
                    # Sibling 0.8b is listed FIRST (partial spill), exact configured 9b is SECOND (100% VRAM)
                    resp = {
                        "models": [
                            {"name": "qwen3.5:0.8b", "size": 1_000_000_000, "size_vram": 500_000_000},
                            {
                                "name": "qwen3.5:9b-q4_K_M",
                                "size": 6_900_000_000,
                                "size_vram": 6_900_000_000,
                            },
                        ]
                    }
                    self._write_response(writer, 200, "application/json", json.dumps(resp).encode("utf-8"))
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

    server = _CustomModelsServer()
    base_url = await server.start()
    client = OllamaClient(OllamaConfig(base_url=base_url, model="qwen3.5:9b"))
    try:
        health = await client.health()
        assert health["reachable"] is True
        assert health["model_installed"] is True
        assert health["vram_fully_resident"] is True
        assert health["vram_bytes"] == 6_900_000_000
    finally:
        await client.aclose()
        await server.stop()


@pytest.mark.asyncio
async def test_ollama_stream_token_count_bool_rejected_and_null_accepted() -> None:
    import httpx

    from sightline.brain.ollama_client import OllamaError

    # 1. Explicit null eval_count on non-final chunk must be accepted cleanly
    client_ok = OllamaClient()
    frames_ok = (
        '{"message":{"content":"click #1\\n"},"eval_count":null,"done":false}\n'
        '{"message":{"content":""},"eval_count":5,"prompt_eval_count":12,"done":true}\n'
    )
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:11434",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, text=frames_ok)),
    ) as http:
        client_ok._client = http
        chunks = [d async for d in client_ok.stream_chat("sys", "usr")]
        assert "".join(chunks) == "click #1\n"
        assert client_ok.last_stats.eval_count == 5
        assert client_ok.last_stats.prompt_eval_count == 12

    # 2. Boolean eval_count (True is an int subclass in Python) must still be rejected
    client_bad = OllamaClient()
    frames_bad = '{"message":{"content":"hi"},"eval_count":true,"done":true}\n'
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:11434",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, text=frames_bad)),
    ) as http:
        client_bad._client = http
        with pytest.raises(OllamaError, match="Invalid Ollama token count"):
            _ = [d async for d in client_bad.stream_chat("sys", "usr")]


@pytest.mark.asyncio
async def test_ollama_client_rebuilds_when_base_url_changes_at_runtime() -> None:
    srv1 = _MockOllamaServer()
    srv2 = _MockOllamaServer()
    url1 = await srv1.start()
    url2 = await srv2.start()
    cfg = OllamaConfig(base_url=url1, model="qwen3.5:9b")
    client = OllamaClient(cfg)
    try:
        h1 = await client.health()
        assert h1["reachable"] is True
        first_http = client._client
        assert first_http is not None

        # Simulate user changing Ollama URL in SettingsDialog and saving
        cfg.base_url = url2
        h2 = await client.health()
        assert h2["reachable"] is True
        assert client._client is not first_http
        assert str(client._client.base_url).rstrip("/") == url2.rstrip("/")  # type: ignore[union-attr]
        await asyncio.sleep(0.02)
        assert first_http.is_closed
    finally:
        await client.aclose()
        await srv1.stop()
        await srv2.stop()

