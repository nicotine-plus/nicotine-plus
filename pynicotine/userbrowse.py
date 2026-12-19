# SPDX-FileCopyrightText: 2020-2026 Nicotine+ Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import json
import os

from collections.abc import Iterator
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum

from pynicotine.config import config
from pynicotine.core import core
from pynicotine.events import events
from pynicotine.logfacility import log
from pynicotine.shares import PermissionLevel
from pynicotine.slskmessages import (
    AddAllowedResponse,
    ConnectionType,
    FileAttribute,
    FileAttributes,
    Login,
    MessageParser,
    RemoveAllowedResponse,
    SharedFile,
    SharedFileListRequest,
    SharedFileListResponse,
    UploadQueueNotification,
    UserStatus
)
from pynicotine.utils import (
    encode_path,
    human_size,
    humanize,
    safe_path_join
)


class TaskType(StrEnum):
    PROCESS = "process"
    THREAD = "thread"


@dataclass(slots=True, eq=False)
class BrowsedUser:
    username: str
    num_folders: int = 0
    num_files: int = 0
    shared_size: int = 0
    public_folders: dict[str, list[SharedFile]] = field(default_factory=dict[str, list[SharedFile]])
    private_folders: dict[str, list[SharedFile]] = field(default_factory=dict[str, list[SharedFile]])
    saving: bool = False

    def clear(self) -> None:

        self.num_folders = self.num_files = self.shared_size = 0
        self.public_folders.clear()
        self.private_folders.clear()


