# SPDX-FileCopyrightText: 2020-2025 Nicotine+ Contributors
# SPDX-FileCopyrightText: 2008-2011 quinox <quinox@users.sf.net>
# SPDX-License-Identifier: GPL-3.0-or-later

from socket import AF_INET, SOCK_STREAM, socket
from threading import Thread

from pynicotine.pluginsystem import BasePlugin, ResponseThrottle


class Plugin(BasePlugin):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.settings = {
            "keyword_enabled": False,
            "socket_timeout": 10
        }
        self.metasettings = {
            "keyword_enabled": {
                "description": 'Enable "portscan" keyword trigger',
                "type": "bool"
            },
            "socket_timeout": {
                "description": "Socket timeout (in seconds)",
                "type": "int"
            }
        }
        self.commands = {
            "port": {
                "callback": self.port_checker_command,
                "description": "Check firewall state of user",
                "parameters": ["<user>"],
                "parameters_private_chat": ["[user]"]
            }
        }
        self.throttle = ResponseThrottle(self.core, self.human_name)
        self.check_room = "nicotine"

    def incoming_public_chat_notification(self, room, user, message):

        if (room != self.check_room or not self.settings["keyword_enabled"]
                or self.core.users.login_username == user):
            return

        if not self.throttle.ok_to_respond(room, user, message, 10):
            return

        if "portscan" in message.lower():
            self.log("%s requested a port scan", user)
            self.resolve(user, announce=True)

    def resolve(self, user, announce=False):

        user_address = self.core.users.addresses.get(user)

        if user_address is not None:
            ip_address, port = user_address
            Thread(target=self.check_port, args=(user, ip_address, port, announce)).start()

    def check_port(self, user, ip_address, port, announce):

        status = self._check_port(ip_address, port)

        if announce and status in {"open", "closed"}:
            self.throttle.responded()
            self.send_public(self.check_room, f"{user}: Your port is {status}")

        self.log("User %s on %s:%s port is %s.", (user, ip_address, port, status))

    def _check_port(self, ip_address, port):

        if ip_address == "0.0.0.0" or not port:
            return "unknown"

        timeout = self.settings["socket_timeout"]
        self.log("Scanning %s:%d (socket timeout %d seconds)…", (ip_address, port, timeout))

        sock = socket(AF_INET, SOCK_STREAM)
        sock.settimeout(timeout)

        result = sock.connect_ex((ip_address, port))
        sock.close()

        if not result:
            return "open"

        return "closed"

    def port_checker_command(self, args, user=None, **_room):

        if args:
            user = args

        self.resolve(user)
