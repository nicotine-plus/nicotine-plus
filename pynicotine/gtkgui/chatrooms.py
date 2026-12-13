# SPDX-FileCopyrightText: 2020-2026 Nicotine+ Contributors
# SPDX-FileCopyrightText: 2016-2017 Michael Labouebe <gfarmerfr@free.fr>
# SPDX-FileCopyrightText: 2016 Mutnick <muhing@yahoo.com>
# SPDX-FileCopyrightText: 2008-2011 quinox <quinox@users.sf.net>
# SPDX-FileCopyrightText: 2006-2009 daelstorm <daelstorm@gmail.com>
# SPDX-FileCopyrightText: 2007 gallows <g4ll0ws@gmail.com>
# SPDX-FileCopyrightText: 2003-2004 Hyriand <hyriand@thegraveyard.org>
# SPDX-License-Identifier: GPL-3.0-or-later

from gi.repository import GLib
from gi.repository import GObject
from gi.repository import Gtk
from gi.repository import Pango

from pynicotine.config import config
from pynicotine.core import core
from pynicotine.events import events
from pynicotine.gtkgui.application import GTK_API_VERSION
from pynicotine.gtkgui.popovers.commandhelp import CommandHelp
from pynicotine.gtkgui.popovers.roomwall import RoomWall
from pynicotine.gtkgui.widgets import ui
from pynicotine.gtkgui.widgets.combobox import ComboBox
from pynicotine.gtkgui.widgets.iconnotebook import IconNotebook
from pynicotine.gtkgui.widgets.dialogs import EntryDialog
from pynicotine.gtkgui.widgets.dialogs import OptionDialog
from pynicotine.gtkgui.widgets.popupmenu import PopupMenu
from pynicotine.gtkgui.widgets.popupmenu import UserPopupMenu
from pynicotine.gtkgui.widgets.textentry import MessageEntry
from pynicotine.gtkgui.widgets.textentry import TextSearchBar
from pynicotine.gtkgui.widgets.textview import ChatView
from pynicotine.gtkgui.widgets.textview import TextView
from pynicotine.gtkgui.widgets.theme import USER_STATUS_ICON_NAMES
from pynicotine.gtkgui.widgets.theme import add_css_class
from pynicotine.gtkgui.widgets.theme import get_flag_icon_name
from pynicotine.gtkgui.widgets.treeview import TreeView
from pynicotine.logfacility import log
from pynicotine.slskmessages import MentionType
from pynicotine.slskmessages import MessageType
from pynicotine.slskmessages import RoomType
from pynicotine.slskmessages import UserStats
from pynicotine.slskmessages import UserStatus
from pynicotine.utils import humanize
from pynicotine.utils import human_speed


