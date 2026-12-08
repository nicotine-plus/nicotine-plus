# SPDX-FileCopyrightText: 2020-2026 Nicotine+ Contributors
# SPDX-FileCopyrightText: 2016-2017 Michael Labouebe <gfarmerfr@free.fr>
# SPDX-FileCopyrightText: 2008-2011 quinox <quinox@users.sf.net>
# SPDX-FileCopyrightText: 2007 gallows <g4ll0ws@gmail.com>
# SPDX-FileCopyrightText: 2006-2009 daelstorm <daelstorm@gmail.com>
# SPDX-FileCopyrightText: 2003-2004 Hyriand <hyriand@thegraveyard.org>
# SPDX-License-Identifier: GPL-3.0-or-later

from gi.repository import GLib

from pynicotine.config import config
from pynicotine.core import core
from pynicotine.events import events
from pynicotine.gtkgui.application import GTK_API_VERSION
from pynicotine.gtkgui.popovers.commandhelp import CommandHelp
from pynicotine.gtkgui.widgets import ui
from pynicotine.gtkgui.widgets.combobox import ComboBox
from pynicotine.gtkgui.widgets.iconnotebook import IconNotebook
from pynicotine.gtkgui.widgets.popupmenu import PopupMenu
from pynicotine.gtkgui.widgets.popupmenu import UserPopupMenu
from pynicotine.gtkgui.widgets.dialogs import OptionDialog
from pynicotine.gtkgui.widgets.textentry import MessageEntry
from pynicotine.gtkgui.widgets.textentry import TextSearchBar
from pynicotine.gtkgui.widgets.textview import ChatView
from pynicotine.gtkgui.widgets.theme import add_css_class
from pynicotine.logfacility import log
from pynicotine.slskmessages import MentionType
from pynicotine.slskmessages import MessageType
from pynicotine.slskmessages import UserStatus


