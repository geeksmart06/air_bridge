"""Desktop notifications. Never let a notification problem reach the chat."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, app_name: str = "AirBridge") -> None:
        self.app_name = app_name
        self._impl: Any = None
        self._broken = False
        self._tasks: set[asyncio.Task[None]] = set()

    def notify(self, title: str, message: str) -> None:
        if self._broken:
            return
        t = asyncio.ensure_future(self._send(title, message[:140]))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _send(self, title: str, message: str) -> None:
        try:
            if self._impl is None:
                from desktop_notifier import DesktopNotifier

                self._impl = DesktopNotifier(app_name=self.app_name)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._impl.send(title=title, message=message), 5)
        except Exception as e:  # unsigned script, no notification centre, denied, ...
            log.info("notifications unavailable: %s", e)
            self._broken = True
