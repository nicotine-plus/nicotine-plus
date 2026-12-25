# SPDX-FileCopyrightText: 2020-2026 Nicotine+ Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import re
import time

from enum import StrEnum

import pynicotine
from pynicotine.config import config
from pynicotine.core import core
from pynicotine.events import StopEventPropagation, events
from pynicotine.logfacility import log
from pynicotine.slskmessages import (
    SERVER_USERNAME,
    GetPeerAddress,
    GetUserStatus,
    Login,
    MentionType,
    MessageAcked,
    MessageType,
    MessageUser,
    MessageUsers,
    SayChatroom,
    ServerDisconnect,
    UserStatus
)
from pynicotine.utils import (
    censor_text,
    find_whole_word,
    replace_text
)


class MessageTarget(StrEnum):
    BUDDIES = "buddies"
    DOWNLOADING = "downloading"


class PrivateChat:
    __slots__ = ("completions", "users", "_away_message_users", "_private_message_queue",
                 "_ctcp_query_times")

    def __init__(self):

        self.completions: set[str] = set()
        self.users: set[str] = set()
        self._away_message_users: set[str] = set()
        self._private_message_queue: dict[str, list[MessageUser]] = {}
        self._ctcp_query_times: dict[str, float] = {}

        for event_name, callback in (
            ("message-user", self._message_user),
            ("peer-address", self._get_peer_address),
            ("quit", self._quit),
            ("server-login", self._server_login),
            ("server-disconnect", self._server_disconnect),
            ("start", self._start),
            ("user-status", self._user_status)
        ):
            events.connect(event_name, callback)

    def _start(self) -> None:

        if not config.sections["privatechat"]["store"]:
            # Clear list of previously open chats if we don't want to restore them
            config.sections["privatechat"]["users"].clear()
            return

        for username in config.sections["privatechat"]["users"]:
            if isinstance(username, str) and username not in self.users:
                self.show_user(username, switch_page=False, remembered=True)

        self.update_completions()

    def _quit(self) -> None:
        self.remove_all_users(is_permanent=False)
        self.completions.clear()

    def _server_login(self, msg: Login) -> None:

        if not msg.success:
            return

        for username in self.users:
            core.users.watch_user(username, context="privatechat")  # Get notified of user status

    def _server_disconnect(self, _msg: ServerDisconnect) -> None:

        self._away_message_users.clear()
        self._private_message_queue.clear()
        self._ctcp_query_times.clear()

        self.update_completions()

    def show_user(self, username: str, switch_page: bool = True, remembered: bool = False) -> None:

        self.users.add(username)

        if username not in config.sections["privatechat"]["users"]:
            config.sections["privatechat"]["users"].insert(0, username)

        events.emit("private-chat-show-user", username, switch_page, remembered)
        core.users.watch_user(username, context="privatechat")

    def remove_user(self, username: str, is_permanent: bool = True) -> None:

        if is_permanent and username in config.sections["privatechat"]["users"]:
            config.sections["privatechat"]["users"].remove(username)

        self.users.remove(username)
        core.users.unwatch_user(username, context="privatechat")
        events.emit("private-chat-remove-user", username)

    def remove_all_users(self, is_permanent: bool = True) -> None:
        for username in self.users.copy():
            self.remove_user(username, is_permanent)

    def clear_private_messages(self, username: str) -> None:
        events.emit("clear-private-messages", username)

    def send_automatic_message(self, username: str, message: str) -> None:
        self.send_message(username, f"[Automatic Message] {message}")

    def echo_message(self, username: str, message: str, message_type: MessageType | str = MessageType.LOCAL) -> None:
        events.emit("echo-private-message", username, message, message_type)

    def send_message(self, username: str, message: str) -> None:

        if core.users.login_status == UserStatus.OFFLINE:
            return

        user_text = core.pluginhandler.outgoing_private_chat_event(username, message)
        if user_text is None:
            return

        username, message = user_text
        is_ctcp_query = message.startswith("\x01") and message.endswith("\x01")

        if config.sections["words"]["replacewords"] and not is_ctcp_query:
            message = replace_text(message, config.sections["words"]["autoreplaced"])

        # Server rejects messages containing newlines, filter them
        message = message.replace("\r", "").replace("\n", " ")

        core.send_message_to_server(MessageUser(username=username, message=message))
        core.pluginhandler.outgoing_private_chat_notification(username, message)

        events.emit("message-user", MessageUser(username=username, message=message, is_new_message=True))

    def send_message_users(self, target: MessageTarget, message: str) -> None:

        if not message:
            return

        match target:
            case MessageTarget.BUDDIES:
                users = set(core.buddies.users)

            case MessageTarget.DOWNLOADING:
                users = core.uploads.get_downloading_users()

        core.send_message_to_server(MessageUsers(usernames=list(users), message=message))

    def _private_message_queue_add(self, msg: MessageUser) -> None:
        """Queue a private message until we've received a user's IP address."""

        username = msg.username

        if username not in self._private_message_queue:
            self._private_message_queue[username] = [msg]
        else:
            self._private_message_queue[username].append(msg)

    def _process_server_message(self, message: str):

        first_paragraph, _sep, remaining_message = message.partition("\n")
        room_create_str = "Could not create room. Reason: "
        redirect_room_name = None
        translated_message = None

        if first_paragraph.startswith(room_create_str):
            reason = first_paragraph[len(room_create_str):]
            template = _("Could not create room. Reason: %s")

            if reason == "Room name empty.":
                redirect_room_name = ""
                translated_message = template % _("Room name empty.")
            else:
                for pattern, translated_str in (
                    (
                        r"Room name (.*?) contains leading or trailing spaces\.",
                        _("Room name %(room)s contains leading or trailing spaces.")
                    ),
                    (
                        r"Room name (.*?) contains invalid characters\.",
                        _("Room name %(room)s contains invalid characters.")
                    ),
                    (
                        r"Room name (.*?) contains multiple following spaces\.",
                        _("Room name %(room)s contains multiple following spaces.")
                    )
                ):
                    match = re.fullmatch(pattern, reason)
                    if match:
                        redirect_room_name = match.groups()[0]
                        translated_message = template % (translated_str % {"room": redirect_room_name})
                        break

                if translated_message is None:
                    pattern = r"Room name (.*?) longer than (\d+) characters\."
                    match = re.fullmatch(pattern, reason)
                    if match:
                        redirect_room_name, num_chars = match.groups()
                        translated_message = template % (
                            _("Room name %(name)s longer than %(chars)s characters.") % {
                                "name": redirect_room_name,
                                "chars": num_chars
                            }
                        )

        pattern = r"user (.*?) is not logged in\."
        match = re.fullmatch(pattern, first_paragraph)
        if match:
            username = match.groups()[0]
            events.emit("user-login-required", username)
            return None

        pattern = (r"user (.*?) hasn't enabled private room add. please message them and ask them to do so "
                   r"before trying to add them again\.")
        match = re.fullmatch(pattern, first_paragraph)
        if match:
            username = match.groups()[0]
            events.emit("room-invitation-rejected", username)
            return None

        if translated_message is None:
            for pattern, translated_str in (
                (
                    r"The room you are trying to enter \((.*?)\) is registered as private\.",
                    _("The room you are trying to enter (%(room)s) is registered as private.")
                ),
                (
                    r"The room you are trying to enter \((.*?)\) is moderated\. Please contact one of these "
                    r"moderators if you are interested in being added to the room's member list:",
                    _("The room you are trying to enter (%(room)s) is moderated. Please contact one of these "
                      "moderators if you are interested in being added to the room's member list:")
                ),
                (
                    r"Room \((.*?)\) is registered as public\.",
                    _("Room (%(room)s) is registered as public.")
                )
            ):
                match = re.fullmatch(pattern, first_paragraph)
                if match:
                    redirect_room_name = match.groups()[0]
                    translated_message = translated_str % {"room": redirect_room_name}
                    break

        if translated_message is None:
            for pattern, translated_str in (
                (
                    r"User (.*?) is now a member of room (.*?)",
                    _("User %(user)s is now a member of room %(room)s")
                ),
                (
                    r"User (.*?) is no longer a member of room (.*?)",
                    _("User %(user)s is no longer a member of room %(room)s")
                ),
                (
                    r"User (.*?) is now an operator of room (.*?)",
                    _("User %(user)s is now an operator of room %(room)s")
                ),
                (
                    r"User (.*?) is no longer an operator of room (.*?)",
                    _("User %(user)s is no longer an operator of room %(room)s")
                )
            ):
                match = re.fullmatch(pattern, first_paragraph)
                if match:
                    username, room_name = match.groups()
                    translated_message = translated_str % {
                        "user": username,
                        "room": room_name
                    }
                    break

        if translated_message is None:
            for pattern, translated_str in (
                (
                    r"User \[(.*?)\] was added as a member of room \[(.*?)\] by operator \[(.*?)\]",
                    _("User [%(user)s] was added as a member of room [%(room)s] by operator [%(operator)s]")
                ),
            ):
                match = re.fullmatch(pattern, first_paragraph)
                if match:
                    username, room_name, operator = match.groups()
                    translated_message = translated_str % {
                        "user": username,
                        "room": room_name,
                        "operator": operator
                    }
                    break

        if translated_message is not None:
            if remaining_message:
                translated_message += "\n" + remaining_message

            if redirect_room_name is not None:
                msg = SayChatroom(room_name=redirect_room_name, message=translated_message, username=SERVER_USERNAME)
                events.emit("say-chat-room", msg)
                return None

            return translated_message

        return message

    def _process_ctcp_query(self, username: str, query: str) -> None:

        if not config.sections["ctcp"]["enable"]:
            return

        request_time = time.monotonic()

        if username in self._ctcp_query_times and request_time < self._ctcp_query_times[username] + 1:
            # Ignoring request, because it's less than a second since the last
            # one by this user
            return

        self._ctcp_query_times[username] = request_time

        if query == "VERSION":
            reply = f"{query}: {pynicotine.__application_name__} {pynicotine.__version__}"
        else:
            reply = f"ERRMSG {query}: Unknown query, available CTCP keywords are VERSION"

        self.send_message(username, reply)

    def _get_peer_address(self, msg: GetPeerAddress) -> None:
        """Server code 3.

        Received a user's IP address, process any queued private
        messages and check if the IP is ignored
        """

        username = msg.username

        if username not in self._private_message_queue:
            return

        for queued_msg in self._private_message_queue[username][:]:
            self._private_message_queue[username].remove(queued_msg)
            queued_msg.username = username
            events.emit("message-user", queued_msg, queued_message=True)

    def _user_status(self, msg: GetUserStatus) -> None:
        """Server code 7."""

        if msg.username == core.users.login_username and msg.status != UserStatus.AWAY:
            # Reset list of users we've sent away messages to when the away session ends
            self._away_message_users.clear()

        if msg.status == UserStatus.OFFLINE:
            self._private_message_queue.pop(msg.username, None)

    def get_message_type(self, text: str, is_outgoing_message: bool) -> MessageType:

        if text.startswith("/me "):
            return MessageType.ACTION

        if is_outgoing_message:
            return MessageType.LOCAL

        return MessageType.REMOTE

    def get_mention_type(self, message: str) -> tuple[MentionType, str | None]:

        message_lower = message.lower()

        if core.users.login_username and find_whole_word(core.users.login_username.lower(), message_lower) > -1:
            return MentionType.SELF, core.users.login_username

        if not config.sections["words"]["watch_keywords"]:
            return MentionType.NONE, None

        for word in config.sections["words"]["keywords"]:
            word_lower = word.strip().lower()

            if not word_lower:
                continue

            if find_whole_word(word_lower, message_lower) > -1:
                return MentionType.KEYWORD, word

        return MentionType.NONE, None

    def _message_user(self, msg: MessageUser, queued_message: bool = False) -> None:
        """Server code 22."""

        is_outgoing_message = (msg.message_id is None)

        username = msg.username
        tag_username = (core.users.login_username if is_outgoing_message else username)
        message = msg.message
        timestamp = msg.timestamp if not msg.is_new_message else None

        if not is_outgoing_message:
            if not queued_message:
                log.add_chat(_("Private message from user '%(user)s': %(message)s"), {
                    "user": username,
                    "message": message
                })

                core.send_message_to_server(MessageAcked(msg.message_id))

            if username == SERVER_USERNAME:
                message = self._process_server_message(message)
                if message is None:
                    raise StopEventPropagation()
            else:
                # Check ignore status for all other users except "server"
                if core.network_filter.is_user_ignored(username):
                    raise StopEventPropagation()

                user_address = core.users.addresses.get(username)

                if user_address is not None:
                    if core.network_filter.is_user_ip_ignored(username):
                        raise StopEventPropagation()

                elif not queued_message:
                    # Ask for user's IP address and queue the private message until we receive the address
                    if username not in self._private_message_queue:
                        core.users.request_ip_address(username)

                    self._private_message_queue_add(msg)
                    raise StopEventPropagation()

            user_text = core.pluginhandler.incoming_private_chat_event(username, message)
            if user_text is None:
                raise StopEventPropagation()

            self.show_user(username, switch_page=False)

            _username, msg.message = user_text
            message = msg.message

        msg.message_type = self.get_message_type(message, is_outgoing_message)
        is_action_message = (msg.message_type == MessageType.ACTION)
        is_ctcp_query = message.startswith("\x01") and message.endswith("\x01")
        ctcp_query = ""

        if msg.message_type != MessageType.LOCAL:
            msg.mention_type, msg.mention_keyword = self.get_mention_type(message)

        if is_ctcp_query:
            ctcp_query = msg.message[1:-1].strip()
            msg.message = message = f"CTCP {ctcp_query}"

        elif is_action_message:
            msg.message = message = message.replace("/me ", "", 1)

        if not is_outgoing_message and config.sections["words"]["censorwords"]:
            msg.message = message = censor_text(message, censored_patterns=config.sections["words"]["censored"])

        if config.sections["logging"]["privatechat"] or username in config.sections["logging"]["private_chats"]:
            if is_action_message:
                formatted_message = f"* {tag_username} {message}"
            else:
                formatted_message = f"[{tag_username}] {message}"

            log.write_log_file(
                folder_path=log.private_chat_folder_path,
                basename=username, text=formatted_message, timestamp=timestamp
            )

        if is_outgoing_message:
            return

        core.pluginhandler.incoming_private_chat_notification(username, msg.message)

        if not msg.is_new_message:
            # Message was sent while offline, don't process CTCP queries or auto-reply
            return

        if ctcp_query:
            self._process_ctcp_query(username, ctcp_query)
            return

        autoreply = config.sections["server"]["autoreply"]

        if (autoreply and core.users.login_status == UserStatus.AWAY
                and username not in self._away_message_users):
            self.send_automatic_message(username, autoreply)
            self._away_message_users.add(username)

    def update_completions(self) -> None:

        self.completions.clear()
        self.completions.add(config.sections["server"]["login"])

        if config.sections["words"]["roomnames"]:
            self.completions.update(core.chatrooms.server_rooms)

        if config.sections["words"]["buddies"]:
            self.completions.update(core.buddies.users)

        if config.sections["words"]["commands"]:
            self.completions.update(core.pluginhandler.get_command_list("private_chat"))

        events.emit("private-chat-completions", self.completions.copy())
