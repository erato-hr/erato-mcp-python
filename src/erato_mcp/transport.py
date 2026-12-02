"""Background batched HTTP transport for analytics envelopes."""

from __future__ import annotations

import atexit
import logging
import queue
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from erato_mcp.events import Envelope, ToolCallEvent

logger = logging.getLogger("erato_mcp.transport")


def parse_dsn(dsn: str) -> tuple[str, str]:
    """
    Parse ``https://<public_key>@<tenant>.expert.erato.hr/api/mcp-analytics``.

    Production hosts follow ``<tenant>.expert.erato.hr``; any host (including
    local ``lvh.me`` with a custom port) is accepted. Legacy DSNs that end with
    an extra path segment (old project slug) are accepted; the trailing segment
    is ignored.

    Returns ``(public_key, envelope_url)``.
    """
    parsed = urlparse(dsn)
    if not parsed.scheme or not parsed.hostname:
        raise ValueError("Invalid DSN: missing scheme or host")
    public_key = parsed.username or ""
    if not public_key:
        raise ValueError("Invalid DSN: missing public key")
    path = (parsed.path or "").rstrip("/")
    parts = [p for p in path.split("/") if p]
    # Expected: /api/mcp-analytics  (optional legacy trailing segment ignored)
    if len(parts) < 2 or parts[0] != "api" or parts[1] != "mcp-analytics":
        raise ValueError("Invalid DSN: path must include /api/mcp-analytics")
    netloc = parsed.hostname
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    base = f"{parsed.scheme}://{netloc}"
    envelope_url = f"{base}/api/mcp-analytics/envelope"
    return public_key, envelope_url


class Transport:
    """Queue events and POST envelopes from a daemon worker thread."""

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        queue_size: int = 100,
        flush_interval_ms: int = 1000,
        max_batch: int = 50,
        timeout_s: float = 5.0,
        server_info: dict[str, Any] | None = None,
        http_client: httpx.Client | None = None,
        debug: bool = False,
    ) -> None:
        self._endpoint = endpoint
        self._api_key = api_key
        self._flush_interval = flush_interval_ms / 1000.0
        self._max_batch = max_batch
        self._timeout = timeout_s
        self._server_info = server_info or {}
        self._queue: queue.Queue[ToolCallEvent | None] = queue.Queue(maxsize=queue_size)
        self._client = http_client or httpx.Client(timeout=timeout_s)
        self._owns_client = http_client is None
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="erato-mcp-transport", daemon=True
        )
        self._dropped = 0
        self._started = False
        self._debug = debug

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._thread.start()
        atexit.register(self.shutdown)

    def capture(self, event: ToolCallEvent) -> None:
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self._dropped += 1
            logger.debug("erato_mcp transport queue full; dropped event")

    @property
    def dropped(self) -> int:
        return self._dropped

    def flush(self, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while not self._queue.empty() and time.monotonic() < deadline:
            time.sleep(0.05)
        self._flush_batch(self._drain(force_all=True))

    def shutdown(self) -> None:
        if not self._started:
            return
        self._stop.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=3.0)
        self.flush(timeout=1.0)
        if self._owns_client:
            self._client.close()
        self._started = False

    def _drain(self, force_all: bool = False) -> list[ToolCallEvent]:
        batch: list[ToolCallEvent] = []
        while len(batch) < self._max_batch:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is None:
                continue
            batch.append(item)
            if not force_all and len(batch) >= self._max_batch:
                break
        return batch

    def _run(self) -> None:
        while not self._stop.is_set():
            batch: list[ToolCallEvent] = []
            try:
                item = self._queue.get(timeout=self._flush_interval)
                if item is None:
                    break
                batch.append(item)
            except queue.Empty:
                pass
            batch.extend(self._drain())
            if batch:
                self._flush_batch(batch)

    def _flush_batch(self, events: list[ToolCallEvent]) -> None:
        if not events:
            return
        envelope = Envelope(events=events, server=dict(self._server_info))
        try:
            response = self._client.post(
                self._endpoint,
                json=envelope.to_dict(),
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
            )
            if response.status_code >= 400:
                log_fn = logger.warning if self._debug else logger.debug
                log_fn(
                    "erato_mcp ingest failed status=%s body=%s",
                    response.status_code,
                    response.text[:200],
                )
            elif self._debug:
                logger.info(
                    "erato_mcp ingest successful: %d events (status=%s)",
                    len(events),
                    response.status_code,
                )
        except Exception as exc:
            log_fn = logger.warning if self._debug else logger.debug
            log_fn("erato_mcp ingest request failed: %s", exc, exc_info=self._debug)


class NoOpTransport(Transport):
    """Transport that discards events (SDK disabled)."""

    def __init__(self) -> None:
        # Skip parent init networking
        self._queue = queue.Queue(maxsize=1)
        self._dropped = 0
        self._started = False
        self._server_info: dict[str, Any] = {}

    def start(self) -> None:
        self._started = True

    def capture(self, event: ToolCallEvent) -> None:
        return

    def flush(self, timeout: float = 2.0) -> None:
        return

    def shutdown(self) -> None:
        self._started = False
