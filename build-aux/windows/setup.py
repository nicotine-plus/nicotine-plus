#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2021-2026 Nicotine+ Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

import glob
import os
import platform
import subprocess
import sys
import tempfile

from typing import Callable
from typing import TypeVar

# Always use ldd instead of patchelf to find dependencies on Linux
os.environ["CX_FREEZE_BIND"] = ""           # noqa: E402

from cx_Freeze import Executable, setup     # pylint: disable=import-error
from cx_Freeze.hooks import _gi_ as gi      # pylint: disable=import-private-name

# pylint: disable=duplicate-code

_T = TypeVar("_T")


class DummyHook:
    pass


# Disable cx_Freeze's gi hook, since it conflicts with our script
gi.Hook = DummyHook

if sys.platform == "win32":
    SYS_BASE_PATH = sys.prefix
    LIB_PATH = os.path.join(SYS_BASE_PATH, "bin")
    UNAVAILABLE_MODULES = [
        "fcntl", "grp", "posix", "pwd", "readline", "resource", "syslog", "termios"
    ]
    ZIP_INCLUDE_PACKAGES = ["*"]
    ICON_NAME = "icon.ico"

elif sys.platform == "darwin":
    SYS_BASE_PATH = sys.prefix
    LIB_PATH = os.path.join(SYS_BASE_PATH, "lib")
    UNAVAILABLE_MODULES = ["msvcrt", "nt", "nturl2path", "winreg", "winsound"]
    ZIP_INCLUDE_PACKAGES = ["*"]
    ICON_NAME = "icon.icns"

else:
    SYS_BASE_PATH = sys.prefix
    LIB_PATH = os.path.join(SYS_BASE_PATH, "lib")
    UNAVAILABLE_MODULES = ["msvcrt", "nt", "nturl2path", "winreg", "winsound"]
    ZIP_INCLUDE_PACKAGES = []
    ICON_NAME = "icon.svg"

TEMP_PATH = tempfile.mkdtemp()
CURRENT_PATH = os.path.dirname(os.path.abspath(__file__))
BUILD_PATH = os.path.join(CURRENT_PATH, "build")
PROJECT_PATH = os.path.abspath(os.path.join(CURRENT_PATH, "..", ".."))
sys.path.insert(0, PROJECT_PATH)

import pynicotine  # noqa: E402  # pylint: disable=import-error,wrong-import-position

PACKAGE_NAME = "nicotine-plus"
SCRIPT_NAME = "nicotine"
MODULE_NAME = "pynicotine"
FULL_NAME = f"{pynicotine.__application_name__}-{pynicotine.__version__}-{platform.machine().lower()}"
MANIFEST_NAME = os.path.join(CURRENT_PATH, f"{SCRIPT_NAME}.manifest") if sys.platform == "win32" else None

# Include (almost) all standard library modules for plugins
EXCLUDED_MODULES = UNAVAILABLE_MODULES + [
    f"{MODULE_NAME}.plugins.examplars", f"{MODULE_NAME}.tests",
    "ctypes.test", "ensurepip", "idlelib", "pip", "pydoc", "pydoc_data",
    "tkinter", "turtle", "turtledemo", "unittest.test", "venv", "zoneinfo"
]
INCLUDED_MODULES = [MODULE_NAME, "gi"] + list(
    # pylint: disable=no-member
    {module for module in sys.stdlib_module_names if not module.startswith("_")}.difference(EXCLUDED_MODULES)
)

include_files: list[tuple[str, str]] = []


def process_files(
    folder_path: str, callback: Callable[[str, str, _T], None], callback_data: _T = None,
    starts_with: tuple[str, ...] | str | None = None, ends_with: tuple[str, ...] | str | None = None,
    recursive: bool = False
) -> None:

    for full_path in glob.glob(os.path.join(folder_path, "**"), recursive=recursive):
        short_path = os.path.relpath(full_path, folder_path)

        if starts_with and not short_path.startswith(starts_with):
            continue

        if ends_with and not short_path.endswith(ends_with):
            continue

        callback(full_path, short_path, callback_data)


def add_file(file_path: str, output_path: str) -> None:
    include_files.append((file_path, output_path))


def _add_files_callback(full_path: str, short_path: str, output_path: str) -> None:
    add_file(full_path, os.path.join(output_path, short_path))


def add_files(
    folder_path: str, output_path: str,
    starts_with: str | tuple[str, ...] | None = None,
    ends_with: str | None = None, recursive: bool = False
) -> None:

    process_files(
        folder_path, _add_files_callback, callback_data=output_path,
        starts_with=starts_with, ends_with=ends_with, recursive=recursive
    )


