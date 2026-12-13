# SPDX-FileCopyrightText: 2020-2026 Nicotine+ Contributors
# SPDX-FileCopyrightText: 2016-2018 Mutnick <mutnick@techie.com>
# SPDX-FileCopyrightText: 2016-2017 Michael Labouebe <gfarmerfr@free.fr>
# SPDX-FileCopyrightText: 2008-2011 quinox <quinox@users.sf.net>
# SPDX-FileCopyrightText: 2006-2009 daelstorm <daelstorm@gmail.com>
# SPDX-FileCopyrightText: 2003-2004 Hyriand <hyriand@thegraveyard.org>
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import json
import os
import time

from dataclasses import dataclass, field, fields
from enum import StrEnum
from itertools import islice
from operator import itemgetter
from shlex import shlex
from typing import cast

from pynicotine.config import config
from pynicotine.core import core
from pynicotine.events import StopEventPropagation, events
from pynicotine.logfacility import log
from pynicotine.shares import FileInfo, PermissionLevel
from pynicotine.slskmessages import (
    AddAllowedResponse,
    DistribSearch,
    ExcludedSearchPhrases,
    FileSearch,
    FileSearchResponse,
    Login,
    RemoveAllowedResponse,
    RoomSearch,
    ServerDisconnect,
    UserSearch,
    UserStatus,
    WishlistInterval,
    WishlistSearch,
    increment_token,
    initial_token,
)
from pynicotine.utils import (
    TRANSLATE_PUNCTUATION,
    encode_path,
    human_duration_approx,
    humanize,
    load_file,
    write_file_and_backup,
)


class SearchMode(StrEnum):
    GLOBAL = "global"
    ROOMS = "rooms"
    BUDDIES = "buddies"
    USER = "user"
    WISHLIST = "wishlist"


class ResultFilterMode(StrEnum):
    NONE = "none"
    CUSTOM = "custom"


@dataclass(slots=True, eq=False)
class SearchRequest:
    token: int
    term: str
    term_sanitized: str
    term_transmitted: str
    included_words: list[str]
    excluded_words: list[str]
    mode: SearchMode
    room: str | None = None
    users: list[str] = field(default_factory=list[str])


@dataclass(slots=True, eq=False, kw_only=True)
class WishSearchRequest(SearchRequest):
    auto_search: bool
    filter_mode: ResultFilterMode | str
    time_added: int
    custom_filters: ResultFilters | None = None
    ignored_users: set[str] = field(default_factory=set[str])
    is_ignored: bool = True
    mode: SearchMode = field(init=False, default=SearchMode.WISHLIST)

    @property
    def active_filters(self) -> ResultFilters | None:

        if self.filter_mode == ResultFilterMode.CUSTOM and self.custom_filters is not None:
            return self.custom_filters

        return None

    @property
    def num_enabled_filters(self) -> int:

        if self.filter_mode == ResultFilterMode.CUSTOM and self.custom_filters is not None:
            return self.custom_filters.num_enabled

        return 0

    def serialize(self):

        return {
            "term": self.term,
            "auto_search": self.auto_search,
            "filter_mode": self.filter_mode,
            "time_added": self.time_added,
            "custom_filters": (
                self.custom_filters.serialize()
                if self.custom_filters is not None else []
            ),
            "ignored_users": sorted(self.ignored_users)
        }


@dataclass(slots=True)
class ResultFilters:
    filter_in: str = ""
    filter_out: str = ""
    size: str = ""
    bitrate: str = ""
    slot_available: bool = False
    country: str = ""
    file_type: str = ""
    length: str = ""
    is_public: bool = False

    @property
    def num_enabled(self) -> int:
        return sum(bool(getattr(self, x.name)) for x in fields(self))

    def serialize(self) -> list[str | bool]:

        return [
            self.filter_in,
            self.filter_out,
            self.size,
            self.bitrate,
            self.slot_available,
            self.country,
            self.file_type,
            self.length,
            self.is_public
        ]


