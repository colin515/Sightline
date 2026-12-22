"""Stress & security tests for loopback OverlayIPCServer and OverlayIPCClient."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from sightline.overlay.protocol import OverlayIPCClient, OverlayIPCServer


@pytest.mark.asyncio
async def test_ipc_rejects_malformed_non_dict_bad_token_and_delivers_ripple() -> None:
    received: list[dict[str, Any]] = []
    server = OverlayIPCServer(on_message=received.append, auth_token="secret-token-123")
    port = await server.start()

    try:
        # Raw hostile client sends invalid UTF-8, invalid JSON, non-dict JSON, and wrong token
        _reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"\xff\xfe\n")
        writer.write(b"{not-valid-json\n")
        writer.write(b"[1, 2, 3]\n")
        writer.write((json.dumps({"token": "wrong", "type": "overlay.clear", "data": {}}) + "\n").encode())
        await writer.drain()
        await asyncio.sleep(0.05)
        assert received == []
        writer.close()
        await writer.wait_closed()

        # Legitimate client sends click_ripple cleanly
        client = OverlayIPCClient(port=port, auth_token="secret-token-123")
        assert await client.connect() is True
        await client.click_ripple(640, 360, "#38BDF8", 550)
        await asyncio.sleep(0.05)
        assert len(received) == 1
        assert received[0]["type"] == "overlay.draw"
        assert received[0]["data"]["kind"] == "ripple"
        assert received[0]["data"]["x"] == 640 and received[0]["data"]["y"] == 360
        await client.close()
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_ipc_mid_confirmation_server_disconnect_fails_safe_immediately() -> None:
    server = OverlayIPCServer(on_message=lambda _m: None, auth_token="tok-abc")
    port = await server.start()
    client = OverlayIPCClient(port=port, auth_token="tok-abc")
    assert await client.connect() is True

    t0 = time.monotonic()

    async def _kill_server_soon() -> None:
        await asyncio.sleep(0.08)
        await server.stop()

    killer = asyncio.create_task(_kill_server_soon())
    # Long 30s timeout MUST return False immediately when server disconnects (not block 30s!)
    approved = await client.request_confirmation("Delete?", "Delete file", "Destructive", timeout_s=30.0)
    elapsed = time.monotonic() - t0
    await killer
    await client.close()

    assert approved is False
    assert elapsed < 2.0
