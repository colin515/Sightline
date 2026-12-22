"""Native local Ollama async client tuned for qwen3.5:9b inside 8 GB VRAM."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from sightline.config import OllamaConfig

logger = logging.getLogger(__name__)


def find_ollama_binary() -> str | None:
    """Locate the local Ollama executable on Windows or POSIX PATH."""
    found = shutil.which("ollama")
    if found:
        return found
    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
            Path(os.environ.get("PROGRAMFILES", "")) / "Ollama" / "ollama.exe",
        ]
        for cand in candidates:
            if cand.exists():
                return str(cand)
    return None


@dataclass(slots=True)
class StreamStats:
    """Timing and token usage telemetry for the most recent Ollama streaming call."""

    first_token_ms: float = 0.0
    total_ms: float = 0.0
    eval_count: int = 0
    prompt_eval_count: int = 0
    thinking_chars: int = 0
    truncated: bool = False
    thinking_enabled: bool = False


class OllamaError(RuntimeError):
    """Raised when local Ollama returns an unrecoverable API or transport error."""


def is_local_endpoint(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
        return (parsed.scheme in {"http","https"} and parsed.host in {"localhost","127.0.0.1","::1"}
                and not parsed.userinfo and not parsed.query and not parsed.fragment)
    except (httpx.InvalidURL, ValueError):
        return False


class OllamaClient:
    """100% local Ollama client for `qwen3.5:9b` using native `/api/chat`, `/api/tags`, and `/api/ps`.

    Key engineering features:
    - Uses `trust_env=False` so corporate/system HTTP proxies never intercept 127.0.0.1.
    - Supports native `think: false` (fast single-step grounding) and `think: true` (recovery).
    - Handles Ollama's occasional Qwen XML tool-call parser glitch with an automatic clean retry.
    - Automatic mid-session crash recovery: if loopback Ollama goes down, attempts to relaunch
      `ollama serve` with the 8 GB VRAM environment variables and waits for `/api/tags`.
    - Exposes `/api/ps` VRAM residency checks (`size_vram` vs `size`) for RTX 3060 Ti 8 GB safety.
    - Provides non-blocking `warm_up()` called speculatively the moment push-to-talk begins.
    """

    def __init__(self, config: OllamaConfig | None = None, auto_restart: bool = True) -> None:
        self.config = config or OllamaConfig()
        self.auto_restart = auto_restart
        self.last_stats = StreamStats()
        self._client: httpx.AsyncClient | None = None
        self._client_base_url: str | None = None
        self._restart_lock: asyncio.Lock | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if not is_local_endpoint(self.config.base_url):
            raise OllamaError("Only a local Ollama endpoint is allowed")
        desired_base = self.config.base_url.rstrip("/")
        if (
            self._client is not None
            and not self._client.is_closed
            and self._client_base_url is not None
            and self._client_base_url != desired_base
        ):
            stale = self._client
            self._client = None
            self._client_base_url = None
            try:
                asyncio.get_running_loop().create_task(stale.aclose())
            except RuntimeError:
                pass
        if self._client is None or self._client.is_closed:
            timeout = httpx.Timeout(
                connect=self.config.connect_timeout_s,
                read=self.config.timeout_s,
                write=30.0,
                pool=10.0,
            )
            self._client = httpx.AsyncClient(
                base_url=desired_base,
                timeout=timeout,
                trust_env=False,
            )
            self._client_base_url = desired_base
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
            self._client_base_url = None

    async def try_restart_ollama(self, wait_s: float = 8.0) -> bool:
        """Attempt to restart local `ollama serve` with 8 GB VRAM env vars if Ollama crashed mid-session."""
        if not self.auto_restart:
            return False
        if not is_local_endpoint(self.config.base_url):
            return False
        if self._restart_lock is None:
            self._restart_lock = asyncio.Lock()

        async with self._restart_lock:
            client = self._get_client()
            # Re-check in case another concurrent task already restarted Ollama
            try:
                probe = await client.get("/api/tags", timeout=1.0)
                if probe.status_code == 200:
                    return True
            except httpx.HTTPError as exc:
                logger.debug("Ollama unavailable on probe: %s", exc)

            binary = find_ollama_binary()
            if not binary:
                return False

            env = os.environ.copy()
            if not env.get("OLLAMA_KV_CACHE_TYPE"):
                env["OLLAMA_KV_CACHE_TYPE"] = self.config.expected_kv_cache_type
            if not env.get("OLLAMA_NUM_PARALLEL"):
                env["OLLAMA_NUM_PARALLEL"] = str(self.config.expected_num_parallel)
            if not env.get("OLLAMA_MAX_LOADED_MODELS"):
                env["OLLAMA_MAX_LOADED_MODELS"] = str(self.config.expected_max_loaded_models)

            try:
                creation_flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
                subprocess.Popen(
                    [binary, "serve"],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creation_flags,
                )
            except OSError as exc:
                logger.warning("Failed to relaunch Ollama automatically: %s", exc)
                return False

            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline:
                try:
                    resp = await client.get("/api/tags", timeout=1.5)
                    if resp.status_code == 200:
                        logger.info("Recovered local Ollama service automatically.")
                        return True
                except httpx.HTTPError as exc:
                    logger.debug("Waiting for Ollama: %s", exc)
                await asyncio.sleep(0.4)
            return False

    async def warm_up(self) -> bool:
        """Speculatively load `qwen3.5:9b` into VRAM while user is speaking (zero token generation)."""
        payload = {
            "model": self.config.model,
            "messages": [],
            "keep_alive": self.config.keep_alive,
            "stream": False,
        }
        try:
            resp = await self._get_client().post("/api/chat", json=payload, timeout=15.0)
            return resp.status_code == 200
        except Exception as exc:
            logger.debug("Speculative Ollama warm-up skipped: %s", exc)
            return False

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        image_jpeg: bytes | None = None,
        enable_thinking: bool = False,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        """Stream response text deltas from Ollama `/api/chat` with `think` control and crash recovery."""
        client = self._get_client()
        user_msg: dict[str, Any] = {"role": "user", "content": user_prompt}
        if image_jpeg:
            user_msg["images"] = [base64.b64encode(image_jpeg).decode("ascii")]

        temp = (
            temperature
            if temperature is not None
            else (self.config.recovery_temperature if enable_thinking else self.config.temperature)
        )
        payload: dict[str, Any] = {
            "model": self.config.model,
            "stream": True,
            "think": enable_thinking,
            "keep_alive": self.config.keep_alive,
            "messages": [
                {"role": "system", "content": system_prompt},
                user_msg,
            ],
            "options": {
                "temperature": temp,
                "num_ctx": self.config.num_ctx,
                "num_predict": self.config.num_predict,
            },
        }

        stats = StreamStats(thinking_enabled=enable_thinking)
        self.last_stats = stats
        t0 = time.perf_counter()

        # Retry once on transient XML parser glitch or Ollama mid-session crash if no tokens yielded
        for attempt in range(2):
            yielded_any = False
            try:
                async with client.stream("POST", "/api/chat", json=payload) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode("utf-8", errors="replace")[:400]
                        if (
                            attempt == 0
                            and not yielded_any
                            and ("xml" in body.lower() or "tool call" in body.lower())
                        ):
                            logger.warning("Retrying Ollama call after XML parser glitch: %s", body)
                            continue
                        raise OllamaError(f"Ollama HTTP {resp.status_code}: {body}")

                    async for raw_line in resp.aiter_lines():
                        if not raw_line.strip():
                            continue
                        try:
                            chunk = json.loads(raw_line)
                        except json.JSONDecodeError as exc:
                            raise OllamaError("Invalid Ollama JSON frame") from exc
                        if not isinstance(chunk, dict) or not isinstance(chunk.get("done", False), bool):
                            raise OllamaError("Invalid Ollama frame")
                        message = chunk.get("message", {})
                        if not isinstance(message, dict) or any(
                            not isinstance(message.get(k, ""), str) for k in ("content", "thinking")
                        ):
                            raise OllamaError("Invalid Ollama message")
                        for key in ("eval_count", "prompt_eval_count"):
                            val = chunk.get(key)
                            if val is not None and (isinstance(val, bool) or not isinstance(val, int)):
                                raise OllamaError("Invalid Ollama token count")

                        if chunk.get("error"):
                            err = str(chunk["error"])
                            if (
                                attempt == 0
                                and not yielded_any
                                and ("xml" in err.lower() or "tool call" in err.lower())
                            ):
                                logger.warning("Retrying after stream XML error: %s", err)
                                break
                            raise OllamaError(f"Ollama error: {err}")

                        msg = chunk.get("message") or {}
                        think_delta = msg.get("thinking") or ""
                        if think_delta:
                            stats.thinking_chars += len(think_delta)
                        delta = msg.get("content") or ""
                        if delta:
                            if not yielded_any:
                                stats.first_token_ms = (time.perf_counter() - t0) * 1000.0
                                yielded_any = True
                            yield delta

                        if chunk.get("done"):
                            stats.total_ms = (time.perf_counter() - t0) * 1000.0
                            stats.eval_count = int(chunk.get("eval_count") or 0)
                            stats.prompt_eval_count = int(chunk.get("prompt_eval_count") or 0)
                            stats.truncated = chunk.get("done_reason") == "length"
                            return
                    else:
                        # Stream ended without an explicit `done: true` frame — treat trailing buffer as truncated.
                        stats.total_ms = (time.perf_counter() - t0) * 1000.0
                        stats.truncated = True
                        return
            except OllamaError:
                stats.truncated = True
                stats.total_ms = (time.perf_counter() - t0) * 1000
                raise
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                if attempt == 0 and not yielded_any and await self.try_restart_ollama():
                    continue
                stats.total_ms = (time.perf_counter() - t0) * 1000.0
                raise OllamaError(
                    f"Cannot reach local Ollama at {self.config.base_url}: {exc}"
                ) from exc
            except httpx.HTTPError as exc:
                stats.total_ms = (time.perf_counter()-t0)*1000
                stats.truncated = yielded_any
                if attempt == 0 and not yielded_any:
                    logger.warning("Transient Ollama HTTP error, retrying once: %s", exc)
                    continue
                raise OllamaError(
                    f"Cannot reach local Ollama at {self.config.base_url}: {exc}"
                ) from exc

    async def health(self) -> dict[str, Any]:
        """Inspect Ollama reachability, installed models, VRAM residency (`/api/ps`), and env vars."""
        info: dict[str, Any] = {
            "reachable": False,
            "base_url": self.config.base_url,
            "configured_model": self.config.model,
            "model_installed": False,
            "installed_models": [],
            "loaded_models": [],
            "vram_fully_resident": None,
            "vram_bytes": 0,
            "total_bytes": 0,
            "env": {
                "OLLAMA_KV_CACHE_TYPE": os.environ.get("OLLAMA_KV_CACHE_TYPE", ""),
                "OLLAMA_NUM_PARALLEL": os.environ.get("OLLAMA_NUM_PARALLEL", ""),
                "OLLAMA_MAX_LOADED_MODELS": os.environ.get("OLLAMA_MAX_LOADED_MODELS", ""),
            },
        }
        try:
            client = self._get_client()
            tags_resp = await client.get("/api/tags", timeout=5.0)
            if tags_resp.status_code != 200:
                return info
            info["reachable"] = True
            tags_data = tags_resp.json()
            models = [m.get("name", "") for m in tags_data.get("models", []) if m.get("name")]
            info["installed_models"] = models
            target = self.config.model.lower().strip()

            def _matches_configured(name: str) -> bool:
                low = name.lower().strip()
                if low == target:
                    return True
                if ":" in target:
                    return low.startswith(target + "-") or low.startswith(target + ":")
                return low.split(":")[0] == target

            info["model_installed"] = any(_matches_configured(m) for m in models)

            ps_resp = await client.get("/api/ps", timeout=5.0)
            if ps_resp.status_code == 200:
                ps_models = ps_resp.json().get("models", [])
                info["loaded_models"] = [
                    {
                        "name": m.get("name", ""),
                        "size": int(m.get("size") or 0),
                        "size_vram": int(m.get("size_vram") or 0),
                    }
                    for m in ps_models
                ]
                matches = [m for m in info["loaded_models"] if _matches_configured(m["name"])]
                matched = min(matches, key=lambda m: m["name"].lower() != target, default=None)
                if matched is not None:
                    info["total_bytes"] = matched["size"]
                    info["vram_bytes"] = matched["size_vram"]
                    if matched["size"] > 0:
                        info["vram_fully_resident"] = matched["size_vram"] >= int(
                            matched["size"] * 0.98
                        )
        except Exception as exc:
            info["error"] = str(exc)
        return info
