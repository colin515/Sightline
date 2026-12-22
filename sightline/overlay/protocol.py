"""Low-latency localhost asyncio JSON IPC protocol between Brain and PySide6 Overlay."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sightline.models import OverlayState, Rect

logger = logging.getLogger(__name__)

MessageHandler = Callable[[dict[str, Any]], Awaitable[None] | None]


MAX_IPC_LINE_BYTES = 256 * 1024


class OverlayIPCServer:
    """Loopback-only TCP JSON-lines server hosted by the Overlay process."""

    def __init__(
        self,
        on_message: MessageHandler,
        host: str = "127.0.0.1",
        port: int = 0,
        auth_token: str | None = None,
    ) -> None:
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise ValueError("OverlayIPCServer must bind to loopback only")
        self.host = host
        self.port = port
        self.auth_token = auth_token or secrets.token_hex(16)
        self._on_message = on_message
        self._server: asyncio.AbstractServer | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._all_writers: set[asyncio.StreamWriter] = set()
        self.bound_port: int = port

    async def start(self) -> int:
        self._server = await asyncio.start_server(
            self._handle_client, self.host, self.port, limit=MAX_IPC_LINE_BYTES
        )
        sockets = self._server.sockets
        if sockets:
            self.bound_port = int(sockets[0].getsockname()[1])
        return self.bound_port

    async def stop(self) -> None:
        for w in list(self._all_writers | self._writers):
            try:
                w.close()
                await w.wait_closed()
            except Exception:
                logging.getLogger(__name__).debug("IPC transport cleanup failed", exc_info=True)
        self._writers.clear()
        self._all_writers.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def broadcast(self, message: dict[str, Any]) -> None:
        raw = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        dead: list[asyncio.StreamWriter] = []
        for writer in list(self._writers):
            try:
                writer.write(raw)
                await writer.drain()
            except Exception:
                dead.append(writer)
        for w in dead:
            self._writers.discard(w)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._all_writers.add(writer)
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                try:
                    payload = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(payload, dict):
                    continue
                tok = payload.get("token")
                if not isinstance(tok, str) or not secrets.compare_digest(tok, self.auth_token):
                    logger.warning("Rejected overlay IPC message with invalid token")
                    if payload.get("type") == "ipc.hello":
                        writer.write(b'{"type":"ipc.auth_error"}\n')
                        await writer.drain()
                    continue
                self._writers.add(writer)
                if payload.get("type") == "ipc.hello":
                    writer.write(b'{"type":"ipc.hello_ack"}\n')
                    await writer.drain()
                    continue
                res = self._on_message(payload)
                if asyncio.iscoroutine(res):
                    await res
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Overlay IPC client disconnected", exc_info=True)
        finally:
            self._writers.discard(writer)
            self._all_writers.discard(writer)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                logging.getLogger(__name__).debug("IPC transport cleanup failed", exc_info=True)


class OverlayIPCClient:
    """Async OverlayBridge implementation communicating with OverlayIPCServer over loopback TCP."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 47821,
        auth_token: str = "",
        on_stop: Callable[[str], None] | None = None,
        on_mode_change: Callable[[str], None] | None = None,
    ) -> None:
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise ValueError("OverlayIPCClient must connect to loopback only")
        self.host = host
        self.port = port
        self.auth_token = auth_token
        self._on_stop = on_stop
        self._on_mode_change = on_mode_change
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._pending_confirms: dict[str, asyncio.Future[bool]] = {}

    @property
    def is_connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def connect(self, timeout: float = 3.0) -> bool:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port, limit=MAX_IPC_LINE_BYTES),
                timeout=timeout,
            )
            hello = {"token": self.auth_token, "type": "ipc.hello", "data": {}}
            writer.write((json.dumps(hello, ensure_ascii=False) + "\n").encode("utf-8"))
            await asyncio.wait_for(writer.drain(), timeout=timeout)
            ack_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
            ack = json.loads(ack_line.decode("utf-8")) if ack_line else {}
            if not isinstance(ack, dict) or ack.get("type") != "ipc.hello_ack":
                logger.warning("Overlay IPC authentication handshake rejected (%s:%s)", self.host, self.port)
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
                return False
            self._reader = reader
            self._writer = writer
            self._read_task = asyncio.create_task(self._read_loop())
            return True
        except Exception as exc:
            logger.warning("Overlay IPC connect failed (%s:%s): %s", self.host, self.port, exc)
            return False

    def _fail_pending_confirms(self) -> None:
        for fut in self._pending_confirms.values():
            if not fut.done():
                fut.set_result(False)
        self._pending_confirms.clear()

    async def close(self) -> None:
        if self._read_task is not None:
            self._read_task.cancel()
            try:
                await self._read_task
            except asyncio.CancelledError:
                pass
            self._read_task = None
        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                logging.getLogger(__name__).debug("IPC transport cleanup failed", exc_info=True)
            self._writer = None
        self._fail_pending_confirms()

    async def _send(self, msg_type: str, data: dict[str, Any]) -> bool:
        if self._writer is None or self._writer.is_closing():
            return False
        frame = {"token": self.auth_token, "type": msg_type, "data": data}
        try:
            self._writer.write((json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8"))
            await self._writer.drain()
            return True
        except (ConnectionError, OSError) as exc:
            logger.warning("Overlay IPC send failed (%s): %s", msg_type, exc)
            writer = self._writer
            self._writer = None
            try:
                writer.close()
            except Exception:
                logging.getLogger(__name__).debug("IPC transport cleanup failed", exc_info=True)
            self._fail_pending_confirms()
            return False

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while True:
                line = await self._reader.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = msg.get("type")
                data = msg.get("data") or {}
                if mtype == "confirm.response":
                    req_id = str(data.get("request_id", ""))
                    fut = self._pending_confirms.pop(req_id, None)
                    if fut is not None and not fut.done():
                        fut.set_result(bool(data.get("approved", False)))
                elif mtype == "control.stop" and self._on_stop:
                    self._on_stop(str(data.get("reason", "overlay_stop")))
                elif mtype == "control.mode" and self._on_mode_change:
                    self._on_mode_change(str(data.get("mode", "guide")))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Overlay IPC read loop ended", exc_info=True)
        finally:
            writer = self._writer
            self._writer = None
            if writer is not None and not writer.is_closing():
                try:
                    writer.close()
                except Exception:
                    logging.getLogger(__name__).debug("IPC transport cleanup failed", exc_info=True)
            # Fail-safe: immediately deny any in-flight confirmation if overlay disconnects
            self._fail_pending_confirms()

    async def set_status(self, state: OverlayState, mode: str, text: str = "") -> None:
        await self._send("overlay.status", {"state": state.value, "mode": mode, "text": text})

    async def draw_box(
        self,
        rect: Rect,
        label: str = "",
        color: str = "#38BDF8",
        duration_ms: int = 6000,
        item_id: str | None = None,
    ) -> None:
        await self._send(
            "overlay.draw",
            {
                "id": item_id or uuid.uuid4().hex[:8],
                "kind": "box",
                "rect": rect.to_dict(),
                "text": label,
                "color": color,
                "duration_ms": duration_ms,
            },
        )

    async def draw_arrow(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        label: str = "",
        color: str = "#38BDF8",
        duration_ms: int = 6000,
        item_id: str | None = None,
    ) -> None:
        await self._send(
            "overlay.draw",
            {
                "id": item_id or uuid.uuid4().hex[:8],
                "kind": "arrow",
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "text": label,
                "color": color,
                "duration_ms": duration_ms,
            },
        )

    async def highlight(
        self,
        rect: Rect,
        note: str = "",
        duration_ms: int = 6000,
        item_id: str | None = None,
    ) -> None:
        await self._send(
            "overlay.draw",
            {
                "id": item_id or uuid.uuid4().hex[:8],
                "kind": "highlight",
                "rect": rect.to_dict(),
                "text": note,
                "color": "#38BDF8",
                "duration_ms": duration_ms,
            },
        )

    async def callout(
        self,
        x: int,
        y: int,
        text: str,
        duration_ms: int = 6000,
        target_rect: Rect | None = None,
        item_id: str | None = None,
    ) -> None:
        await self._send(
            "overlay.draw",
            {
                "id": item_id or uuid.uuid4().hex[:8],
                "kind": "callout",
                "x": x,
                "y": y,
                "text": text,
                "target_rect": target_rect.to_dict() if target_rect else None,
                "color": "#38BDF8",
                "duration_ms": duration_ms,
            },
        )

    async def clear_overlays(self) -> None:
        await self._send("overlay.clear", {})

    async def click_ripple(
        self,
        x: int,
        y: int,
        color: str = "#38BDF8",
        duration_ms: int = 550,
    ) -> None:
        await self._send(
            "overlay.draw",
            {
                "id": f"rip-{uuid.uuid4().hex[:8]}",
                "kind": "ripple",
                "x": x,
                "y": y,
                "color": color,
                "duration_ms": duration_ms,
            },
        )

    async def request_confirmation(
        self,
        title: str,
        action_summary: str,
        reason: str,
        timeout_s: float = 45.0,
    ) -> bool:
        if not self.is_connected:
            return False
        req_id = uuid.uuid4().hex[:10]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._pending_confirms[req_id] = fut
        sent = await self._send(
            "overlay.confirm",
            {
                "request_id": req_id,
                "title": title,
                "action_summary": action_summary,
                "reason": reason,
                "timeout_s": timeout_s,
            },
        )
        if not sent:
            self._pending_confirms.pop(req_id, None)
            return False
        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except TimeoutError:
            self._pending_confirms.pop(req_id, None)
            await self._send("overlay.confirm_cancel", {"request_id": req_id, "reason": "Timed out"})
            return False
        except asyncio.CancelledError:
            self._pending_confirms.pop(req_id, None)
            if self._writer is not None and not self._writer.is_closing():
                frame = {
                    "token": self.auth_token,
                    "type": "overlay.confirm_cancel",
                    "data": {"request_id": req_id, "reason": "Cancelled"},
                }
                try:
                    self._writer.write(
                        (json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8")
                    )
                except Exception:
                    logger.debug("Failed to enqueue overlay.confirm_cancel on cancel", exc_info=True)
            raise