class PrivateChats(IconNotebook):

    def __init__(self, window):

        super().__init__(
            window,
            parent=window.private_content,
            parent_page=window.private_page,
            switch_page_callback=self.on_switch_chat,
            reorder_page_callback=self.on_reordered_page
        )

        self.page = window.private_page
        self.page.id = "private"
        self.toolbar = window.private_toolbar
        self.toolbar_start_content = window.private_title
        self.toolbar_end_content = window.private_end
        self.toolbar_default_widget = window.private_entry

        self.message_entry = MessageEntry(
            window.application,
            command_callback=core.pluginhandler.trigger_private_chat_command_event,
            send_message_callback=core.privatechat.send_message,
            enable_spell_check=config.sections["ui"]["spellcheck"],
            enable_tab_completion=config.sections["words"]["tab"],
            enable_completion_popup=config.sections["words"]["dropdown"],
            min_completion_key_length=config.sections["words"]["characters"]
        )
        self.username_combobox = ComboBox(
            container=window.private_entry_container, has_entry=True, has_dropdown=False,
            entry=window.private_entry, visible=True
        )
        self.command_help = None
        self.highlighted_users = {}

        for event_name, callback in (
            ("clear-private-messages", self.clear_messages),
            ("echo-private-message", self.echo_private_message),
            ("message-user", self.message_user),
            ("private-chat-completions", self.update_completions),
            ("private-chat-show-user", self.show_user),
            ("private-chat-remove-user", self.remove_user),
            ("quit", self.quit),
            ("server-disconnect", self.server_disconnect),
            ("server-login", self.server_login),
            ("start", self.start),
            ("user-status", self.user_status)
        ):
            events.connect(event_name, callback)

        self.freeze()

    def start(self):

        self.unfreeze()

        for username in self.window.application.chat_history.list_view.iterators:
            self.username_combobox.append(username)

    def quit(self):
        self.freeze()

    def destroy(self):

        self.message_entry.destroy()
        self.username_combobox.destroy()

        if self.command_help is not None:
            self.command_help.destroy()

        super().destroy()

    def on_focus(self, *_args):

        if self.window.current_page_id != self.window.private_page.id:
            return True

        if self.get_n_pages():
            return True

        if self.window.private_entry.is_sensitive():
            self.window.private_entry.grab_focus()
            return True

        return False

    def on_remove_all_pages(self, *_args):
        core.privatechat.remove_all_users()

    def on_restore_removed_page(self, page_args):
        username, = page_args
        core.privatechat.show_user(username)

    def on_reordered_page(self, *_args):

        tab_order = {}

        for username, tab in self.pages.items():
            tab_position = self.page_num(tab.container)
            tab_order[tab_position] = username

        config.sections["privatechat"]["users"] = [username for tab_index, username in sorted(tab_order.items())]

    def on_switch_chat(self, _notebook, page, _page_num):

        if self.window.current_page_id != self.window.private_page.id:
            return

        for username, tab in self.pages.items():
            if tab.container != page:
                continue

            self.message_entry.set_parent(tab.message_entry_container, tab.chat_view, username)
            tab.update_room_user_completions()

            if self.command_help is None:
                self.command_help = CommandHelp(window=self.window, interface="private_chat")

            self.command_help.set_menu_button(tab.help_button)

            if not tab.loaded:
                tab.load()

            # Remove highlight if selected tab belongs to a user in the list of highlights
            self.unhighlight_user(username)
            break

    def on_get_private_chat(self, *_args):

        username = self.window.private_entry.get_text().strip()

        if not username:
            return

        self.window.private_entry.set_text("")
        core.privatechat.show_user(username)

    def clear_messages(self, username):

        page = self.pages.get(username)

        if page is not None:
            page.chat_view.clear()

    def clear_notifications(self):

        if self.window.current_page_id != self.window.private_page.id:
            return

        page = self.get_current_page()

        for username, tab in self.pages.items():
            if tab.container == page:
                # Remove highlight
                self.unhighlight_user(username)
                break

    def user_status(self, msg):

        username = msg.username
        page = self.pages.get(username)

        if page is not None:
            self.set_user_status(page.container, username, msg.status)
            page.chat_view.update_user_tag(username)

        if username == core.users.login_username:
            for page in self.pages.values():
                # We've enabled/disabled away mode, update our username color in all chats
                page.chat_view.update_user_tag(username)

    def show_user(self, username, switch_page=True, remembered=False):

        if username not in self.pages:
            self.pages[username] = page = PrivateChat(self, username)
            tab_position = -1 if remembered else 0

            self.insert_page(
                page.container, username, focus_callback=page.on_focus, close_callback=page.on_close,
                username=username, position=tab_position
            )
            page.set_label(self.get_tab_label_inner(page.container))

        if switch_page:
            self.set_current_page(self.pages[username].container)
            self.window.change_main_page(self.window.private_page)

    def remove_user(self, username):

        page = self.pages.get(username)

        if page is None:
            return

        if page.container == self.get_current_page():
            self.message_entry.set_parent(None)

            if self.command_help is not None:
                self.command_help.set_menu_button(None)

        page.clear()
        self.remove_page(page.container, page_args=(username,))
        del self.pages[username]
        page.destroy()

        self.message_entry.clear_unsent_message(username)

    def highlight_user(self, username, mention_type, mention_keyword):

        if not username:
            return

        self.highlighted_users[username] = (mention_type, mention_keyword)
        self.window.update_title()
        self.window.application.tray_icon.update()

    def unhighlight_user(self, username):

        if username not in self.highlighted_users:
            return

        del self.highlighted_users[username]
        self.window.update_title()
        self.window.application.tray_icon.update()

    def echo_private_message(self, username, text, message_type):

        page = self.pages.get(username)

        if page is not None:
            page.echo_private_message(text, message_type)

    def message_user(self, msg, **_unused):

        page = self.pages.get(msg.username)

        if page is not None:
            page.message_user(msg)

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

    def server_login(self, msg):

        if not msg.success:
            return

        page = self.get_current_page()
        self.message_entry.set_sensitive(True)

        for tab in self.pages.values():
            if tab.container == page:
                tab.on_focus()
                break

    def server_disconnect(self, *_args):

        self.message_entry.set_sensitive(False)

        for username, page in self.pages.items():
            page.server_disconnect()
            self.set_user_status(page.container, username, UserStatus.OFFLINE)


