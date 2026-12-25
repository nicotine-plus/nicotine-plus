# SPDX-FileCopyrightText: 2022-2026 Nicotine+ Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import time

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from queue import Empty, SimpleQueue
from threading import Thread
from typing import Any, TypeAlias

EVENT_NAMES = {
    # General
    "check-latest-version",
    "check-port-status",
    "confirm-quit",
    "enable-message-queue",
    "log-message",
    "queue-network-message",
    "quit",
    "schedule-quit",
    "set-connection-stats",
    "setup",
    "start",
    "thread-callback",

    # CLI
    "cli-command",
    "cli-completions",
    "cli-prompt-finished",

    # Plugins
    "plugin-action-disabled",
    "plugin-action-enabled",
    "plugin-loaded",
    "plugin-unloaded",

    # Users
    "admin-message",
    "change-password",
    "check-privileges",
    "connect-to-peer",
    "invalid-password",
    "invalid-username",
    "peer-address",
    "privileged-users",
    "server-disconnect",
    "server-login",
    "server-reconnect",
    "user-country",
    "user-login-required",
    "user-stats",
    "user-status",
    "watch-user",

    # Notification messages
    "show-notification",
    "show-chatroom-notification",
    "show-download-notification",
    "show-private-chat-notification",
    "show-search-notification",
    "show-upload-notification",

    # Buddy list
    "add-buddy",
    "buddy-note",
    "buddy-notify",
    "buddy-last-seen",
    "buddy-prioritized",
    "buddy-trusted",
    "remove-buddy",

    # Chatrooms
    "add-room-member",
    "add-room-operator",
    "clear-room-messages",
    "echo-room-message",
    "enable-room-invitations",
    "global-room-message",
    "join-room",
    "leave-room",
    "room-invitation-rejected",
    "room-members",
    "room-membership-granted",
    "room-membership-revoked",
    "room-operators",
    "room-operatorship-granted",
    "room-operatorship-revoked",
    "room-ticker-added",
    "room-ticker-removed",
    "room-tickers",
    "remove-room",
    "remove-room-member",
    "remove-room-operator",
    "room-completions",
    "room-list",
    "say-chat-room",
    "show-room",
    "user-joined-room",
    "user-left-room",

    # Interests
    "add-dislike",
    "add-interest",
    "global-recommendations",
    "item-recommendations",
    "item-similar-users",
    "recommendations",
    "remove-dislike",
    "remove-interest",
    "similar-users",

    # Network filter
    "ban-user",
    "ban-user-ip",
    "ignore-user",
    "ignore-user-ip",
    "unban-user",
    "unban-user-ip",
    "unignore-user",
    "unignore-user-ip",

    # Private chat
    "clear-private-messages",
    "echo-private-message",
    "message-user",
    "private-chat-completions",
    "private-chat-remove-user",
    "private-chat-show-user",

    # Search
    "add-search",
    "add-wish",
    "clear-wish-filters",
    "excluded-search-phrases",
    "file-search-request-distributed",
    "file-search-request-server",
    "file-search-response",
    "remove-search",
    "remove-wish",
    "rename-wish",
    "search-failed",
    "set-wishlist-interval",
    "show-search",
    "update-wish-filters",

    # Statistics
    "update-stat",

    # Shares
    "folder-contents-request",
    "shared-file-list-failed",
    "shared-file-list-progress",
    "shared-file-list-request",
    "shared-file-list-response",
    "shared-file-list-save-failed",
    "shared-file-list-saved",
    "shares-ready",
    "shares-scanning",
    "shares-unavailable",
    "user-browse-remove-user",
    "user-browse-show-user",

    # Transfers
    "abort-download",
    "abort-downloads",
    "abort-upload",
    "abort-uploads",
    "clear-download",
    "clear-downloads",
    "clear-upload",
    "clear-uploads",
    "download-file-error",
    "download-large-folder",
    "file-connection-closed",
    "file-download-init",
    "file-download-progress",
    "file-upload-init",
    "file-upload-progress",
    "folder-contents-response",
    "folder-contents-failed",
    "folder-download-finished",
    "peer-connection-closed",
    "peer-connection-error",
    "place-in-queue-request",
    "place-in-queue-response",
    "queue-upload",
    "transfer-request",
    "transfer-response",
    "update-download",
    "update-download-limits",
    "update-upload",
    "update-upload-limits",
    "upload-denied",
    "upload-failed",
    "upload-file-error",
    "uploads-shutdown-request",
    "uploads-shutdown-cancel",

    # User info
    "user-info-failed",
    "user-info-progress",
    "user-info-remove-user",
    "user-info-request",
    "user-info-response",
    "user-info-show-user",
    "user-interests",
}


ThreadEvent: TypeAlias = tuple[str, tuple[Any, ...], dict[str, Any]]


@dataclass(slots=True, eq=False)
class SchedulerEvent:
    event_id: int
    next_time: float | None
    delay: int | None = None
    repeat: bool = False
    callback: Callable | None = None
    callback_args: tuple = field(default_factory=tuple)


class StopEventPropagation(Exception):
    pass