def add_pixbuf_loaders() -> None:

    pixbuf_loaders_path = os.path.join(SYS_BASE_PATH, "lib/gdk-pixbuf-2.0/2.10.0/loaders")
    loader_extension = "dll" if sys.platform == "win32" else "so"
    image_formats = ["bmp", "gif"]

    if sys.platform == "win32":
        image_formats += ["webp"]

    for image_format in image_formats:
        basename = f"libpixbufloader-{image_format}"
        output_name = f"libpixbufloader-{image_format}.{loader_extension}"

        if sys.platform in {"darwin", "win32"}:
            output_path = os.path.join("lib", output_name)
        else:
            output_path = os.path.join("lib", "gi", output_name)

        add_file(
            file_path=os.path.realpath(os.path.join(pixbuf_loaders_path, f"{basename}.{loader_extension}")),
            output_path=output_path
        )


def _add_typelibs_callback(full_path: str, short_path: str, _callback_data: None = None) -> None:

    from xml.etree import ElementTree

    ElementTree.register_namespace("", "http://www.gtk.org/introspection/core/1.0")
    ElementTree.register_namespace("c", "http://www.gtk.org/introspection/c/1.0")
    ElementTree.register_namespace("glib", "http://www.gtk.org/introspection/glib/1.0")

    temp_file_gir = os.path.join(TEMP_PATH, short_path)
    temp_file_typelib = os.path.join(TEMP_PATH, short_path.replace(".gir", ".typelib"))

    with open(temp_file_gir, "w", encoding="utf-8") as temp_file_handle, \
         open(full_path, "r", encoding="utf-8") as real_file_handle:
        xml = ElementTree.fromstring(real_file_handle.read())

        for namespace in xml.findall(".//{*}namespace[@shared-library]"):
            paths: list[str] = []

            for path in namespace.attrib["shared-library"].split(","):
                basename = os.path.basename(path)

                if sys.platform == "darwin":
                    updated_path = os.path.join("@executable_path", "lib", basename)
                    add_file(file_path=os.path.join(LIB_PATH, basename), output_path=os.path.join("lib", basename))

                elif sys.platform == "win32":
                    updated_path = path
                    add_file(file_path=os.path.join(LIB_PATH, basename), output_path=os.path.join("lib", basename))

                else:
                    updated_path = path
                    add_file(
                        file_path=os.path.join(LIB_PATH, basename), output_path=os.path.join("lib", "gi", basename)
                    )

                paths.append(updated_path)

            namespace.attrib["shared-library"] = ",".join(paths)

        data = ElementTree.tostring(xml, encoding="unicode")
        temp_file_handle.write(data)

    subprocess.check_call(["g-ir-compiler", f"--output={temp_file_typelib}", temp_file_gir])


def add_typelibs() -> None:

    required_typelibs = [
        "Adw-",
        "Gtk-4",
        "Gio-",
        "Gdk-4",
        "GLib-",
        "Graphene-",
        "Gsk-",
        "HarfBuzz-",
        "Pango-",
        "PangoCairo-",
        "GObject-",
        "GdkPixbuf-",
        "cairo-",
        "GModule-",
        "freetype2-"
    ]

    if sys.platform == "win32":
        required_typelibs += [
            "GdkWin32-4",
            "GioWin32-",
            "GLibWin32-",
            "win32-"
        ]
    else:
        required_typelibs += [
            "GioUnix-",
            "GLibUnix-"
        ]

    required_typelibs = tuple(required_typelibs)

    process_files(
        folder_path=os.path.join(SYS_BASE_PATH, "share/gir-1.0"),
        callback=_add_typelibs_callback, starts_with=required_typelibs, ends_with=".gir"
    )
    add_files(
        folder_path=TEMP_PATH, output_path="lib/typelibs",
        starts_with=required_typelibs, ends_with=".typelib"
    )


def add_schemas() -> None:

    schemas_path = os.path.join(SYS_BASE_PATH, "share/glib-2.0/schemas")
    temp_file_compiled = os.path.join(TEMP_PATH, "gschemas.compiled")

    subprocess.check_call(["glib-compile-schemas", schemas_path, f"--targetdir={TEMP_PATH}"])
    add_file(file_path=temp_file_compiled, output_path="lib/schemas/gschemas.compiled")


def add_gtk() -> None:

    if sys.platform == "win32":
        # gdbus required for single-instance application
        add_file(file_path=os.path.join(LIB_PATH, "gdbus.exe"), output_path="lib/gdbus.exe")

    # Typelibs
    add_typelibs()

    # Schemas
    add_schemas()

    # Pixbuf loaders
    add_pixbuf_loaders()

    # Fontconfig
    if sys.platform != "darwin":
        add_files(
            folder_path=os.path.join(SYS_BASE_PATH, "etc/fonts"), output_path="share/fonts",
            ends_with=".conf", recursive=True
        )

    # xkb
    if sys.platform not in {"darwin", "win32"}:
        add_files(
            folder_path=os.path.join(SYS_BASE_PATH, "share/X11/xkb"), output_path="share/xkb",
            recursive=True
        )


