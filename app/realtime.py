from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from typing import Any, AsyncGenerator


class RealtimeBroker:
    """
    Thread-safe Server-Sent Events (SSE) pub/sub broker.
    Allows synchronous agent/TMS workers and async background loops to push live events
    to all connected Ops Console clients in real time.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[str]] = []

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=200)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = json.dumps({"type": event_type, "ts": time.time(), **payload}, default=str)
        with self._lock:
            dead: list[queue.Queue[str]] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except Exception:
                        dead.append(q)
            for d in dead:
                if d in self._subscribers:
                    self._subscribers.remove(d)

    async def event_generator(self) -> AsyncGenerator[str, None]:
        q = self.subscribe()
        try:
            yield f"event: connected\ndata: {json.dumps({'ok': True})}\n\n"
            while True:
                try:
                    msg = await asyncio.to_thread(q.get, True, 12.0)
                    yield f"event: update\ndata: {msg}\n\n"
                except queue.Empty:
                    yield f"event: ping\ndata: {json.dumps({'ts': time.time()})}\n\n"
        finally:
            self.unsubscribe(q)


BROKER = RealtimeBroker()