class ChatRooms(IconNotebook):

    def __init__(self, window):

        super().__init__(
            window,
            parent=window.chatrooms_content,
            parent_page=window.chatrooms_page,
            switch_page_callback=self.on_switch_chat,
            reorder_page_callback=self.on_reordered_page
        )

        self.page = window.chatrooms_page
        self.page.id = "chatrooms"
        self.toolbar = window.chatrooms_toolbar
        self.toolbar_start_content = window.chatrooms_title
        self.toolbar_end_content = window.chatrooms_end
        self.toolbar_default_widget = window.chatrooms_entry

        self.message_entry = MessageEntry(
            self.window.application,
            command_callback=core.pluginhandler.trigger_chatroom_command_event,
            send_message_callback=core.chatrooms.send_message,
            enable_spell_check=config.sections["ui"]["spellcheck"],
            enable_tab_completion=config.sections["words"]["tab"],
            enable_completion_popup=config.sections["words"]["dropdown"],
            min_completion_key_length=config.sections["words"]["characters"]
        )
        self.command_help = None
        self.room_wall = None
        self.highlighted_rooms = {}

        self.join_room_combobox = ComboBox(
            container=window.chatrooms_entry_container, has_entry=True, has_dropdown=False,
            entry=window.chatrooms_entry, visible=True
        )
        window.chatrooms_entry.set_max_length(core.chatrooms.ROOM_NAME_MAX_LENGTH)

        if GTK_API_VERSION >= 4:
            window.chatrooms_paned.set_resize_start_child(True)
        else:
            window.chatrooms_paned.child_set_property(window.chatrooms_container, "resize", True)

        for event_name, callback in (
            ("add-room-member", self.add_room_member),
            ("add-room-operator", self.add_room_operator),
            ("clear-room-messages", self.clear_room_messages),
            ("echo-room-message", self.echo_room_message),
            ("global-room-message", self.global_room_message),
            ("ignore-user", self.ignore_user),
            ("ignore-user-ip", self.ignore_user),
            ("join-room", self.join_room),
            ("leave-room", self.leave_room),
            ("peer-address", self.peer_address),
            ("quit", self.quit),
            ("remove-room", self.remove_room),
            ("remove-room-member", self.remove_room_member),
            ("remove-room-operator", self.remove_room_operator),
            ("room-membership-granted", self.room_membership_granted),
            ("room-membership-revoked", self.room_membership_revoked),
            ("room-operatorship-granted", self.room_operatorship_granted),
            ("room-operatorship-revoked", self.room_operatorship_revoked),
            ("room-ticker-added", self.room_ticker_added),
            ("room-ticker-removed", self.room_ticker_removed),
            ("room-completions", self.update_completions),
            ("room-list", self.room_list),
            ("say-chat-room", self.say_chat_room),
            ("server-disconnect", self.server_disconnect),
            ("show-room", self.show_room),
            ("start", self.start),
            ("unignore-user", self.unignore_user),
            ("unignore-user-ip", self.unignore_user),
            ("user-country", self.user_country),
            ("user-joined-room", self.user_joined_room),
            ("user-left-room", self.user_left_room),
            ("user-stats", self.user_stats),
            ("user-status", self.user_status)
        ):
            events.connect(event_name, callback)

        self.freeze()

    def start(self):
        self.unfreeze()

    def quit(self):
        self.freeze()

    def destroy(self):

        self.message_entry.destroy()
        self.join_room_combobox.destroy()

        if self.command_help is not None:
            self.command_help.destroy()

        if self.room_wall is not None:
            self.room_wall.destroy()

        super().destroy()

    def on_focus(self, *_args):

        if self.window.current_page_id != self.window.chatrooms_page.id:
            return True

        if self.get_n_pages():
            return True

        if self.window.chatrooms_entry.is_sensitive():
            self.window.chatrooms_entry.grab_focus()
            return True

        return False

    def on_remove_all_pages(self, *_args):
        core.chatrooms.remove_all_rooms()

    def on_restore_removed_page(self, page_args):
        room_name, is_private = page_args
        core.chatrooms.show_room(room_name, is_private=is_private)

    def on_reordered_page(self, *_args):

        room_tab_order = {}

        # Find position of opened auto-joined rooms
        for room_name, room_page in self.pages.items():
            room_position = self.page_num(room_page.container)
            room_tab_order[room_position] = room_name

        config.sections["server"]["autojoin"] = [room for room_index, room in sorted(room_tab_order.items())]

    def on_switch_chat(self, _notebook, page, _page_num):

        if self.window.current_page_id != self.window.chatrooms_page.id:
            return

        for room_name, tab in self.pages.items():
            if tab.container != page:
                continue

            joined_room = core.chatrooms.joined_rooms.get(room_name)

            self.message_entry.set_parent(tab.message_entry_container, tab.chat_view, room_name)
            self.message_entry.set_sensitive(joined_room is not None and joined_room.users)
            tab.toggle_chat_buttons()
            tab.update_room_user_completions()

            if self.command_help is None:
                self.command_help = CommandHelp(window=self.window, interface="chatroom")

            if self.room_wall is None:
                self.room_wall = RoomWall(window=self.window)

            self.command_help.set_menu_button(tab.help_button)
            self.room_wall.set_menu_button(tab.room_wall_button)
            self.room_wall.room_name = room_name

            if not tab.loaded:
                tab.load()

            # Remove highlight
            self.unhighlight_room(room_name)
            break

    def on_create_room_response(self, dialog, _response_id, room_name):
        private = dialog.get_option_value()
        core.chatrooms.show_room(room_name, private)

    def on_create_room(self, *_args):

        room_name = self.window.chatrooms_entry.get_text().strip()

        if not room_name:
            return

        if (core.users.login_status != UserStatus.OFFLINE
                and room_name not in core.chatrooms.server_rooms and room_name not in core.chatrooms.private_rooms):
            room_name = core.chatrooms.sanitize_room_name(room_name)
            OptionDialog(
                application=self.window.application,
                title=_("Create New Room?"),
                message=_('Do you really want to create a new room "%s"?') % room_name,
                option_label=_("Make room private"),
                buttons=[
                    ("cancel", _("_Cancel")),
                    ("ok", _("Cre_ate"))
                ],
                callback=self.on_create_room_response,
                callback_data=room_name
            ).present()
        else:
            core.chatrooms.show_room(room_name)

        self.window.chatrooms_entry.set_text("")

    def clear_room_messages(self, room_name):

        page = self.pages.get(room_name)

        if page is not None:
            page.chat_view.clear()
            page.activity_view.clear()

    def clear_notifications(self):

        if self.window.current_page_id != self.window.chatrooms_page.id:
            return

        page = self.get_current_page()

        for room_name, tab in self.pages.items():
            if tab.container == page:
                # Remove highlight
                self.unhighlight_room(room_name)
                break

    def show_room(self, room_name, is_private=False, switch_page=True, remembered=False):

        if room_name not in self.pages:
            is_global = (room_name == core.chatrooms.GLOBAL_ROOM_NAME)
            tab_position = 0 if is_global and not remembered else -1
            self.pages[room_name] = tab = ChatRoom(self, room_name, is_private=is_private, is_global=is_global)

            self.insert_page(
                tab.container, room_name, focus_callback=tab.on_focus, close_callback=tab.on_leave_room,
                position=tab_position
            )
            tab.set_label(self.get_tab_label_inner(tab.container))

            if not is_global:
                combobox = self.window.search.room_search_combobox
                combobox.append(room_name)

        if switch_page:
            self.set_current_page(self.pages[room_name].container)
            self.window.change_main_page(self.window.chatrooms_page)

    def remove_room(self, room_name):

        page = self.pages.get(room_name)

        if page is None:
            return

        if page.container == self.get_current_page():
            self.message_entry.set_parent(None)

            if self.command_help is not None:
                self.command_help.set_menu_button(None)

            if self.room_wall is not None:
                self.room_wall.set_menu_button(None)
                self.room_wall.room = None

        page.clear()
        self.remove_page(page.container, page_args=(room_name, page.is_private))
        del self.pages[room_name]
        page.destroy()

        self.message_entry.clear_unsent_message(room_name)

        if room_name != core.chatrooms.GLOBAL_ROOM_NAME:
            combobox = self.window.search.room_search_combobox
            combobox.remove_id(room_name)

    def highlight_room(self, room_name, username, mention_type, mention_keyword):

        if not room_name:
            return

        self.highlighted_rooms[room_name] = (username, mention_type, mention_keyword)
        self.window.update_title()
        self.window.application.tray_icon.update()

    def unhighlight_room(self, room_name):

        if room_name not in self.highlighted_rooms:
            return

        del self.highlighted_rooms[room_name]
        self.window.update_title()
        self.window.application.tray_icon.update()

    def join_room(self, msg):

        room_name = msg.room_name
        page = self.pages.get(room_name)
        self.join_room_combobox.append(room_name)

        if page is None:
            return

        page.join_room(msg)

        if page.container == self.get_current_page():
            self.message_entry.set_sensitive(True)
            page.on_focus()

    def leave_room(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.leave_room()

    def ignore_user(self, username, *_args):
        for page in self.pages.values():
            page.ignore_user(username)

    def unignore_user(self, username, *_args):
        for page in self.pages.values():
            page.unignore_user(username)

    def peer_address(self, msg):
        for page in self.pages.values():
            page.peer_address(msg)

    def user_stats(self, msg):
        for page in self.pages.values():
            page.user_stats(msg)

    def user_status(self, msg):
        for page in self.pages.values():
            page.user_status(msg)

    def user_country(self, username, country):
        for page in self.pages.values():
            page.user_country(username, country)

    def user_joined_room(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.user_joined_room(msg)

    def user_left_room(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.user_left_room(msg)

    def room_list(self, msg):

        self.join_room_combobox.freeze()
        self.join_room_combobox.clear()

        for rooms in (msg.rooms, msg.rooms_owner, msg.rooms_member):
            for room_stats in rooms:
                self.join_room_combobox.append(room_stats.name)

        self.join_room_combobox.unfreeze()

    def echo_room_message(self, room_name, text, message_type):

        page = self.pages.get(room_name)

        if page is not None:
            page.echo_room_message(text, message_type)

    def say_chat_room(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.say_chat_room(msg)

    def global_room_message(self, msg):

        page = self.pages.get(core.chatrooms.GLOBAL_ROOM_NAME)

        if page is not None:
            page.global_room_message(msg)

    def room_membership_granted(self, msg):
        self.join_room_combobox.append(msg.room_name)

    def room_operatorship_granted(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.room_operatorship_granted()

    def add_room_operator(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.add_room_operator(msg)

    def add_room_member(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.add_room_member(msg)

    def room_membership_revoked(self, msg):
        self.join_room_combobox.remove_id(msg.room_name)

    def room_operatorship_revoked(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.room_operatorship_revoked()

    def remove_room_member(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.remove_room_member(msg)

    def remove_room_operator(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.remove_room_operator(msg)

    def room_ticker_added(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.room_ticker_added(msg)

    def room_ticker_removed(self, msg):

        page = self.pages.get(msg.room_name)

        if page is not None:
            page.room_ticker_removed(msg)

    def update_completions(self, completions):

        page = self.get_current_page()

        self.message_entry.set_tab_completion_enabled(config.sections["words"]["tab"])
        self.message_entry.set_completion_popup_enabled(
            config.sections["words"]["dropdown"], config.sections["words"]["characters"]
        )

        for tab in self.pages.values():
            if tab.container == page:
                tab.update_completions(completions)
                break

    def update_widgets(self):

        self.message_entry.set_spell_check_enabled(config.sections["ui"]["spellcheck"])

        for tab in self.pages.values():
            tab.toggle_chat_buttons()
            tab.update_tags()

    def server_disconnect(self, *_args):

        self.message_entry.set_sensitive(False)

        for page in self.pages.values():
            page.server_disconnect()


class ChatRoom:

    def __init__(self, chatrooms, room_name, is_private, is_global):

        (
            self.activity_container,
            self.activity_search_bar,
            self.activity_view_container,
            self.add_room_member_button,
            self.chat_container,
            self.chat_paned,
            self.chat_search_bar,
            self.chat_view_container,
            self.container,
            self.help_button,
            self.log_toggle,
            self.message_entry_container,
            self.message_entry_row,
            self.room_wall_button,
            self.room_wall_label,
            self.user_list_button,
            self.users_container,
            self.users_description_label,
            self.users_label,
            self.users_list_container
        ) = ui.load(scope=self, path="chatrooms.ui")

        self.chatrooms = chatrooms
        self.window = chatrooms.window
        self.room_name = room_name
        self.is_private = is_private
        self.is_global = is_global

        if GTK_API_VERSION >= 4:
            self.chat_paned.set_shrink_end_child(False)

            inner_button = next(iter(self.room_wall_button))
            self.room_wall_button.set_has_frame(False)
            self.room_wall_label.set_mnemonic_widget(inner_button)
        else:
            self.chat_paned.child_set_property(self.chat_container, "shrink", False)

        self.loaded = False
        self.unread_room_wall_users = set()

        self.activity_view = TextView(
            self.activity_view_container, parse_urls=False, editable=False,
            horizontal_margin=10, vertical_margin=5, pixels_below_lines=2
        )
        self.chat_view = ChatView(
            self.chat_view_container, message_entry=self.chatrooms.message_entry, editable=False,
            horizontal_margin=10, vertical_margin=5, pixels_below_lines=2,
            status_users=core.chatrooms.joined_rooms[room_name].users,
            room_name_event=(self.room_name_event if is_global else None),
            username_event=self.username_event
        )

        # Event Text Search
        self.activity_search_bar = TextSearchBar(
            self.activity_view.widget, self.activity_search_bar,
            placeholder_text=_("Search activity log…")
        )

        # Chat Text Search
        self.chat_search_bar = TextSearchBar(
            self.chat_view.widget, self.chat_search_bar,
            controller_widget=self.chat_container, focus_widget=self.chatrooms.message_entry,
            placeholder_text=_("Search chat log…")
        )

        self.user_list_button.connect("toggled", self.on_toggle_user_list_visibility)
        self.user_list_button.set_active(config.sections["chatrooms"]["user_list_visible"])

        self.log_toggle.set_active(room_name in config.sections["logging"]["rooms"])
        self.toggle_chat_buttons()

        if GTK_API_VERSION >= 4:
            inner_button = next(iter(self.help_button))
            add_css_class(widget=inner_button, css_class="image-button")

            room_wall_button = next(iter(self.room_wall_button))
        else:
            room_wall_button = self.room_wall_button

        room_wall_button.connect("toggled", self.on_show_room_wall)

        self.users_list_view = TreeView(
            self.window, parent=self.users_list_container, name="chat_room", secondary_name=room_name,
            persistent_sort=True, persistent_widths=False, activate_row_callback=self.on_row_activated,
            columns={
                # Visible columns
                "status": {
                    "column_type": "icon",
                    "title": _("Status"),
                    "width": 25,
                    "hide_header": True
                },
                "country": {
                    "column_type": "icon",
                    "title": _("Country"),
                    "width": 30,
                    "hide_header": True
                },
                "user": {
                    "column_type": "text",
                    "title": _("User"),
                    "width": 110,
                    "expand_column": True,
                    "iterator_key": True,
                    "default_sort_type": "ascending",
                    "text_underline_column": "username_underline_data",
                    "text_weight_column": "username_weight_data",
                    "sensitive_column": "is_unignored_data",
                    "tooltip_callback": self.on_username_tooltip
                },
                "files": {
                    "column_type": "number",
                    "title": _("Files"),
                    "width": 80,
                    "sort_column": "files_data",
                    "expand_column": True,
                    "sensitive_column": "is_unignored_data",
                    "tooltip_callback": self.on_files_tooltip
                },

                # Hidden data columns
                "speed_data": {"data_type": GObject.TYPE_UINT},
                "files_data": {"data_type": GObject.TYPE_UINT},
                "folders_data": {"data_type": GObject.TYPE_UINT},
                "username_weight_data": {"data_type": Pango.Weight},
                "username_underline_data": {"data_type": Pango.Underline},
                "is_unignored_data": {"data_type": GObject.TYPE_BOOLEAN}
            }
        )

        self.popup_menu_user_chat = UserPopupMenu(
            self.window.application, parent=self.chat_view.widget, connect_events=False,
            tab_name="chatrooms"
        )
        self.popup_menu_user_list = UserPopupMenu(
            self.window.application, parent=self.users_list_view.widget,
            callback=self.on_popup_menu_user, tab_name="chatrooms"
        )

        self.popup_menu_activity_view = PopupMenu(self.window.application, self.activity_view.widget,
                                                  self.on_popup_menu_log)
        self.popup_menu_activity_view.add_items(
            ("#" + _("Find…"), self.on_find_activity_log),
            ("", None),
            ("#" + _("Copy"), self.activity_view.on_copy_text),
            ("#" + _("Copy All"), self.activity_view.on_copy_all_text),
            ("", None),
            ("#" + _("Clear Activity View"), self.activity_view.on_clear_all_text),
            ("", None),
            ("#" + _("_Leave Room"), self.on_leave_room)
        )

        self.popup_menu_chat_view = PopupMenu(self.window.application, self.chat_view.widget, self.on_popup_menu_chat)
        self.popup_menu_chat_view.add_items(
            ("#" + _("Find…"), self.on_find_room_log),
            ("", None),
            ("#" + _("Copy"), self.chat_view.on_copy_text),
            ("#" + _("Copy Link"), self.chat_view.on_copy_link),
            ("#" + _("Copy All"), self.chat_view.on_copy_all_text),
            ("", None)
        )
        if not self.window.application.isolated_mode:
            self.popup_menu_chat_view.add_items(
                ("#" + _("View Room Log"), self.on_view_room_log)
            )
        self.popup_menu_chat_view.add_items(
            ("#" + _("Delete Room Log…"), self.on_delete_room_log),
            ("", None),
            ("#" + _("Clear Message View"), self.chat_view.on_clear_all_text),
            ("#" + _("_Leave Room"), self.on_leave_room)
        )

        self.tab_menu = PopupMenu(self.window.application)
        self.tab_menu.add_items(
            ("#" + _("_Leave Room"), self.on_leave_room)
        )

        self.popup_menus = (
            self.popup_menu_user_chat, self.popup_menu_user_list,
            self.popup_menu_activity_view, self.popup_menu_chat_view, self.tab_menu
        )

        self.setup_public_feed()
        self.prepend_old_messages()

    def load(self):
        GLib.idle_add(self.read_room_logs_finished)
        self.loaded = True

    def clear(self):

        self.activity_view.clear()
        self.chat_view.clear()
        self.users_list_view.clear()

    def destroy(self):

        for menu in self.popup_menus:
            menu.destroy()

        self.unread_room_wall_users.clear()
        self.activity_view.destroy()
        self.chat_view.destroy()
        self.users_list_view.destroy()
        self.__dict__.clear()

    def set_label(self, label):
        self.tab_menu.set_parent(label)

    def setup_public_feed(self):

        if not self.is_global:
            return

        for widget in (self.activity_container, self.message_entry_container, self.help_button, self.user_list_button):
            widget.set_visible(False)

        self.message_entry_row.set_halign(Gtk.Align.END)

    def add_user(self, username, stats=None):

        if stats is None:
            stats = UserStats(username=username)

        status = stats.status or UserStatus.OFFLINE
        status_icon_name = USER_STATUS_ICON_NAMES.get(status, "")
        flag_icon_name = get_flag_icon_name(stats.country_code)
        upload_speed = stats.upload_speed or 0
        num_files = stats.num_files or 0
        num_folders = stats.num_folders or 0
        h_num_files = humanize(num_files)
        weight = Pango.Weight.NORMAL
        underline = Pango.Underline.NONE
        is_unignored = not (core.network_filter.is_user_ignored(username)
                            or core.network_filter.is_user_ip_ignored(username))
        private_room = core.chatrooms.private_rooms.get(self.room_name)

        if private_room is not None:
            if username == private_room.owner:
                weight = Pango.Weight.BOLD
                underline = Pango.Underline.SINGLE

            elif username in private_room.operators:
                weight = Pango.Weight.BOLD
                underline = Pango.Underline.NONE

        self.users_list_view.add_row([
            status_icon_name,
            flag_icon_name,
            username,
            h_num_files,
            upload_speed,
            num_files,
            num_folders,
            weight,
            underline,
            is_unignored
        ], select_row=False)

    def read_room_logs_finished(self):

        if not hasattr(self, "chat_view"):
            # Tab was closed
            return

        self.activity_view.scroll_bottom()
        self.chat_view.scroll_bottom()

        self.activity_view.auto_scroll = self.chat_view.auto_scroll = True

    def prepend_old_messages(self):

        log_lines = log.read_log(
            folder_path=log.room_folder_path,
            basename=self.room_name,
            num_lines=config.sections["logging"]["readroomlines"]
        )

        if not log_lines:
            return

        self.chat_view.prepend_log_lines(log_lines, login_username=config.sections["server"]["login"])

    def populate_room_users(self, joined_users):

        # Temporarily disable sorting for increased performance
        self.users_list_view.freeze()

        for stats in joined_users:
            username = stats.username
            iterator = self.users_list_view.iterators.get(username)

            if iterator is not None:
                self.users_list_view.remove_row(iterator)

            self.add_user(username, stats)

        private_room = core.chatrooms.private_rooms.get(self.room_name)

        # List private room members who are offline/not currently joined
        if private_room is not None:
            owner = private_room.owner

            for username in private_room.members:
                if username not in self.users_list_view.iterators:
                    self.add_user(username)

            if owner and owner not in self.users_list_view.iterators:
                self.add_user(owner)

        self.users_list_view.unfreeze()

        # Update user count
        self.update_user_count()

        # Update all username tags in chat log
        self.chat_view.update_user_tags()

        # Add room users to completion list
        if self.chatrooms.get_current_page() == self.container:
            self.update_room_user_completions()

    def populate_user_menu(self, username, menu):
        menu.set_user(username)
        menu.toggle_user_items()

    def get_selected_username(self):

        for iterator in self.users_list_view.get_selected_rows():
            return self.users_list_view.get_row_value(iterator, "user")

        return None

    def on_username_tooltip(self, treeview, iterator):

        username = treeview.get_row_value(iterator, "user")
        username_underline = treeview.get_row_value(iterator, "username_underline_data")

        if username_underline != Pango.Underline.NONE:
            return _("%(username)s (%(role)s)") % {"username": username, "role": _("Room Owner")}

        username_weight = treeview.get_row_value(iterator, "username_weight_data")

        if username_weight != Pango.Weight.NORMAL:
            return _("%(username)s (%(role)s)") % {"username": username, "role": _("Room Operator")}

        return username

    def on_row_activated(self, _list_view, _path, _column):

        username = self.get_selected_username()

        if username is not None:
            core.userinfo.show_user(username)

    def on_popup_menu_user(self, menu, _widget):
        username = self.get_selected_username()
        self.populate_user_menu(username, menu)

    def on_popup_menu_log(self, menu, _textview):
        menu.actions[_("Copy")].set_enabled(self.activity_view.get_has_selection())

    def on_popup_menu_chat(self, menu, _textview):
        menu.actions[_("Copy")].set_enabled(self.chat_view.get_has_selection())
        menu.actions[_("Copy Link")].set_enabled(bool(self.chat_view.get_url_for_current_pos()))

    def toggle_chat_buttons(self):

        is_log_toggle_visible = not config.sections["logging"]["chatrooms"]

        self.log_toggle.set_visible(is_log_toggle_visible)

        if self.is_global:
            self.message_entry_row.set_visible(is_log_toggle_visible)

        self.user_list_button.set_active(config.sections["chatrooms"]["user_list_visible"])

    def _show_notification(self, room_name, username, text, mention_type, mention_keyword):

        self.chatrooms.request_tab_changed(
            self.container, is_important=mention_type != MentionType.NONE, is_quiet=self.is_global)

        if self.is_global and room_name in core.chatrooms.joined_rooms:
            # Don't show notifications about the Public feed that's duplicated in an open tab
            return

        if mention_type == MentionType.SELF:
            log.add(_("%(user)s mentioned you in room %(room)s") % {"user": username, "room": room_name})

        elif mention_type == MentionType.KEYWORD:
            log.add(_("Keyword %(keyword)s mentioned by %(user)s in room %(room)s") % {
                "keyword": mention_keyword,
                "user": username,
                "room": room_name
            })

        elif mention_type == MentionType.USERNAME:
            log.add(_("Message by watched user %(user)s in room %(room)s") % {
                "user": mention_keyword,
                "room": room_name
            })

        if (self.chatrooms.get_current_page() == self.container
                and self.window.current_page_id == self.window.chatrooms_page.id and self.window.is_active()):
            # Don't show notifications if the chat is open and the window is in use
            return

        if mention_type is not None:
            # We were mentioned, update tray icon and show urgency hint
            self.chatrooms.highlight_room(room_name, username, mention_type, mention_keyword)

        if config.sections["notifications"]["notification_popup_chatroom_mention"]:
            if mention_type == MentionType.SELF:
                core.notifications.show_chatroom_notification(
                    room_name, text,
                    title=_("Mentioned by %(user)s in Room %(room)s") % {"user": username, "room": room_name},
                    high_priority=True
                )
                return

            if mention_type == MentionType.KEYWORD:
                core.notifications.show_chatroom_notification(
                    room_name, text,
                    title=_("Keyword %(keyword)s Mentioned by %(user)s in Room %(room)s") % {
                        "keyword": mention_keyword,
                        "user": username,
                        "room": room_name
                    },
                    high_priority=True
                )
                return

            if mention_type == MentionType.USERNAME:
                core.notifications.show_chatroom_notification(
                    room_name, text,
                    title=_("Message by Watched User %(user)s in Room %(room)s") % {
                        "user": mention_keyword,
                        "room": room_name
                    },
                    high_priority=True
                )
                return

        if not self.is_global and config.sections["notifications"]["notification_popup_chatroom"]:
            # Don't show notifications for public feed room, they're too noisy
            core.notifications.show_chatroom_notification(
                room_name, text,
                title=_("Message by %(user)s in Room %(room)s") % {"user": username, "room": room_name}
            )

    def say_chat_room(self, msg):

        room_name = msg.room_name
        username = msg.username
        message = msg.message
        message_type = msg.message_type
        mention_type = msg.mention_type
        mention_keyword = msg.mention_keyword

        if message_type != MessageType.LOCAL:
            self._show_notification(room_name, username, message, mention_type, mention_keyword)

        if mention_type != MentionType.NONE:
            message_type = MessageType.HILITE

        self.chat_view.add_line(
            message, message_type=message_type, room_name=room_name if self.is_global else None, username=username,
            timestamp_format=config.sections["logging"]["rooms_timestamp"]
        )

    def global_room_message(self, msg):
        self.say_chat_room(msg)

    def echo_room_message(self, message, message_type):

        if message_type != MessageType.COMMAND:
            timestamp_format = config.sections["logging"]["rooms_timestamp"]
        else:
            timestamp_format = None

        self.chat_view.add_line(message, message_type=message_type, timestamp_format=timestamp_format)

    def user_joined_room(self, msg):

        username = msg.username
        iterator = self.users_list_view.iterators.get(username)

        if iterator is not None:
            if not self.is_private:
                return

            self.users_list_view.remove_row(iterator)

        # Add to completion list, and completion drop-down
        if self.chatrooms.get_current_page() == self.container:
            self.chatrooms.message_entry.add_completion(username)

        if (username != core.users.login_username
                and not core.network_filter.is_user_ignored(username)
                and not core.network_filter.is_user_ip_ignored(username)):
            self.activity_view.add_line(
                _("%s joined the room") % username,
                timestamp_format=config.sections["logging"]["rooms_timestamp"]
            )

        self.add_user(username, msg.stats)

        self.chat_view.update_user_tag(username)
        self.update_user_count()

    def user_left_room(self, msg):

        username = msg.username
        iterator = self.users_list_view.iterators.get(username)

        if iterator is None:
            return

        # Remove from completion list, and completion drop-down
        if self.chatrooms.get_current_page() == self.container and username not in core.buddies.users:
            self.chatrooms.message_entry.remove_completion(username)

        if not core.network_filter.is_user_ignored(username) and \
                not core.network_filter.is_user_ip_ignored(username):
            timestamp_format = config.sections["logging"]["rooms_timestamp"]
            self.activity_view.add_line(_("%s left the room") % username, timestamp_format=timestamp_format)

        if self.is_private:
            status_icon_name = USER_STATUS_ICON_NAMES[UserStatus.OFFLINE]
            empty_str = ""
            empty_int = 0

            self.users_list_view.set_row_values(
                iterator,
                column_ids=["status", "files", "files_data", "folders_data", "speed_data", "country"],
                values=[status_icon_name, empty_str, empty_int, empty_int, empty_int, empty_str]
            )
        else:
            self.users_list_view.remove_row(iterator)

        self.chat_view.update_user_tag(username)
        self.update_user_count()

    def room_operatorship_granted(self):
        self.add_room_member_button.set_visible(True)

    def add_room_member(self, msg):

        username = msg.username
        iterator = self.users_list_view.iterators.get(username)

        if iterator is not None:
            return

        self.add_user(username)

        self.chat_view.update_user_tag(username)
        self.update_user_count()

    def add_room_operator(self, msg):

        iterator = self.users_list_view.iterators.get(msg.username)

        if iterator is None:
            return

        self.users_list_view.set_row_values(
            iterator,
            column_ids=["username_weight_data", "username_underline_data"],
            values=[Pango.Weight.BOLD, Pango.Underline.NONE]
        )

    def room_operatorship_revoked(self):
        self.add_room_member_button.set_visible(False)

    def remove_room_member(self, msg):

        username = msg.username
        iterator = self.users_list_view.iterators.get(username)

        if iterator is None:
            return

        self.users_list_view.remove_row(iterator)

        self.chat_view.update_user_tag(username)
        self.update_user_count()

    def remove_room_operator(self, msg):

        iterator = self.users_list_view.iterators.get(msg.username)

        if iterator is None:
            return

        self.users_list_view.set_row_values(
            iterator,
            column_ids=["username_weight_data", "username_underline_data"],
            values=[Pango.Weight.NORMAL, Pango.Underline.NONE]
        )

    def room_ticker_added(self, msg):

        username = msg.ticker.username

        if username == core.users.login_username:
            return

        self.unread_room_wall_users.add(username)
        self.update_room_wall_label()

    def room_ticker_removed(self, msg):
        self.unread_room_wall_users.discard(msg.username)
        self.update_room_wall_label()

    def update_user_count(self):
        user_count = len(self.users_list_view.iterators)
        self.users_label.set_text(humanize(user_count))

    def ignore_user(self, username):

        iterator = self.users_list_view.iterators.get(username)

        if iterator is None:
            return

        if self.users_list_view.get_row_value(iterator, "is_unignored_data"):
            self.users_list_view.set_row_value(iterator, "is_unignored_data", False)

    def unignore_user(self, username):

        iterator = self.users_list_view.iterators.get(username)

        if iterator is None:
            return

        if (core.network_filter.is_user_ignored(username)
                or core.network_filter.is_user_ip_ignored(username)):
            return

        if not self.users_list_view.get_row_value(iterator, "is_unignored_data"):
            self.users_list_view.set_row_value(iterator, "is_unignored_data", True)

    def peer_address(self, msg):

        username = msg.username

        if not core.network_filter.is_user_ip_ignored(username):
            return

        self.ignore_user(username)

    def user_stats(self, msg):

        username = msg.username
        iterator = self.users_list_view.iterators.get(username)

        if iterator is None:
            return

        if username not in core.chatrooms.joined_rooms[self.room_name].users:
            # Private room member offline/not currently joined
            return

        stats = msg.stats
        upload_speed = stats.upload_speed or 0
        num_files = stats.num_files or 0
        num_folders = stats.num_folders or 0
        column_ids = []
        column_values = []

        if upload_speed != self.users_list_view.get_row_value(iterator, "speed_data"):
            column_ids.append("speed_data")
            column_values.append(upload_speed)

        if num_files != self.users_list_view.get_row_value(iterator, "files_data"):
            h_num_files = humanize(num_files)

            column_ids.extend(("files", "files_data"))
            column_values.extend((h_num_files, num_files))

        if num_folders != self.users_list_view.get_row_value(iterator, "folders_data"):
            column_ids.append("files_data")
            column_values.append(num_files)

        if column_ids:
            self.users_list_view.set_row_values(iterator, column_ids, column_values)

    def user_status(self, msg):

        username = msg.username
        iterator = self.users_list_view.iterators.get(username)

        if iterator is None:
            return

        if username not in core.chatrooms.joined_rooms[self.room_name].users:
            # Private room member offline/not currently joined
            return

        status = msg.status
        status_icon_name = USER_STATUS_ICON_NAMES.get(status, "")

        if status_icon_name == self.users_list_view.get_row_value(iterator, "status"):
            return

        if status == UserStatus.AWAY:
            action = _("%s has gone away")

        elif status == UserStatus.ONLINE:
            action = _("%s has returned")

        else:
            # If we reach this point, the server did something wrong. The user should have
            # left the room before an offline status is sent.
            return

        if not core.network_filter.is_user_ignored(username) and not core.network_filter.is_user_ip_ignored(username):
            self.activity_view.add_line(
                action % username, timestamp_format=config.sections["logging"]["rooms_timestamp"])

        self.users_list_view.set_row_value(iterator, "status", status_icon_name)

        self.chat_view.update_user_tag(username)

    def user_country(self, username, country_code):

        iterator = self.users_list_view.iterators.get(username)

        if iterator is None:
            return

        if username not in core.chatrooms.joined_rooms[self.room_name].users:
            # Private room member offline/not currently joined
            return

        flag_icon_name = get_flag_icon_name(country_code)

        if flag_icon_name and flag_icon_name != self.users_list_view.get_row_value(iterator, "country"):
            self.users_list_view.set_row_value(iterator, "country", flag_icon_name)

    def room_name_event(self, _pos_x, _pos_y, room_name):
        core.chatrooms.show_room(room_name)

    def username_event(self, pos_x, pos_y, username):

        menu = self.popup_menu_user_chat
        menu.update_model()
        self.populate_user_menu(username, menu)
        menu.popup(pos_x, pos_y)

    def update_tags(self):
        self.chat_view.update_tags()

    def server_disconnect(self):
        self.leave_room()

    def join_room(self, msg):

        self.is_private = (msg.room_type == RoomType.PRIVATE)
        login_username = core.users.login_username
        private_room = core.chatrooms.private_rooms.get(self.room_name)

        self.users_description_label.set_label(_("Members") if self.is_private else _("Online"))
        self.add_room_member_button.set_visible(
            private_room is not None
            and (login_username == private_room.owner or login_username in private_room.operators)
        )

        self.populate_room_users(msg.users)

        self.activity_view.add_line(
            _("%s joined the room") % core.users.login_username,
            timestamp_format=config.sections["logging"]["rooms_timestamp"]
        )

    def leave_room(self):

        self.users_list_view.clear()
        self.update_user_count()
        self.add_room_member_button.set_visible(False)

        if self.chatrooms.get_current_page() == self.container:
            self.update_room_user_completions()

        self.chat_view.update_user_tags()

        leave_message = _("--- disconnected ---")

        if core.users.login_status != UserStatus.OFFLINE:
            leave_message = _("%s left the room") % core.users.login_username

        self.activity_view.add_line(
            leave_message, timestamp_format=config.sections["logging"]["rooms_timestamp"])

    def on_focus(self, *_args):

        if self.window.current_page_id == self.window.chatrooms_page.id:
            widget = self.chatrooms.message_entry if self.chatrooms.message_entry.get_sensitive() else self.chat_view
            widget.grab_focus()

        return True

    def on_files_tooltip(self, treeview, iterator):

        num_files = treeview.get_row_value(iterator, "files_data")
        num_folders = treeview.get_row_value(iterator, "folders_data")
        upload_speed = treeview.get_row_value(iterator, "speed_data")

        return (
            _("Files: %(num_files)s") % {"num_files": humanize(num_files)} + "\n"
            + _("Folders: %(num_folders)s") % {"num_folders": humanize(num_folders)} + "\n"
            + _("Speed: %(speed)s") % {"speed": human_speed(upload_speed) if upload_speed > 0 else _("Unknown")}
        )

    def on_find_activity_log(self, *_args):
        self.activity_search_bar.set_visible(True)

    def on_find_room_log(self, *_args):
        self.chat_search_bar.set_visible(True)

    def on_leave_room(self, *_args):
        core.chatrooms.remove_room(self.room_name)

    def on_add_room_member_response(self, dialog, _response_id, _data):

        if not self.__dict__:
            # Tab was closed
            return

        username = dialog.get_entry_value().strip()
        private_room = core.chatrooms.private_rooms.get(self.room_name)

        if not username or private_room is None:
            return

        if username == private_room.owner or username in private_room.members:
            return

        core.chatrooms.request_add_room_member(self.room_name, username)

    def on_add_room_member(self, *_args):

        if self.room_name not in core.chatrooms.private_rooms:
            return

        EntryDialog(
            application=self.window.application,
            title=_("Add Room Member"),
            message=_("Enter the name of the user you want to add to the private room:"),
            action_button_label=_("_Add"),
            callback=self.on_add_room_member_response,
            droplist=sorted(core.buddies.users)
        ).present()

    def on_log_toggled(self, *_args):

        if not self.log_toggle.get_active():
            if self.room_name in config.sections["logging"]["rooms"]:
                config.sections["logging"]["rooms"].remove(self.room_name)
            return

        if self.room_name not in config.sections["logging"]["rooms"]:
            config.sections["logging"]["rooms"].append(self.room_name)

    def on_view_room_log(self, *_args):
        log.open_log(log.room_folder_path, self.room_name)

    def on_delete_room_log_response(self, *_args):

        if not self.__dict__:
            # Tab was closed
            return

        log.delete_log(log.room_folder_path, self.room_name)
        self.activity_view.clear()
        self.chat_view.clear()

    def on_delete_room_log(self, *_args):

        OptionDialog(
            application=self.window.application,
            title=_("Delete Logged Messages?"),
            message=_("Do you really want to permanently delete all logged messages for this room?"),
            buttons=[
                ("cancel", _("_Cancel")),
                ("ok", _("Delete"))
            ],
            destructive_response_id="ok",
            callback=self.on_delete_room_log_response
        ).present()

    def on_toggle_user_list_visibility(self, *_args):

        if self.is_global:
            return

        visible = self.user_list_button.get_active()
        config.sections["chatrooms"]["user_list_visible"] = visible
        tooltip = _("Hide Room Users") if visible else _("Show Room Users")

        self.user_list_button.set_tooltip_text(tooltip)
        self.users_container.set_visible(visible)

    def on_show_room_wall(self, button):

        if button.get_active():
            return

        self.unread_room_wall_users.clear()
        self.update_room_wall_label()

    def update_room_wall_label(self):

        num_unread_messages = len(self.unread_room_wall_users)

        if num_unread_messages > 0:
            label = _("R_oom Wall [%d]") % num_unread_messages
            tooltip_text = ngettext("%(num)s Unread Message", "%(num)s Unread Messages", num_unread_messages) % {
                "num": num_unread_messages
            }
        else:
            label = _("R_oom Wall")
            tooltip_text = _("Room Wall")

        self.room_wall_label.set_label(label)
        self.room_wall_button.set_tooltip_text(tooltip_text)

    def update_room_user_completions(self):
        self.update_completions(core.chatrooms.completions.copy())

    def update_completions(self, completions):

        # We want to include users for this room only
        if config.sections["words"]["roomusers"]:
            room_users = core.chatrooms.joined_rooms[self.room_name].users
            completions.update(room_users)

        self.chatrooms.message_entry.set_completions(completions)
