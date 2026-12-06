"""Upstox Market Data Feed V3 client (asyncio, protobuf, full mode = LTPC + 5-level depth)."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Callable, Optional

import websockets
from google.protobuf import json_format

from . import auth
from .config import settings

try:  # protobuf decoder shipped with the official Upstox SDK
    from upstox_client.feeder.proto import MarketDataFeedV3_pb2 as pb
except Exception as e:  # noqa
    pb = None
    _PB_ERR = e

DIRECT_URL = "wss://api.upstox.com/v3/feed/market-data-feed"


class LiveFeed:
    def __init__(self, token: str, keys: list[str], on_message: Callable[[dict], None],
                 on_status: Callable[[str, str], None]) -> None:
        if pb is None:
            raise RuntimeError(f"Protobuf decoder missing - run: pip install upstox-python-sdk  ({_PB_ERR})")
        self.token = token
        self.keys = keys
        self.on_message = on_message
        self.on_status = on_status
        self._task: Optional[asyncio.Task] = None
        self._ws = None
        self._stop = False
        self.deep_key: Optional[str] = None
        self.msgs = 0

    def start(self) -> None:
        self._stop = False
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop = True
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass

    # -- subscription -----------------------------------------------------
    async def _send(self, method: str, keys: list[str], mode: Optional[str] = None) -> None:
        req = {"guid": uuid.uuid4().hex[:20], "method": method, "data": {"instrumentKeys": keys}}
        if mode:
            req["data"]["mode"] = mode
        await self._ws.send(json.dumps(req).encode("utf-8"))      # must be a BINARY frame

    async def set_deep(self, new_key: Optional[str]) -> None:
        """Upstox Plus: show 30 levels for the selected instrument, back to 5 for the previous one."""
        if not self._ws or new_key == self.deep_key:
            return
        try:
            if self.deep_key:
                await self._send("change_mode", [self.deep_key], "full")
            if new_key:
                await self._send("change_mode", [new_key], "full_d30")
            self.deep_key = new_key
        except Exception as e:  # noqa
            self.on_status("warn", f"deep-book switch failed: {e}")

    # -- main loop ----------------------------------------------------------
    async def _urls(self) -> list[str]:
        if settings.ws_url_override:
            return [settings.ws_url_override]
        urls = []
        try:
            u = await asyncio.get_running_loop().run_in_executor(None, auth.authorize_ws_url, self.token)
            if u:
                urls.append(u)
        except PermissionError:
            raise
        urls.append(DIRECT_URL)
        return urls

    async def _run(self) -> None:
        backoff = 2
        while not self._stop:
            try:
                urls = await self._urls()
            except PermissionError:
                self.on_status("auth", "Access token rejected (401). Login again or paste a fresh token.")
                return
            connected = False
            for url in urls:
                try:
                    headers = {"Authorization": f"Bearer {self.token}", "Accept": "*/*"}
                    async with websockets.connect(url, additional_headers=headers, max_size=None,
                                                  open_timeout=20, ping_interval=None) as ws:
                        self._ws = ws
                        connected = True
                        backoff = 2
                        self.on_status("connected", f"Connected to Upstox feed ({len(self.keys)} instruments)")
                        for i in range(0, len(self.keys), 150):
                            await self._send("sub", self.keys[i:i + 150], "full")
                            await asyncio.sleep(0.15)
                        self.deep_key = None
                        async for raw in ws:
                            if isinstance(raw, str):
                                continue
                            self.msgs += 1
                            try:
                                m = pb.FeedResponse.FromString(raw)
                                self.on_message(json_format.MessageToDict(m))
                            except Exception as e:  # noqa
                                self.on_status("warn", f"decode error: {e}")
                    break
                except asyncio.CancelledError:
                    raise
                except websockets.exceptions.InvalidStatus as e:
                    code = getattr(getattr(e, "response", None), "status_code", 0)
                    if code in (401, 403):
                        self.on_status("auth", f"Upstox rejected the token (HTTP {code}). Login again.")
                        return
                    self.on_status("warn", f"connect failed (HTTP {code}) for {url[:60]}...")
                except Exception as e:  # noqa
                    self.on_status("warn", f"feed error: {type(e).__name__}: {e}")
            self._ws = None
            if self._stop:
                return
            self.on_status("reconnecting", f"Feed disconnected - retrying in {backoff}s")
            await asyncio.sleep(backoff)
            backoff = min(30, backoff * 2)