def add_translations() -> None:

    from setup import build_translations  # noqa: E402  # pylint: disable=import-self,no-name-in-module
    build_translations()

    add_files(
        folder_path=os.path.join(SYS_BASE_PATH, "share/locale"), output_path="share/locale",
        starts_with=tuple(i[0] for i in pynicotine.i18n.LANGUAGES), ends_with="gtk40.mo", recursive=True
    )


# GTK
add_gtk()

# Translations
add_translations()

# Setup
setup(
    name=PACKAGE_NAME,
    description=pynicotine.__application_name__,
    author=pynicotine.__author__,
    version=pynicotine.__version__,
    options={
        "build": {
            "build_base": BUILD_PATH
        },
        "build_exe": {
            "build_exe": os.path.join(BUILD_PATH, "package", pynicotine.__application_name__),
            "packages": INCLUDED_MODULES,
            "excludes": EXCLUDED_MODULES,
            "include_files": include_files,
            "zip_include_packages": ZIP_INCLUDE_PACKAGES,
            "zip_exclude_packages": [MODULE_NAME],
            "optimize": 2
        },
        "bdist_msi": {
            "product_name": pynicotine.__application_name__,
            "output_name": FULL_NAME + ".msi",
            "all_users": True,
            "launch_on_finish": True,
            "dist_dir": BUILD_PATH,
            "install_icon": os.path.join(CURRENT_PATH, ICON_NAME),
            "data": {
                "Registry": [
                    (
                        f"{pynicotine.__application_name__}URLProtocol",
                        -1,
                        "Software\\Classes\\slsk",
                        "URL Protocol",
                        "",
                        "TARGETDIR"
                    ),
                    (
                        f"{pynicotine.__application_name__}URLCommand",
                        -1,
                        "Software\\Classes\\slsk\\shell\\open\\command",
                        None,
                        f'"[TARGETDIR]{pynicotine.__application_name__}.exe" "%1"',
                        "TARGETDIR"
                    )
                ]
            },
            "upgrade_code": "{8ffb9dbb-7106-41fc-9e8a-b2469aa1fe9f}"
        },
        "bdist_mac": {
            "bundle_name": pynicotine.__application_name__,
            "iconfile": os.path.join(CURRENT_PATH, ICON_NAME),
            "plist_items": [
                ("CFBundleName", pynicotine.__application_name__),
                ("CFBundleIdentifier", pynicotine.__application_id__),
                ("CFBundleShortVersionString", pynicotine.__version__),
                ("CFBundleVersion", pynicotine.__version__),
                ("CFBundleInfoDictionaryVersion", "6.0"),
                ("CFBundleURLTypes", [{
                    "CFBundleTypeRole": "Viewer",
                    "CFBundleURLName": pynicotine.__application_id__,
                    "CFBundleURLSchemes": ["slsk"]
                }]),
                ("LSMinimumSystemVersion", "11.0"),
                ("NSHumanReadableCopyright", pynicotine.__copyright__),
                ("NSSupportsAutomaticGraphicsSwitching", True),  # Prefer integrated GPU
                ("NSAutoFillRequiresTextContentTypeForOneTimeCodeOnMac", True)
            ],
            "codesign_identity": "-",
            "codesign_deep": True,
            "codesign_entitlements": os.path.join(CURRENT_PATH, "codesign-entitlements.plist"),
            "codesign_options": "runtime",
            "codesign_strict": "all",
            "codesign_timestamp": True,
            "codesign_verify": True
        },
        "bdist_dmg": {
            "volume_label": FULL_NAME,
            "applications_shortcut": True
        },
        "bdist_appimage": {
            "target_name": FULL_NAME + ".AppImage",
            "dist_dir": BUILD_PATH
        },
    },
    data_files=[],
    packages=[],
    executables=[
        Executable(
            script=os.path.join(PROJECT_PATH, SCRIPT_NAME),
            base="gui",
            target_name=pynicotine.__application_name__,
            icon=os.path.join(CURRENT_PATH, ICON_NAME),
            manifest=MANIFEST_NAME,
            copyright=pynicotine.__copyright__,
            shortcut_name=pynicotine.__application_name__,
            shortcut_dir="ProgramMenuFolder"
        ),
        # Separate "console" executable required for CI startup test and debugging
        Executable(
            script=os.path.join(PROJECT_PATH, SCRIPT_NAME),
            base="console",
            target_name=f"{pynicotine.__application_name__}-debug",
            icon=os.path.join(CURRENT_PATH, ICON_NAME),
            manifest=MANIFEST_NAME,
            copyright=pynicotine.__copyright__
        )
    ],
)
