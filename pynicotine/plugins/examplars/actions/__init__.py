# SPDX-FileCopyrightText: 2026 Nicotine+ Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

from pynicotine.pluginsystem import BasePlugin, UserActionContext


class Plugin(BasePlugin):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.actions = {
            "show_upload_statistics": {
                "label": "Upload Statistics",
                "callback": self.show_upload_statistics
            },
            "export_upload_statistics": {
                "label": "Export Upload Statistics",
                "callback": self.export_upload_statistics
            },
            "show_user_upload_statistics": {
                "label": "Upload Statistics",
                "callback": self.show_user_upload_statistics,
                "context": UserActionContext
            }
        }

    def show_upload_statistics(self) -> None:
        self.log("show_upload_statistics action activated")

    def export_upload_statistics(self) -> None:
        self.log("export_upload_statistics action activated")

    def show_user_upload_statistics(self, context: UserActionContext):
        username = context.username
        self.log(f"show_user_upload_statistics action for user {username} activated")

    def enable_export(self) -> None:
        self.enable_action("export_upload_statistics")

    def disable_export(self) -> None:
        self.disable_action("export_upload_statistics")