class UserBrowse:
    __slots__ = ("users", "user_shares_folder", "_task_pools")

    def __init__(self):

        self.users: dict[str, BrowsedUser] = {}
        self.user_shares_folder = os.path.join(config.data_folder_path, "usershares")
        self._task_pools: dict[TaskType, ProcessPoolExecutor | ThreadPoolExecutor] = {}

        for event_name, callback in (
            ("peer-connection-closed", self._peer_connection_error),
            ("peer-connection-error", self._peer_connection_error),
            ("quit", self._quit),
            ("server-login", self._server_login),
            ("shared-file-list-response", self._shared_file_list_response),
            ("shared-file-list-save-failed", self._shared_file_list_save_failed),
            ("shared-file-list-saved", self._shared_file_list_saved)
        ):
            events.connect(event_name, callback)

    def _quit(self) -> None:

        for pool in self._task_pools.values():
            pool.shutdown(cancel_futures=True)

        self._task_pools.clear()
        self.remove_all_users()

    def _server_login(self, msg: Login) -> None:

        if not msg.success:
            return

        for username in self.users:
            core.users.watch_user(username, context="userbrowse")  # Get notified of user status

    def browse_user(self, username: str, path=None, new_request: bool = False, switch_page: bool = True) -> None:
        """Browse a user's shares."""

        if not username:
            return

        local_username = core.users.login_username or config.sections["server"]["login"]

        if username == local_username:
            self.browse_local_shares(path, new_request=new_request, switch_page=switch_page)
            return

        new_request = self._show_user(username, path=path, new_request=new_request, switch_page=switch_page)

        if new_request:
            self.request_user_shares(username)

    def browse_local_shares(
        self, path: str | None = None, permission_level: PermissionLevel | None = None,
        new_request: bool = False, switch_page: bool = True
    ) -> None:
        """Browse your own shares."""

        username = core.users.login_username or config.sections["server"]["login"]

        if not username:
            core.setup()
            return

        new_request = self._show_user(username, path=path, new_request=new_request, switch_page=switch_page)

        if not new_request:
            return

        if permission_level is None:
            # Check our own permission level, and show relevant shares for it
            current_permission_level, _reason = core.shares.check_user_permission(username)
        else:
            current_permission_level = permission_level

        msg = core.shares.compressed_shares.get(current_permission_level)

        def finish_task(future: Future) -> None:
            msg = future.result()
            events.emit_main_thread("shared-file-list-response", msg)

        pool = self._create_task_pool(TaskType.THREAD)
        future = pool.submit(self._run_task_parse_local, username, msg)
        future.add_done_callback(finish_task)

    def remove_user(self, username: str) -> None:

        if username not in self.users:
            return

        self.users.pop(username, None)
        core.send_message_to_network_thread(RemoveAllowedResponse(SharedFileListResponse, username))
        core.users.unwatch_user(username, context="userbrowse")
        events.emit("user-browse-remove-user", username)

    def remove_all_users(self) -> None:
        for username in self.users.copy():
            self.remove_user(username)

    def request_user_shares(self, username: str) -> None:

        if core.users.login_status == UserStatus.OFFLINE:
            events.emit("shared-file-list-failed", username, is_offline=True)
            return

        core.send_message_to_network_thread(
            AddAllowedResponse(msg_class=SharedFileListResponse, response_id=username)
        )
        core.send_message_to_peer(username, SharedFileListRequest())

    def create_user_shares_folder(self) -> str | None:

        folder_path_encoded = encode_path(self.user_shares_folder)

        try:
            if not os.path.isdir(folder_path_encoded):
                os.makedirs(folder_path_encoded)

        except Exception as error:
            log.add(_("Cannot create folder %(path)s: %(error)s"),
                    {"path": self.user_shares_folder, "error": error})
            return None

        return self.user_shares_folder

    def load_shares_list_from_disk(self, file_path: str) -> None:

        username = os.path.basename(file_path)
        self._show_user(username, new_request=True)

        def finish_task(future: Future) -> None:

            try:
                msg = future.result()

            except Exception as error:
                events.emit_main_thread("shared-file-list-failed", username, disk_error=error)
                return

            events.emit_main_thread("shared-file-list-response", msg)

        pool = self._create_task_pool(TaskType.PROCESS)
        future = pool.submit(self._run_task_parse_disk, username, file_path)
        future.add_done_callback(finish_task)

    def save_shares_list_to_disk(self, username: str) -> None:

        browsed_user = self.users.get(username)

        if browsed_user is None:
            return

        if browsed_user.saving:
            return

        file_path = safe_path_join(self.user_shares_folder, username)
        browsed_user.saving = True

        def finish_task(future: Future) -> None:

            error = future.exception()

            if error is not None:
                events.emit_main_thread("shared-file-list-save-failed", username, file_path, error)
                return

            events.emit_main_thread("shared-file-list-saved", username, file_path)

        pool = self._create_task_pool(TaskType.THREAD)
        future = pool.submit(
            self._run_task_save_disk, file_path, browsed_user.public_folders, browsed_user.private_folders
        )
        future.add_done_callback(finish_task)

    def iter_matching_folders(
        self, requested_folder_path: str, browsed_user: BrowsedUser, recurse: bool = False
    ) -> Iterator[tuple[str, list[SharedFile]]]:

        for folders in (browsed_user.public_folders, browsed_user.private_folders):
            for folder_path, files in folders.items():
                if (requested_folder_path != folder_path
                        and not (recurse and folder_path.startswith(f"{requested_folder_path}\\"))):
                    continue

                yield folder_path, files

                if not recurse:
                    return

    def download_file(
        self, username: str, folder_path: str, file_data: SharedFile, download_folder_path: str | None = None
    ) -> None:

        core.downloads.enqueue_download(
            username, virtual_path="\\".join([folder_path, file_data.path]),
            folder_path=download_folder_path, size=file_data.size, file_attributes=file_data.attributes
        )

    def download_folder(
        self, username: str, requested_folder_path: str, download_folder_path: str | None = None,
        recurse: bool = False, check_num_files: bool = True
    ) -> None:

        browsed_user = self.users.get(username)

        if browsed_user is None:
            return

        num_files = 0

        for _folder_path, files in self.iter_matching_folders(
            requested_folder_path, browsed_user=browsed_user, recurse=recurse
        ):
            num_files += len(files)

        if check_num_files and num_files > 1000:
            # Large folder, ask user for confirmation before downloading
            check_num_files = False
            events.emit(
                "download-large-folder", username, requested_folder_path, num_files,
                self.download_folder, (
                    username, requested_folder_path, download_folder_path, recurse, check_num_files
                )
            )
            return

        for folder_path, files in self.iter_matching_folders(
            requested_folder_path, browsed_user=browsed_user, recurse=recurse
        ):
            # Get final download destination
            destination_folder_path = core.downloads.get_folder_destination(
                username, folder_path, root_folder_path=requested_folder_path,
                download_folder_path=download_folder_path)

            for file_data in files:
                core.downloads.enqueue_download(
                    username, virtual_path="\\".join([folder_path, file_data.path]),
                    folder_path=destination_folder_path, size=file_data.size,
                    file_attributes=file_data.attributes
                )

    def upload_file(self, username: str, folder_path: str, basename: str) -> None:
        core.uploads.enqueue_upload(username, virtual_path="\\".join([folder_path, basename]))

    def upload_folder(
        self, username: str, requested_folder_path: str, local_browsed_user: BrowsedUser, recurse: bool = False
    ) -> None:

        if not requested_folder_path or not username:
            return

        for folder_path, files in self.iter_matching_folders(
            requested_folder_path, browsed_user=local_browsed_user, recurse=recurse
        ):
            for file_data in files:
                core.uploads.enqueue_upload(username, virtual_path="\\".join([folder_path, file_data.path]))

    def send_upload_attempt_notification(self, username: str) -> None:
        """Send notification to user when attempting to initiate upload from
        our end."""

        core.send_message_to_peer(username, UploadQueueNotification())

    def show_user_statistics(self, username: str) -> None:

        browsed_user = self.users.get(username)

        if browsed_user is None:
            return

        log.add(_("User %(user)s is sharing %(num_files)s files totaling %(shared_size)s across "
                  "%(num_folders)s folders"), {
            "user": username,
            "num_files": humanize(browsed_user.num_files),
            "shared_size": human_size(browsed_user.shared_size),
            "num_folders": humanize(browsed_user.num_folders)
        }, title=_("User Statistics"))

    @staticmethod
    def get_soulseek_url(username: str, path: str) -> str:

        import urllib.parse
        path = path.replace("\\", "/")
        return "slsk://" + urllib.parse.quote(f"{username}/{path}")

    def open_soulseek_url(self, url: str) -> None:

        if not url.startswith("slsk://"):
            return

        import urllib.parse

        url = urllib.parse.unquote(url.replace("slsk://", "", 1))
        username, _separator, file_path = url.partition("/")
        file_path = file_path.replace("/", "\\")

        self.browse_user(username, path=file_path)

    def _create_task_pool(self, task_type: TaskType) -> ProcessPoolExecutor | ThreadPoolExecutor:

        pool = self._task_pools.get(task_type)

        if pool is None:
            if task_type == TaskType.PROCESS:
                pool = self._task_pools[task_type] = ProcessPoolExecutor(max_workers=1, max_tasks_per_child=1)
            else:
                pool = self._task_pools[task_type] = ThreadPoolExecutor(max_workers=1)

        return pool

    def _show_user(
        self, username: str, path: str | None = None, new_request: bool = False, switch_page: bool = True
    ) -> bool:

        browsed_user = self.users.get(username)

        if browsed_user is None:
            self.users[username] = BrowsedUser(username)
            new_request = True

        elif new_request:
            browsed_user.clear()

        events.emit(
            "user-browse-show-user", username, path=path, new_request=new_request,
            switch_page=switch_page
        )
        core.users.watch_user(username, context="userbrowse")
        return new_request

    @staticmethod
    def _run_task_parse_local(username: str, msg: SharedFileListResponse) -> SharedFileListResponse:

        parser = MessageParser(memoryview(msg.pack()))
        unpacked_msg = msg.unpack(parser)
        unpacked_msg.username = username

        return unpacked_msg

    @staticmethod
    def _run_task_parse_disk(username: str, file_path: str) -> SharedFileListResponse:

        file_path_encoded = encode_path(file_path)
        msg = None

        try:
            # Try legacy format first
            import bz2

            with bz2.BZ2File(file_path_encoded) as file_handle:
                from pynicotine.shares import RestrictedUnpickler
                shares_list = RestrictedUnpickler(file_handle, encoding="utf-8").load()

        except Exception:
            # Try new format
            with open(file_path_encoded, encoding="utf-8") as file_handle:
                shares_list = json.load(file_handle)

        bitrate_key = str(FileAttribute.BITRATE)
        length_key = str(FileAttribute.LENGTH)
        vbr_key = str(FileAttribute.VBR)
        sample_rate_key = str(FileAttribute.SAMPLE_RATE)
        bit_depth_key = str(FileAttribute.BIT_DEPTH)

        for _folder_path, files in shares_list:
            for i, file_data in enumerate(files):
                code = file_data[0]

                if not isinstance(code, int):
                    code = 1

                basename = file_data[1]

                if not isinstance(basename, str):
                    raise TypeError(_("Invalid file name in shares"))

                size = file_data[2]

                if not isinstance(size, int):
                    raise TypeError(_("Invalid file size in shares"))

                attributes = file_data[4]

                if isinstance(attributes, dict):
                    bitrate = attributes.get(bitrate_key)
                    length = attributes.get(length_key)
                    vbr = attributes.get(vbr_key)
                    sample_rate = attributes.get(sample_rate_key)
                    bit_depth = attributes.get(bit_depth_key)
                else:
                    # Legacy attribute list format used for shares lists saved in Nicotine+ 3.2.2 and earlier
                    bitrate = length = vbr = sample_rate = bit_depth = None

                    if len(attributes) == 3:
                        attribute1, attribute2, attribute3 = attributes

                        if attribute3 in {0, 1}:
                            bitrate = attribute1
                            length = attribute2
                            vbr = attribute3

                        elif attribute3 > 1:
                            length = attribute1
                            sample_rate = attribute2
                            bit_depth = attribute3

                    elif len(attributes) == 2:
                        attribute1, attribute2 = attributes

                        if attribute2 in {0, 1}:
                            bitrate = attribute1
                            vbr = attribute2

                        elif attribute1 >= 8000 and attribute2 <= 64:
                            sample_rate = attribute1
                            bit_depth = attribute2

                        else:
                            bitrate = attribute1
                            length = attribute2

                files[i] = SharedFile(
                    code=code,
                    path=basename,
                    size=size,
                    extension=None,
                    attributes=FileAttributes(bitrate, length, vbr, sample_rate, bit_depth)
                )

        msg = SharedFileListResponse(public_folders=shares_list)
        msg.username = username

        return msg

    @staticmethod
    def _run_task_save_disk(
        file_path: str,
        public_folders: dict[str, list[SharedFile]], private_folders: dict[str, list[SharedFile]]
    ) -> None:

        folder_path_encoded = encode_path(os.path.dirname(file_path))

        if not os.path.isdir(folder_path_encoded):
            os.makedirs(folder_path_encoded)

        with open(encode_path(file_path), "w", encoding="utf-8") as file_handle:
            # Dump every folder to the file individually to avoid large memory usage
            json_encoder = json.JSONEncoder(
                check_circular=False, ensure_ascii=False, default=lambda x: x.serialize()
            )
            is_first_item = True

            file_handle.write("[")

            for folders in (public_folders, private_folders):
                for item in folders.items():
                    if is_first_item:
                        is_first_item = False
                    else:
                        file_handle.write(",\n")

                    file_handle.write(json_encoder.encode(item))

            file_handle.write("]")

    def _shared_file_list_saved(self, username: str, file_path: str) -> None:

        browsed_user = self.users.get(username)

        if browsed_user is not None:
            browsed_user.saving = False

        log.add(_("Saved list of shared files for user '%(user)s' to %(dir)s"), {
            "user": username,
            "dir": os.path.dirname(file_path)
        })

    def _shared_file_list_save_failed(self, username: str, file_path: str, error: BaseException) -> None:

        browsed_user = self.users.get(username)

        if browsed_user is not None:
            browsed_user.saving = False

        log.add(_("Cannot save list of shared files to %(filename)s: %(error)s"), {
            "filename": file_path,
            "error": error
        })

    def _peer_connection_error(self, username: str, conn_type: ConnectionType, msgs, is_offline: bool = False) -> None:

        if not msgs:
            return

        if conn_type != ConnectionType.PEER:
            return

        for msg in msgs:
            if isinstance(msg, (SharedFileListRequest, SharedFileListResponse)):
                core.send_message_to_network_thread(
                    RemoveAllowedResponse(msg_class=SharedFileListResponse, response_id=username)
                )
                events.emit("shared-file-list-failed", username, is_offline)
                break

    def _shared_file_list_response(self, msg: SharedFileListResponse) -> None:

        username = msg.username
        browsed_user = self.users.get(username)
        num_folders = len(msg.public_folders) + len(msg.private_folders)
        num_files = 0
        shared_size = 0

        for folders in (msg.public_folders, msg.private_folders):
            for _folder_path, files in folders:
                for file_data in files:
                    shared_size += file_data.size

                num_files += len(files)

        if browsed_user is not None:
            browsed_user.public_folders.update(msg.public_folders)
            browsed_user.private_folders.update(msg.private_folders)
            browsed_user.num_folders = num_folders
            browsed_user.num_files = num_files
            browsed_user.shared_size = shared_size

        core.send_message_to_network_thread(RemoveAllowedResponse(SharedFileListResponse, username))

        core.pluginhandler.user_stats_notification(username, stats={
            "avgspeed": None,
            "files": num_files,
            "dirs": num_folders,
            "shared_size": shared_size,
            "source": "peer"
        })
