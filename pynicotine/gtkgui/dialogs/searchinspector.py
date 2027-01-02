# SPDX-FileCopyrightText: 2027 Nicotine+ Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

from collections import deque

from gi.repository import GObject
from gi.repository import Gtk

from pynicotine.events import events
from pynicotine.gtkgui.application import GTK_API_VERSION
from pynicotine.gtkgui.widgets import clipboard
from pynicotine.gtkgui.widgets import ui
from pynicotine.gtkgui.widgets.dialogs import Dialog
from pynicotine.gtkgui.widgets.popupmenu import PopupMenu
from pynicotine.gtkgui.widgets.treeview import TreeView
from pynicotine.slskmessages import DistribSearch
from pynicotine.slskmessages import FileSearch


class SearchInspector(Dialog):

    def __init__(self, application):

        (
            self.container,
            self.list_container,
            self.pause_button,
            self.pause_icon,
            self.pause_label
        ) = ui.load(scope=self, path="dialogs/searchinspector.ui")

        super().__init__(
            application=application,
            content_box=self.container,
            show_callback=self.on_show,
            close_callback=self.on_close,
            title=_("Incoming Searches"),
            width=600,
            height=525
        )

        self.paused = False
        self.row_id = 0
        self.pending_terms = deque(maxlen=500)

        self.list_view = TreeView(
            application.window, parent=self.list_container,
            columns={
                "term": {
                    "column_type": "text",
                    "title": _("Search Term")
                },

                # Hidden data columns
                "id_data": {
                    "data_type": GObject.TYPE_UINT64,
                    "default_sort_type": "descending",
                    "iterator_key": True
                }
            }
        )

        self.popup_menu = PopupMenu(application, self.list_view.widget)
        self.popup_menu.add_items(
            ("#" + _("_Copy"), self.on_copy_item)
        )

        for event_name, callback in (
            ("file-search-request-distributed", self.file_search_request),
            ("file-search-request-server", self.file_search_request)
        ):
            events.connect(event_name, callback)

    def destroy(self):

        self.popup_menu.destroy()
        self.list_view.destroy()
        self.pending_terms.clear()

        super().destroy()

    def update_widgets(self):

        if self.paused:
            label = _("Resume")
            icon_name = "media-playback-start-symbolic"
        else:
            label = _("Pause")
            icon_name = "media-playback-pause-symbolic"

        icon_args = (Gtk.IconSize.BUTTON,) if GTK_API_VERSION == 3 else ()  # pylint: disable=no-member
        self.pause_label.set_label(label)
        self.pause_button.set_tooltip_text(label)
        self.pause_icon.set_from_icon_name(icon_name, *icon_args)

        if self.paused:
            return

        self.list_view.reset_sort_column()

        if self.list_view.iterators:
            self.list_view.select_row(list(self.list_view.iterators.values())[-1])

    def file_search_request(self, msg: FileSearch | DistribSearch) -> None:

        if self.paused:
            return

        if not self.is_visible():
            self.pending_terms.append(msg.search_term)
            return

        if len(self.list_view.iterators) >= 500:
            self.list_view.remove_row(next(iter(self.list_view.iterators.values())))

        self.row_id += 1
        self.list_view.add_row([msg.search_term, self.row_id], select_row=True)

        if not self.list_container.get_visible():
            self.list_container.set_visible(True)

    def on_copy_item(self, *_args):

        for iterator in self.list_view.get_selected_rows():
            search_term = self.list_view.get_row_value(iterator, "term")
            clipboard.copy_text(search_term)
            return

    def on_pause(self, *_args):
        self.paused = not self.paused
        self.update_widgets()

    def on_clear_searches(self, *_args):
        self.list_view.clear()

    def on_show(self, *_args):

        self.list_view.freeze()

        for search_term in self.pending_terms:
            self.row_id += 1
            self.list_view.add_row([search_term, self.row_id], select_row=True)

        if self.pending_terms and not self.list_container.get_visible():
            self.list_container.set_visible(True)

        self.pending_terms.clear()
        self.list_view.unfreeze()

        self.update_widgets()

    def on_close(self, *_args):

        for iterator in self.list_view.iterators.values():
            search_term = self.list_view.get_row_value(iterator, "term")
            self.pending_terms.append(search_term)

        self.list_view.clear()
        self.list_container.set_visible(False)
        self.row_id = 0