class PrivateChat:

    def __init__(self, chats, username):

        (
            self.chat_view_container,
            self.container,
            self.help_button,
            self.log_toggle,
            self.message_entry_container,
            self.search_bar
        ) = ui.load(scope=self, path="privatechat.ui")

        self.username = username
        self.chats = chats
        self.window = chats.window

        self.loaded = False
        self.offline_message = False

        self.chat_view = ChatView(
            self.chat_view_container, message_entry=self.chats.message_entry, editable=False,
            horizontal_margin=10, vertical_margin=5, pixels_below_lines=2,
            username_event=self.username_event
        )

        # Text Search
        self.search_bar = TextSearchBar(
            self.chat_view.widget, self.search_bar,
            controller_widget=self.container, focus_widget=self.chats.message_entry,
            placeholder_text=_("Search chat log…")
        )

        self.log_toggle.set_active(username in config.sections["logging"]["private_chats"])
        self.toggle_chat_buttons()

        if GTK_API_VERSION >= 4:
            inner_button = next(iter(self.help_button))
            add_css_class(widget=inner_button, css_class="image-button")

        self.popup_menu_user_chat = UserPopupMenu(
            self.window.application, parent=self.chat_view.widget, connect_events=False,
            username=username, tab_name="privatechat"
        )
        self.popup_menu_user_tab = UserPopupMenu(
            self.window.application, callback=self.on_popup_menu_user, username=username,
            tab_name="privatechat"
        )

        for menu in (self.popup_menu_user_chat, self.popup_menu_user_tab):
            menu.add_items(
                ("", None),
                ("#" + _("Close All Tabs…"), self.on_close_all_tabs),
                ("#" + _("_Close Tab"), self.on_close)
            )

        self.popup_menu = PopupMenu(self.window.application, self.chat_view.widget, self.on_popup_menu_chat)
        self.popup_menu.add_items(
            ("#" + _("Find…"), self.on_find_chat_log),
            ("", None),
            ("#" + _("Copy"), self.chat_view.on_copy_text),
            ("#" + _("Copy Link"), self.chat_view.on_copy_link),
            ("#" + _("Copy All"), self.chat_view.on_copy_all_text),
            ("", None)
        )
        if not self.window.application.isolated_mode:
            self.popup_menu.add_items(
                ("#" + _("View Chat Log"), self.on_view_chat_log)
            )
        self.popup_menu.add_items(
            ("#" + _("Delete Chat Log…"), self.on_delete_chat_log),
            ("", None),
            ("#" + _("Clear Message View"), self.chat_view.on_clear_all_text),
            ("", None),
            (">" + _("User Actions"), self.popup_menu_user_tab),
        )

        self.popup_menus = (self.popup_menu, self.popup_menu_user_chat, self.popup_menu_user_tab)

        self.prepend_old_messages()

    def load(self):
        GLib.idle_add(self.read_private_log_finished)
        self.loaded = True

    def read_private_log_finished(self):

        if not hasattr(self, "chat_view"):
            # Tab was closed
            return

        self.chat_view.scroll_bottom()
        self.chat_view.auto_scroll = True

    def prepend_old_messages(self):

        log_lines = log.read_log(
            folder_path=log.private_chat_folder_path,
            basename=self.username,
            num_lines=config.sections["logging"]["readprivatelines"]
        )

        if not log_lines:
            return

        self.chat_view.prepend_log_lines(log_lines, login_username=config.sections["server"]["login"])

    def server_disconnect(self):
        self.offline_message = False
        self.chat_view.update_user_tags()

    def clear(self):
        self.chat_view.clear()
        self.chats.unhighlight_user(self.username)

    def destroy(self):

        for menu in self.popup_menus:
            menu.destroy()

        self.chat_view.destroy()
        self.search_bar.destroy()
        self.__dict__.clear()

    def set_label(self, label):
        self.popup_menu_user_tab.set_parent(label)

    def on_popup_menu_chat(self, menu, _widget):

        self.popup_menu_user_tab.toggle_user_items()

        menu.actions[_("Copy")].set_enabled(self.chat_view.get_has_selection())
        menu.actions[_("Copy Link")].set_enabled(bool(self.chat_view.get_url_for_current_pos()))

    def on_popup_menu_user(self, _menu, _widget):
        self.popup_menu_user_tab.toggle_user_items()

    def toggle_chat_buttons(self):
        self.log_toggle.set_visible(not config.sections["logging"]["privatechat"])

    def on_log_toggled(self, *_args):

        if not self.log_toggle.get_active():
            if self.username in config.sections["logging"]["private_chats"]:
                config.sections["logging"]["private_chats"].remove(self.username)
            return

        if self.username not in config.sections["logging"]["private_chats"]:
            config.sections["logging"]["private_chats"].append(self.username)

    def on_find_chat_log(self, *_args):
        self.search_bar.set_visible(True)

    def on_view_chat_log(self, *_args):
        log.open_log(log.private_chat_folder_path, self.username)

    def on_delete_chat_log_response(self, *_args):

        if not self.__dict__:
            # Tab was closed
            return

        log.delete_log(log.private_chat_folder_path, self.username)
        self.chats.window.application.chat_history.remove_user(self.username)
        self.chats.username_combobox.remove_id(self.username)
        self.chat_view.clear()

    def on_delete_chat_log(self, *_args):

        OptionDialog(
            application=self.window.application,
            title=_("Delete Logged Messages?"),
            message=_("Do you really want to permanently delete all logged messages for this user?"),
            buttons=[
                ("cancel", _("_Cancel")),
                ("ok", _("Delete"))
            ],
            destructive_response_id="ok",
            callback=self.on_delete_chat_log_response
        ).present()

    def _show_notification(self, text, mention_type, mention_keyword):

        is_buddy = (self.username in core.buddies.users)

        self.chats.request_tab_changed(self.container, is_important=is_buddy or mention_type != MentionType.NONE)

        if mention_type == MentionType.SELF:
            log.add(_("%(user)s mentioned you in a private message") % {"user": self.username})

        elif mention_type == MentionType.KEYWORD:
            log.add(_("Keyword %(keyword)s mentioned by %(user)s in private") % {
                "keyword": mention_keyword,
                "user": self.username
            })

        if (self.chats.get_current_page() == self.container
                and self.window.current_page_id == self.window.private_page.id and self.window.is_active()):
            # Don't show notifications if the chat is open and the window is in use
            return

        # Update tray icon and show urgency hint
        self.chats.highlight_user(self.username, mention_type, mention_keyword)

        if config.sections["notifications"]["notification_popup_private_mention"]:
            if mention_type == MentionType.SELF:
                core.notifications.show_private_chat_notification(
                    self.username, text,
                    title=_("Mentioned by %(user)s in Private") % {"user": self.username}
                )
                return

            if mention_type == MentionType.KEYWORD:
                core.notifications.show_private_chat_notification(
                    self.username, text,
                    title=_("Keyword %(keyword)s Mentioned by %(user)s in Private") % {
                        "keyword": mention_keyword,
                        "user": self.username
                    }
                )
                return

        if config.sections["notifications"]["notification_popup_private_message"]:
            core.notifications.show_private_chat_notification(
                self.username, text,
                title=_("Private Message from %(user)s") % {"user": self.username}
            )

    def message_user(self, msg):

        is_outgoing_message = (msg.message_id is None)
        is_new_message = msg.is_new_message
        message_type = msg.message_type
        mention_type = msg.mention_type
        mention_keyword = msg.mention_keyword

        username = msg.username
        tag_username = (core.users.login_username if is_outgoing_message else username)

        timestamp = msg.timestamp if not is_new_message else None
        timestamp_format = config.sections["logging"]["private_timestamp"]
        message = msg.message

        if not is_outgoing_message:
            self._show_notification(message, mention_type, mention_keyword)

        if not is_outgoing_message and not is_new_message:
            if not self.offline_message:
                self.chat_view.add_line(
                    _("* Messages sent while you were offline"), message_type=MessageType.HILITE,
                    timestamp_format=timestamp_format
                )
                self.offline_message = True

        else:
            self.offline_message = False

        if mention_type != MentionType.NONE:
            message_type = MessageType.HILITE

        self.chat_view.add_line(
            message, message_type=message_type, timestamp=timestamp, timestamp_format=timestamp_format,
            username=tag_username
        )
        self.chats.window.application.chat_history.update_user(username, message)
        self.chats.username_combobox.append(username)

    def echo_private_message(self, message, message_type):

        if message_type != MessageType.COMMAND:
            timestamp_format = config.sections["logging"]["private_timestamp"]
        else:
            timestamp_format = None

        self.chat_view.add_line(message, message_type=message_type, timestamp_format=timestamp_format)

    def username_event(self, pos_x, pos_y, username):

        self.popup_menu_user_chat.update_model()
        self.popup_menu_user_chat.set_user(username)
        self.popup_menu_user_chat.toggle_user_items()
        self.popup_menu_user_chat.popup(pos_x, pos_y)

    def update_tags(self):
        self.chat_view.update_tags()

    def on_focus(self, *_args):

        if self.window.current_page_id == self.window.private_page.id:
            widget = self.chats.message_entry if self.chats.message_entry.get_sensitive() else self.chat_view
            widget.grab_focus()

        return True

    def on_close(self, *_args):
        core.privatechat.remove_user(self.username)

    def on_close_all_tabs(self, *_args):
        self.chats.remove_all_pages()

    def update_room_user_completions(self):
        self.update_completions(core.privatechat.completions.copy())

    def update_completions(self, completions):

        # Tab-complete the recipient username
        completions.add(self.username)

        self.chats.message_entry.set_completions(completions)