class Events:
    __slots__ = ("_callbacks", "_thread_events", "_pending_scheduler_events", "_scheduler_events",
                 "_scheduler_event_id", "_scheduler_thread", "_is_active")

    SCHEDULER_MAX_IDLE = 0.2

    def __init__(self):

        self._callbacks = defaultdict(list)
        self._thread_events: SimpleQueue[ThreadEvent] = SimpleQueue()
        self._pending_scheduler_events: SimpleQueue[SchedulerEvent] = SimpleQueue()
        self._scheduler_events: dict[int, SchedulerEvent] = {}
        self._scheduler_event_id = 0
        self._scheduler_thread = None
        self._is_active = False

    def enable(self) -> None:

        if self._is_active:
            return

        self._is_active = True

        for event_name, callback in (
            ("quit", self._quit),
            ("start", self._start),
            ("thread-callback", self._thread_callback)
        ):
            self.connect(event_name, callback)

    def connect(self, event_name: str, function: Callable) -> None:

        if event_name not in EVENT_NAMES:
            raise ValueError(f"Unknown event {event_name}")

        if event_name == "quit":
            # Event and log modules register callbacks first, but need to quit last
            self._callbacks[event_name].insert(0, function)
            return

        self._callbacks[event_name].append(function)

    def disconnect(self, event_name: str, function: Callable) -> None:
        self._callbacks[event_name].remove(function)

    def emit(self, event_name: str, *args, **kwargs) -> None:

        for function in self._callbacks[event_name]:
            try:
                function(*args, **kwargs)

            except StopEventPropagation:
                break

            except Exception as error:
                from pynicotine import core
                module_name = function.__module__.split(".", 1)[0]

                if core.pluginhandler is None or not core.pluginhandler.is_plugin_loaded(module_name):
                    core.quit()
                    raise

                # Exception occurred in a plugin, log a message and continue
                core.pluginhandler.show_plugin_error(module_name, error)

    def emit_main_thread(self, event_name: str, *args, **kwargs) -> None:
        self._thread_events.put_nowait((event_name, args, kwargs))

    def invoke_main_thread(self, callback: Callable, *args, **kwargs) -> None:
        self.emit_main_thread("thread-callback", callback, *args, **kwargs)

    def schedule(self, delay: int, callback: Callable, callback_args=None, repeat: bool = False):

        if delay <= 0:
            return None

        self._scheduler_event_id += 1
        next_time = (time.monotonic() + delay)

        if callback_args is None:
            callback_args = ()

        self._pending_scheduler_events.put_nowait(
            SchedulerEvent(
                event_id=self._scheduler_event_id,
                next_time=next_time,
                delay=delay,
                repeat=repeat,
                callback=callback,
                callback_args=callback_args
            )
        )
        return self._scheduler_event_id

    def schedule_at(self, timestamp: float, callback: Callable, callback_args=None):
        delay = (timestamp - time.time())
        return self.schedule(delay, callback, callback_args, repeat=False)

    def cancel_scheduled(self, event_id: int) -> None:
        self._pending_scheduler_events.put_nowait(SchedulerEvent(event_id=event_id, next_time=None))

    def process_thread_events(self) -> bool:
        """Called by the main loop 10 times per second to emit thread events in
        the main thread.

        Return value indicates if the main loop should continue
        processing events.
        """

        event_list = []

        while True:
            try:
                event_list.append(self._thread_events.get_nowait())
            except Empty:
                break

        if not event_list:
            return self._is_active

        for event_name, args, kwargs in event_list:
            self.emit(event_name, *args, **kwargs)

        return True

    def _run_scheduler(self) -> None:

        while self._is_active:
            # Scheduled events additions/removals from other threads
            while True:
                try:
                    event = self._pending_scheduler_events.get_nowait()
                except Empty:
                    break

                if event.next_time is not None:
                    self._scheduler_events[event.event_id] = event
                    continue

                self._scheduler_events.pop(event.event_id, None)

            # No scheduled events
            if not self._scheduler_events:
                time.sleep(self.SCHEDULER_MAX_IDLE)
                continue

            # Retrieve upcoming event
            event = min(self._scheduler_events.values(), key=lambda event: event.next_time)
            event_time = event.next_time
            current_time = time.monotonic()
            sleep_time = (event_time - current_time)

            if sleep_time > 0:
                time.sleep(min(sleep_time, self.SCHEDULER_MAX_IDLE))
                continue

            self.invoke_main_thread(event.callback, *event.callback_args)

            if event.repeat:
                event.next_time = (event_time + event.delay)
                continue

            self._scheduler_events.pop(event.event_id, None)

    def _start(self) -> None:

        if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
            return

        self._scheduler_thread = Thread(target=self._run_scheduler, name="SchedulerThread")
        self._scheduler_thread.start()

    def _thread_callback(self, callback: Callable, *args, **kwargs) -> None:
        callback(*args, **kwargs)

    def _quit(self) -> None:

        # Ensure any remaining events are processed
        self.process_thread_events()

        self._is_active = False
        self._callbacks.clear()

        while True:
            try:
                self._pending_scheduler_events.get_nowait()
            except Empty:
                break

        self._scheduler_events.clear()


events = Events()