class Search:
    __slots__ = ("searches", "excluded_phrases", "wishlist", "wishlist_file_path", "wishlist_interval",
                 "_token", "_own_tokens", "_allow_saving_wishlist", "_wishlist_timer_id")

    SEARCH_HISTORY_LIMIT = 200
    RESULT_FILTER_HISTORY_LIMIT = 50
    REMOVED_SEARCH_CHARACTERS = [
        "!", '"', "#", "$", "%", "&", "'", "(", ")", "*", "+", ",", "-", ".", "/", ":", ";",
        "<", "=", ">", "?", "@", "[", "\\", "]", "^", "_", "`", "{", "|", "}", "~", "–", "—",
        "‐", "’", "“", "”", "…"
    ]
    TRANSLATE_REMOVED_SEARCH_CHARACTERS = str.maketrans(dict.fromkeys(REMOVED_SEARCH_CHARACTERS, " "))

    def __init__(self):

        self.searches: dict[int, SearchRequest] = {}
        self.excluded_phrases: list[str] = []
        self.wishlist: dict[str, WishSearchRequest] = {}
        self.wishlist_file_path = os.path.join(config.data_folder_path, "wishlist.json")
        self.wishlist_interval = 0

        self._token = initial_token()
        self._own_tokens: set[int] = set()
        self._allow_saving_wishlist = False
        self._wishlist_timer_id = None

        for event_name, callback in (
            ("excluded-search-phrases", self._excluded_search_phrases),
            ("file-search-request-distributed", self._file_search_request_distributed),
            ("file-search-request-server", self._file_search_request_server),
            ("file-search-response", self._file_search_response),
            ("quit", self._quit),
            ("server-disconnect", self._server_disconnect),
            ("server-login", self._server_login),
            ("set-wishlist-interval", self._set_wishlist_interval),
            ("start", self._start)
        ):
            events.connect(event_name, callback)

    def _start(self) -> None:

        self._load_wishlist()
        self._allow_saving_wishlist = True

        # Save wishlist every 3 minutes
        events.schedule(delay=180, callback=self._save_wishlist, repeat=True)

    def _quit(self) -> None:

        self._save_wishlist()
        self.remove_all_searches()
        self._allow_saving_wishlist = False

    def _server_login(self, msg: Login) -> None:

        if not msg.success:
            return

        if not config.sections["searches"]["search_results"]:
            log.add_search("Search responses disabled in preferences, ignoring search requests from other users")

    def _server_disconnect(self, _msg: ServerDisconnect) -> None:

        self.excluded_phrases.clear()
        self._own_tokens.clear()

        events.cancel_scheduled(self._wishlist_timer_id)
        self.wishlist_interval = 0

    # Load Wishlist #

    @staticmethod
    def _load_wishlist_file(wishlist_file: str):

        wishlist_file_encoded = encode_path(wishlist_file)

        if not os.path.isfile(wishlist_file_encoded):
            return []

        with open(wishlist_file_encoded, encoding="utf-8") as handle:
            return json.load(handle)

    def _load_wishlist_filters(self, loaded_filters: list[str, bool]) -> ResultFilters | None:

        if not loaded_filters:
            return None

        custom_filters = ResultFilters()
        num_filters = len(loaded_filters)
        filter_in = loaded_filters[0]

        if isinstance(filter_in, str):
            custom_filters.filter_in = filter_in

        if num_filters >= 2:
            filter_out = loaded_filters[1]

            if isinstance(filter_out, str):
                custom_filters.filter_out = filter_out

        if num_filters >= 3:
            size = loaded_filters[2]

            if isinstance(size, str):
                custom_filters.size = size

        if num_filters >= 4:
            bitrate = loaded_filters[3]

            if isinstance(bitrate, str):
                custom_filters.bitrate = bitrate

        if num_filters >= 5:
            slot_available = loaded_filters[4]

            if isinstance(slot_available, bool):
                custom_filters.slot_available = slot_available

        if num_filters >= 6:
            country = loaded_filters[5]

            if isinstance(country, str):
                custom_filters.country = country

        if num_filters >= 7:
            file_type = loaded_filters[6]

            if isinstance(file_type, str):
                custom_filters.file_type = file_type

        if num_filters >= 8:
            length = loaded_filters[7]

            if isinstance(length, str):
                custom_filters.length = length

        if num_filters >= 9:
            is_public = loaded_filters[8]

            if isinstance(is_public, str):
                custom_filters.is_public = is_public

        return custom_filters

    def _load_wishlist(self) -> None:

        items = load_file(self.wishlist_file_path, self._load_wishlist_file)
        current_time = time.time()

        for item in items:
            term = item.get("term")

            if not term:
                continue

            auto_search = item.get("auto_search")

            if not isinstance(auto_search, bool):
                auto_search = True

            filter_mode = item.get("filter_mode")

            if not isinstance(filter_mode, str):
                filter_mode = ResultFilterMode.NONE

            time_added = item.get("time_added")

            if not isinstance(time_added, int):
                time_added = current_time

            loaded_filters = item.get("custom_filters")
            custom_filters = None

            if isinstance(loaded_filters, list):
                custom_filters = self._load_wishlist_filters(loaded_filters)

            ignored_users = item.get("ignored_users")

            if not isinstance(ignored_users, list):
                ignored_users = []

            self._token = increment_token(self._token)
            self._add_wish_search(
                self._token, term,
                auto_search=auto_search,
                filter_mode=filter_mode,
                time_added=time_added,
                custom_filters=custom_filters,
                ignored_users=set(ignored_users)
            )

        for term in reversed(config.sections["server"]["autosearch"]):
            if not isinstance(term, str) or term in self.wishlist:
                continue

            self._token = increment_token(self._token)
            self._add_wish_search(self._token, term)

    # Outgoing Search Requests #

    @staticmethod
    def add_allowed_token(token: int) -> None:
        """Allow parsing search result messages for a search ID."""
        core.send_message_to_network_thread(
            AddAllowedResponse(msg_class=FileSearchResponse, response_id=token))

    @staticmethod
    def remove_allowed_token(token: int) -> None:
        """Disallow parsing search result messages for a search ID."""
        core.send_message_to_network_thread(
            RemoveAllowedResponse(msg_class=FileSearchResponse, response_id=token))

    def do_search(
        self, search_term: str, mode: SearchMode, room: str | None = None, users: list[str] | None = None,
        switch_page: bool = True
    ) -> None:

        # Validate search term and run it through plugins
        search_term, room, users = self._process_search_term(search_term, mode, room, users)

        # Get a new search token
        self._token = increment_token(self._token)
        search = self._add_search(self._token, search_term, mode, room, users)

        if config.sections["searches"]["enable_history"]:
            items = config.sections["searches"]["history"]

            if search.term_sanitized in items:
                items.remove(search.term_sanitized)

            items.insert(0, search.term_sanitized)

            # Clear old items
            del items[self.SEARCH_HISTORY_LIMIT:]
            config.write_configuration()

        events.emit("add-search", search.token, search, switch_page)
        self.send_search_request(search.token)

    def send_search_request(self, token: int) -> None:

        search = self.searches.get(token)

        if search is None:
            return

        if core.users.login_status == UserStatus.OFFLINE:
            events.emit("search-failed", token, is_offline=True)
            return

        self.add_allowed_token(token)

        match search.mode:
            case SearchMode.GLOBAL | SearchMode.WISHLIST:
                self._send_global_search_request(search)

            case SearchMode.ROOMS:
                self._send_rooms_search_request(search)

            case SearchMode.BUDDIES:
                self._send_buddies_search_request(search)

            case SearchMode.USER:
                self._send_peer_search_request(search)

    def remove_search(self, token: int) -> None:

        self.remove_allowed_token(token)
        search = self.searches.get(token)

        if search is None:
            return

        if isinstance(search, WishSearchRequest) and search.term in self.wishlist:
            search.is_ignored = True
        else:
            del self.searches[token]

        events.emit("remove-search", token)

    def remove_all_searches(self) -> None:
        for token in self.searches.copy():
            self.remove_search(token)

    def show_search(self, token: int) -> None:
        events.emit("show-search", token)

    def add_wish(self, wish: str, auto_search: bool = True) -> None:

        if not wish:
            return

        search = self.wishlist.get(wish)

        if search is None:
            # Get a new search token
            self._token = increment_token(self._token)
            search = self._add_wish_search(self._token, wish, auto_search=auto_search)

        events.emit("add-wish", wish, search)

    def rename_wish(self, current_wish: str, new_wish: str) -> None:

        search = self.wishlist.pop(current_wish, None)

        if search is None:
            return

        self.wishlist[new_wish] = search
        search.term = new_wish
        (
            search.term_sanitized,
            search.term_transmitted,
            search.included_words,
            search.excluded_words
        ) = self._sanitize_search_term(new_wish)

        events.emit("rename-wish", current_wish, new_wish, search)

    def set_auto_search_enabled(self, wish, enabled):

        search = self.wishlist.get(wish)

        if search is None:
            return

        search.auto_search = enabled

    def set_custom_filters(
        self, wish, filter_in="", filter_out="", size="", bitrate="", slot_available: bool = False, country="",
        file_type="", length="", is_public: bool = False
    ) -> None:

        search = self.wishlist.get(wish)

        if search is None:
            return

        search.custom_filters = ResultFilters(
            filter_in=filter_in,
            filter_out=filter_out,
            size=size,
            bitrate=bitrate,
            slot_available=slot_available,
            country=country,
            file_type=file_type,
            length=length,
            is_public=is_public
        )
        search.filter_mode = ResultFilterMode.CUSTOM

        events.emit("update-wish-filters", wish, search)

    def set_custom_filters_enabled(self, wish: str, enabled: bool) -> int:

        num_enabled_filters = 0
        search = self.wishlist.get(wish)

        if search is None:
            return num_enabled_filters

        if enabled:
            if search.filter_mode == ResultFilterMode.CUSTOM:
                return num_enabled_filters

            search.filter_mode = ResultFilterMode.CUSTOM

            if search.custom_filters is None:
                search.custom_filters = ResultFilters()
        else:
            if search.filter_mode == ResultFilterMode.NONE:
                return num_enabled_filters

            search.filter_mode = ResultFilterMode.NONE

            if search.custom_filters == ResultFilters():
                search.custom_filters = None

        num_enabled_filters = search.num_enabled_filters

        events.emit("update-wish-filters", wish, search)
        return num_enabled_filters

    def clear_custom_filters(self, wish) -> None:

        search = self.wishlist.get(wish)

        if search is None:
            return

        search.custom_filters = None
        search.filter_mode = ResultFilterMode.NONE

        events.emit("clear-wish-filters", wish, search)

    def clear_ignored_users(self, wish) -> None:

        search = self.wishlist.get(wish)

        if search is None:
            return

        search.ignored_users.clear()

    def remove_wish(self, wish: str) -> None:

        if wish not in self.wishlist:
            return

        search = self.wishlist.pop(wish)

        if search.is_ignored:
            del self.searches[search.token]

        events.emit("remove-wish", wish)

    def is_wish(self, wish: str) -> bool:
        return wish in self.wishlist

    def _add_search(self, token: int, search_term: str, mode: SearchMode, room=None, users=None) -> SearchRequest:

        term_sanitized, term_transmitted, included_words, excluded_words = self._sanitize_search_term(search_term)

        self.searches[token] = search = SearchRequest(
            token=token,
            term=search_term,
            term_sanitized=term_sanitized,
            term_transmitted=term_transmitted,
            included_words=included_words,
            excluded_words=excluded_words,
            mode=mode,
            room=room,
            users=users or []
        )

        return search

    def _add_wish_search(
        self, token: int, search_term: str, auto_search: bool = True,
        filter_mode: ResultFilterMode | str = ResultFilterMode.NONE, time_added=None,
        custom_filters=None, ignored_users=None
    ) -> WishSearchRequest:

        term_sanitized, term_transmitted, included_words, excluded_words = self._sanitize_search_term(search_term)

        self.wishlist[search_term] = self.searches[token] = search = WishSearchRequest(
            token=token,
            term=search_term,
            term_sanitized=term_sanitized,
            term_transmitted=term_transmitted,
            included_words=included_words,
            excluded_words=excluded_words,
            auto_search=auto_search,
            filter_mode=filter_mode,
            time_added=time_added or int(time.time()),
            custom_filters=custom_filters,
            ignored_users=ignored_users or set()
        )

        return search

    def _sanitize_search_term(self, search_term: str) -> tuple[str, str, list[str], list[str]]:

        included_words: list[str] = []
        excluded_words: list[str] = []
        search_term = search_term_transmitted = search_term.strip()

        try:
            lex = shlex(search_term)
            lex.quotes = '"'
            lex.whitespace_split = True
            lex.commenters = ""

            search_term_words = list(lex)

        except ValueError:
            search_term_words = search_term.split()

        # Remove certain special characters from search term
        # SoulseekQt doesn't seem to send search results if such characters are included (July 7, 2020)
        search_term_words_transmitted: list[str] = []

        excluded_char = "-"
        partial_char = "*"
        quotation_char = '"'

        for index, word in enumerate(search_term_words):
            if not word:
                continue

            first_char = word[0]

            if first_char == partial_char and len(word) > 1:
                # Partial word (*erm)
                included_words.append(word[1:].lower())

            elif first_char == excluded_char and len(word) > 1:
                # Excluded word (-word)
                excluded_words.append(word[1:].lower())

            elif first_char == quotation_char and word[-1] == quotation_char and len(word) > 2:
                # Phrase "some words here"
                word = word[1:-1]
                included_words.append(word.lower())

                # Remove problematic characters before appending to outgoing search term
                for inner_word in word.translate(self.TRANSLATE_REMOVED_SEARCH_CHARACTERS).strip().split():
                    search_term_words_transmitted.append(inner_word)

                continue

            else:
                # Remove problematic characters before appending to outgoing search term
                subwords = word.translate(self.TRANSLATE_REMOVED_SEARCH_CHARACTERS).strip().split()
                word = search_term_words[index] = " ".join(x for x in subwords if x)

                if not subwords:
                    continue

                for subword in word.translate(TRANSLATE_PUNCTUATION).strip().split():
                    included_words.append(subword.lower())

            search_term_words_transmitted.append(word)

        sanitized_search_term_transmitted = " ".join(search_term_words_transmitted).strip()

        # Only modify search term if string also contains non-special characters
        if sanitized_search_term_transmitted:
            search_term = " ".join(x for x in search_term_words if x).strip()
            search_term_transmitted = sanitized_search_term_transmitted

        return search_term, search_term_transmitted, included_words, excluded_words

    def _process_search_term(self, search_term: str, mode: SearchMode, room=None, users=None):

        search_term = search_term.strip()

        match mode:
            case SearchMode.GLOBAL:
                feedback = core.pluginhandler.outgoing_global_search_event(search_term)

                if feedback is not None:
                    search_term = feedback[0]

            case SearchMode.ROOMS:
                if not room:
                    room = next(iter(config.defaults["server"]["autojoin"]), None)

                feedback = core.pluginhandler.outgoing_room_search_event(room, search_term)

                if feedback is not None:
                    room, search_term = feedback

            case SearchMode.BUDDIES:
                feedback = core.pluginhandler.outgoing_buddy_search_event(search_term)

                if feedback is not None:
                    search_term = feedback[0]

            case SearchMode.USER:
                if not users:
                    users = [core.users.login_username or config.sections["server"]["login"]]

                feedback = core.pluginhandler.outgoing_user_search_event(users, search_term)

                if feedback is not None:
                    users, search_term = feedback

            case SearchMode.WISHLIST:
                feedback = core.pluginhandler.outgoing_wishlist_search_event(search_term)

                if feedback is not None:
                    search_term = feedback[0]

        return search_term, room, users

    def _send_global_search_request(self, search: SearchRequest) -> None:
        core.send_message_to_server(FileSearch(token=search.token, search_term=search.term_transmitted))

    def _send_rooms_search_request(self, search: SearchRequest) -> None:

        core.send_message_to_server(RoomSearch(
            room_name=search.room,
            token=search.token,
            search_term=search.term_transmitted
        ))

    def _send_buddies_search_request(self, search: SearchRequest) -> None:
        for username in core.buddies.users:
            core.send_message_to_server(UserSearch(
                username=username,
                token=search.token,
                search_term=search.term_transmitted
            ))

    def _send_peer_search_request(self, search: SearchRequest) -> None:

        for username in search.users:
            if username == core.users.login_username:
                self._own_tokens.add(search.token)

            core.send_message_to_server(UserSearch(
                username=username,
                token=search.token,
                search_term=search.term_transmitted
            ))

    def _do_wishlist_search(self, search: SearchRequest) -> None:

        search_term, _room, _users = self._process_search_term(search.term_transmitted, mode=SearchMode.WISHLIST)

        if not search_term:
            return

        log.add_search(_('Searching for wishlist item "%s"'), search_term)

        self.add_allowed_token(search.token)
        core.send_message_to_server(WishlistSearch(token=search.token, search_term=search_term))

    def _do_next_wishlist_search(self) -> None:

        search = None
        nth_search = 0

        # Search for a maximum of 1 item at each search interval
        while nth_search < len(self.wishlist):
            term = next(iter(self.wishlist))
            search = self.wishlist.pop(term)
            self.wishlist[term] = search
            nth_search += 1

            if search.auto_search:
                break

        if search is not None:
            search.is_ignored = False
            self._do_wishlist_search(search)

    def _save_wishlist_callback(self, file_handle) -> None:

        # Dump every transfer to the file individually to avoid large memory usage
        json_encoder = json.JSONEncoder(check_circular=False, ensure_ascii=False)
        is_first_item = True

        file_handle.write("[")

        for search in self.wishlist.values():
            if is_first_item:
                is_first_item = False
            else:
                file_handle.write(",\n")

            file_handle.write(json_encoder.encode(search.serialize()))

        file_handle.write("]")

        config.sections["server"]["autosearch"] = list(self.wishlist)
        config.sections["server"]["autosearch"].reverse()
        config.write_configuration()

    def _save_wishlist(self) -> None:

        if not self._allow_saving_wishlist:
            return

        config.create_data_folder()
        write_file_and_backup(self.wishlist_file_path, self._save_wishlist_callback)

    def _set_wishlist_interval(self, msg: WishlistInterval) -> None:
        """Server code 104."""

        self.wishlist_interval = msg.seconds

        if self.wishlist_interval > 0:
            log.add_search(
                _("Wishlist wait period set to %(duration)s"),
                {"duration": human_duration_approx(self.wishlist_interval)}
            )
            events.cancel_scheduled(self._wishlist_timer_id)
            self._wishlist_timer_id = events.schedule(
                delay=self.wishlist_interval, callback=self._do_next_wishlist_search, repeat=True)

    def _excluded_search_phrases(self, msg: ExcludedSearchPhrases) -> None:
        """Server code 160."""

        if self.excluded_phrases and self.excluded_phrases != msg.phrases:
            log.add_search("Previous list of excluded search phrases: %s", self.excluded_phrases)

        self.excluded_phrases = msg.phrases
        log.add_search(
            ngettext(
                "Server provided %(num_phrases)s excluded search phrase: %(phrases)s",
                "Server provided %(num_phrases)s excluded search phrases: %(phrases)s",
                len(msg.phrases)
            ), {
                "num_phrases": len(msg.phrases),
                "phrases": str(msg.phrases)
            }
        )

    def _file_search_response(self, msg: FileSearchResponse) -> None:
        """Peer code 9."""

        search = self.searches.get(msg.token)
        username = msg.username

        if search is None:
            raise StopEventPropagation()

        if isinstance(search, WishSearchRequest) and username in search.ignored_users:
            raise StopEventPropagation()

        if core.network_filter.is_user_ignored(username):
            raise StopEventPropagation()

        if core.network_filter.is_user_ip_ignored(username, msg.addr.ip):
            raise StopEventPropagation()

    def _file_search_request_server(self, msg: FileSearch) -> None:
        """Server code 26."""

        self._process_search_request(msg.search_term, msg.search_username, msg.token)
        core.pluginhandler.search_request_notification(msg.search_term, msg.search_username, msg.token)

    def _file_search_request_distributed(self, msg: DistribSearch) -> None:
        """Distrib code 3."""

        self._process_search_request(msg.search_term, msg.search_username, msg.token)
        core.pluginhandler.distrib_search_notification(msg.search_term, msg.search_username, msg.token)

    # Incoming Search Requests #

    def _append_file_info(self, file_list: list[FileInfo], fileinfo: FileInfo) -> None:

        file_path = cast("str", fileinfo[0])
        file_path_lower = file_path.lower()
        excluded_phrase = next((phrase for phrase in self.excluded_phrases if phrase in file_path_lower), None)

        # Check if file path contains phrase excluded from the search network
        if excluded_phrase:
            log.add_search(('Excluding file %(file)s from search response because server '
                            'disallowed phrase "%(phrase)s"'), {
                "file": file_path,
                "phrase": excluded_phrase
            })
            return

        file_list.append(fileinfo)

    def _create_file_info_list(
        self, results, max_results: int, permission_level: PermissionLevel
    ) -> tuple[int, list[FileInfo], list[FileInfo]]:
        """Given a list of file indices, retrieve the file information for each index."""

        reveal_buddy_shares = config.sections["transfers"]["reveal_buddy_shares"]
        reveal_trusted_shares = config.sections["transfers"]["reveal_trusted_shares"]
        is_buddy = (permission_level == PermissionLevel.BUDDY)
        is_trusted = (permission_level == PermissionLevel.TRUSTED)

        fileinfos: list[FileInfo] = []
        private_fileinfos: list[FileInfo] = []
        num_fileinfos = 0

        public_files = core.shares.share_dbs["public_files"]
        buddy_files = core.shares.share_dbs["buddy_files"]
        trusted_files = core.shares.share_dbs["trusted_files"]

        for index in islice(results, min(len(results), max_results)):
            file_path = core.shares.file_path_index[index]

            if file_path in public_files:
                self._append_file_info(fileinfos, public_files[file_path])
                continue

            if (is_buddy or reveal_buddy_shares) and file_path in buddy_files:
                fileinfo = buddy_files[file_path]

                if is_buddy:
                    self._append_file_info(fileinfos, fileinfo)
                else:
                    self._append_file_info(private_fileinfos, fileinfo)
                continue

            if (is_trusted or reveal_trusted_shares) and file_path in trusted_files:
                fileinfo = trusted_files[file_path]

                if is_trusted:
                    self._append_file_info(fileinfos, fileinfo)
                else:
                    self._append_file_info(private_fileinfos, fileinfo)

        results.clear()

        if fileinfos:
            fileinfos.sort(key=itemgetter(0))

        if private_fileinfos:
            private_fileinfos.sort(key=itemgetter(0))

        num_fileinfos = len(fileinfos) + len(private_fileinfos)
        return num_fileinfos, fileinfos, private_fileinfos

    @staticmethod
    def _update_search_results(results, word_indices, excluded: bool = False):
        """Updates the search result list with indices for a new word."""

        if not word_indices:
            if excluded:
                # We don't care if an excluded word doesn't exist in our DB
                return results

            # Included word does not exist in our DB, no results
            return set()

        if results is None:
            if excluded:
                # No results yet, but word is excluded. Bail.
                return set()

            # First match for included word, return results
            return set(word_indices)

        if excluded:
            # Remove results for excluded word
            results.difference_update(word_indices)
        else:
            # Only retain common results for all words so far
            results.intersection_update(word_indices)

        return results

    def _create_search_result_list(
        self, included_words: set[str], excluded_words: set[str], partial_words: set[str],
        max_results: int, word_index: dict[str, list[int]]
    ):
        """Returns a list of common file indices for each word in a search
        term."""

        for word in included_words:
            if word not in word_index:
                # No results
                return None

        start_word = next(iter(included_words), None)

        if not start_word:
            # Require at least one complete word to return results. Matches official clients.
            return None

        results = None
        has_single_word = (len(included_words) + len(excluded_words) + len(partial_words) == 1)
        included_words.discard(start_word)

        # Included search words (e.g. hello)
        start_results = word_index[start_word]

        if has_single_word:
            # Attempt to avoid large memory usage if someone searches for e.g. "flac"
            start_results = start_results[:max_results]

        results = self._update_search_results(results, start_results)

        for included_word in included_words:
            results = self._update_search_results(results, word_index[included_word])

            if not results:
                return None

        # Partial search words (e.g. *ello)
        for partial_word in partial_words:
            partial_word_len = len(partial_word)
            partial_results = set()

            for complete_word in word_index:
                if len(complete_word) < partial_word_len or not complete_word.endswith(partial_word):
                    continue

                indices = {i for i in word_index[complete_word] if i in results}

                if indices:
                    partial_results.update(indices)

            if not partial_results:
                return None

            results = self._update_search_results(results, partial_results)

            if not results:
                return None

        # Excluded search words (e.g. -hello)
        if results:
            for excluded_word in excluded_words:
                if excluded_word not in word_index:
                    continue

                results = self._update_search_results(results, word_index[excluded_word], excluded=True)

                if not results:
                    return None

        if not results:
            return None

        return results

    def _process_search_request(self, search_term: str, username: str, token: int) -> None:
        """This section is accessed every time a search request arrives,
        several times per second.

        Please keep it as optimized and memory sparse as possible!
        """

        if not search_term:
            return

        if not config.sections["searches"]["search_results"]:
            # Don't return _any_ results when this option is disabled
            return

        if core.uploads.pending_shutdown:
            # Don't return results when waiting to quit after finishing uploads
            return

        local_username = core.users.login_username

        if username == local_username:
            if token not in self._own_tokens:
                # We shouldn't send a search response if we initiated the search
                # request, unless we're specifically searching our own username
                return

            self._own_tokens.discard(token)

        max_results = config.sections["searches"]["maxresults"]

        if max_results <= 0:
            return

        if len(search_term) < config.sections["searches"]["min_search_chars"]:
            # Don't send search response if search term contains too few characters
            return

        permission_level, _reject_reason = core.shares.check_user_permission(username)

        if permission_level == PermissionLevel.BANNED:
            return

        if "words" not in core.shares.share_dbs:
            return

        word_index = core.shares.share_dbs["words"]
        original_search_term = search_term
        search_term = search_term.lower()

        # Extract included/excluded/partial words from search term
        excluded_words: set[str] = set()
        partial_words: set[str] = set()

        excluded_char = "-"
        partial_char = "*"

        if excluded_char in search_term or partial_char in search_term:
            for word in search_term.split():
                if not word:
                    continue

                first_char = word[0]

                if first_char == excluded_char:
                    excluded_words.update(word.translate(TRANSLATE_PUNCTUATION).split())

                elif first_char == partial_char:
                    partial_words.update(word.translate(TRANSLATE_PUNCTUATION).split())

        # Strip punctuation
        search_term = search_term.translate(TRANSLATE_PUNCTUATION).strip()
        included_words = (set(search_term.split()) - excluded_words - partial_words)

        # Find common file matches for each word in search term
        results = self._create_search_result_list(
            included_words, excluded_words, partial_words, max_results, word_index)

        if not results:
            return

        # Get file information for each file index in result list
        num_results, fileinfos, private_fileinfos = self._create_file_info_list(
            results, max_results, permission_level)

        if not num_results:
            return

        core.send_message_to_peer(username, FileSearchResponse(
            search_username=local_username,
            token=token,
            slot_available=core.uploads.is_new_upload_accepted(),
            upload_speed=core.uploads.upload_speed,
            num_queued_uploads=core.uploads.get_upload_queue_size(username),
            public_shares=fileinfos,
            private_shares=private_fileinfos
        ))

        log.add_search(
            ngettext(
                'User %(user)s is searching for "%(query)s", found %(num)s result',
                'User %(user)s is searching for "%(query)s", found %(num)s results',
                num_results
            ), {
                "user": username,
                "query": original_search_term,
                "num": humanize(num_results)
            }
        )
