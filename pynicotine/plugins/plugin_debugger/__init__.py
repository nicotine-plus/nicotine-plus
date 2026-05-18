# SPDX-FileCopyrightText: 2020-2026 Nicotine+ Contributors
# SPDX-FileCopyrightText: 2009 quinox <quinox@users.sf.net>
# SPDX-License-Identifier: GPL-3.0-or-later

from inspect import currentframe

from pynicotine.pluginsystem import BasePlugin


class Plugin(BasePlugin):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.settings = {
            "log": False
        }
        self.metasettings = {
            "log": {
                "description": "Log plugin events and notifications",
                "type": "bool"
            }
        }
        self.actions = {
            "start_debug_logging": {
                "label": "Start Debug Logging",
                "callback": self._start_debug_logging
            },
            "stop_debug_logging": {
                "label": "Stop Debug Logging",
                "callback": self._stop_debug_logging
            }
        }

        # These are too noisy, don't enable them by default
        verbose_events = {"public_room_message_notification", "distrib_search_notification"}

        for function_name in Plugin.__dict__:
            if function_name.startswith("_"):
                continue

            self.settings[function_name] = (function_name not in verbose_events)
            self.metasettings[function_name] = {
                "description": f"{function_name}()",
                "group": "Logged Events" if function_name.endswith("_event") else "Logged Notifications",
                "type": "bool"
            }

        self.log("__init__()")

    def _start_debug_logging(self):
        self.settings["log"] = True
        self._update_action_state()

    def _stop_debug_logging(self):
        self.settings["log"] = False
        self._update_action_state()

    def _update_action_state(self):

        if self.settings["log"]:
            self.disable_action("start_debug_logging")
            self.enable_action("stop_debug_logging")

            self.log("Enabled plugin debug logging")
            return

        self.enable_action("start_debug_logging")
        self.disable_action("stop_debug_logging")

        self.log("Disabled plugin debug logging")

    def _trigger_log(self, parameter_arguments=""):

        if not self.settings["log"]:
            return

        function_name = currentframe().f_back.f_code.co_name

        if not self.settings[function_name]:
            return

        self.log(f"{function_name}({parameter_arguments})")

    def init(self):
        self._trigger_log()

    def disable(self):
        self._trigger_log()

    def loaded_notification(self):
        self._update_action_state()
        self._trigger_log()

    def unloaded_notification(self):
        self._trigger_log()

    def settings_changed_notification(self):
        self._update_action_state()
        self._trigger_log()

    def shutdown_notification(self):
        self._trigger_log()

    def public_room_message_notification(self, room, user, message):
        self._trigger_log(f"room={room}, user={user}, message={message}")

    def search_request_notification(self, search_term, user, token):
        self._trigger_log(f"search_term={search_term}, user={user}, token={token}")

    def distrib_search_notification(self, search_term, user, token):
        self._trigger_log(f"search_term={search_term}, user={user}, token={token}")

    def incoming_private_chat_event(self, user, message):
        self._trigger_log(f"user={user}, message={message}")

    def incoming_private_chat_notification(self, user, message):
        self._trigger_log(f"user={user}, message={message}")

    def incoming_public_chat_event(self, room, user, message):
        self._trigger_log(f"room={room}, user={user}, message={message}")

    def incoming_public_chat_notification(self, room, user, message):
        self._trigger_log(f"room={room}, user={user}, message={message}")

    def outgoing_private_chat_event(self, user, message):
        self._trigger_log(f"user={user}, message={message}")

    def outgoing_private_chat_notification(self, user, message):
        self._trigger_log(f"user={user}, message={message}")

    def outgoing_public_chat_event(self, room, message):
        self._trigger_log(f"room={room}, message={message}")

    def outgoing_public_chat_notification(self, room, message):
        self._trigger_log(f"room={room}, message={message}")

    def outgoing_global_search_event(self, search_term):
        self._trigger_log(f"search_term={search_term}")

    def outgoing_room_search_event(self, room, search_term):
        self._trigger_log(f"room={room}, search_term={search_term}")

    def outgoing_buddy_search_event(self, search_term):
        self._trigger_log(f"search_term={search_term}")

    def outgoing_user_search_event(self, users, search_term):
        self._trigger_log(f"users={users}, search_term={search_term}")

    def user_resolve_notification(self, user, ip_address, port, country_code):
        self._trigger_log(f"user={user}, ip_address={ip_address}, port={port}, country_code={country_code}")

    def server_connect_notification(self):
        self._trigger_log()

    def server_disconnect_notification(self, is_manual):
        self._trigger_log(f"is_manual={is_manual}")

    def join_chatroom_notification(self, room):
        self._trigger_log(f"room={room}")

    def leave_chatroom_notification(self, room):
        self._trigger_log(f"room={room}")

    def user_join_chatroom_notification(self, room, user):
        self._trigger_log(f"room={room}, user={user}")

    def user_leave_chatroom_notification(self, room, user):
        self._trigger_log(f"room={room}, user={user}")

    def private_room_membership_granted_notification(self, room):
        self._trigger_log(f"room={room}")

    def private_room_membership_revoked_notification(self, room):
        self._trigger_log(f"room={room}")

    def private_room_member_added_notification(self, room, user):
        self._trigger_log(f"room={room}, user={user}")

    def private_room_member_removed_notification(self, room, user):
        self._trigger_log(f"room={room}, user={user}")

    def private_room_operatorship_granted_notification(self, room):
        self._trigger_log(f"room={room}")

    def private_room_operatorship_revoked_notification(self, room):
        self._trigger_log(f"room={room}")

    def private_room_operator_added_notification(self, room, user):
        self._trigger_log(f"room={room}, user={user}")

    def private_room_operator_removed_notification(self, room, user):
        self._trigger_log(f"room={room}, user={user}")

    def user_stats_notification(self, user, stats):
        self._trigger_log(f"user={user}, stats={stats}")

    def user_status_notification(self, user, status, privileged):
        self._trigger_log(f"user={user}, status={status}, privileged={privileged}")

    def upload_queued_notification(self, user, virtual_path, real_path):
        self._trigger_log(f"user={user}, virtual_path={virtual_path}, real_path={real_path}")

    def upload_started_notification(self, user, virtual_path, real_path):
        self._trigger_log(f"user={user}, virtual_path={virtual_path}, real_path={real_path}")

    def upload_finished_notification(self, user, virtual_path, real_path):
        self._trigger_log(f"user={user}, virtual_path={virtual_path}, real_path={real_path}")

    def download_started_notification(self, user, virtual_path, real_path):
        self._trigger_log(f"user={user}, virtual_path={virtual_path}, real_path={real_path}")

    def download_finished_notification(self, user, virtual_path, real_path):
        self._trigger_log(f"user={user}, virtual_path={virtual_path}, real_path={real_path}")
