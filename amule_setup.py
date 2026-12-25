import configparser
import ctypes
import hashlib
import os
import re
import secrets
import socket
import subprocess
import time
import winreg
from dataclasses import replace
from ctypes import wintypes
from enum import IntEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QLineEdit

from diagnostics import record_error
from preferences import PreferenceStore
from services import Mule, ServiceError


class SetupResult(IntEnum):
    READY = 0
    RUNNING = 2
    EXISTING_PASSWORD = 3
    MISSING_COMPONENT = 4
    ERROR = 5
    CUSTOM_CONFIGURATION = 6
    API_UNAVAILABLE = 7
    CANCELLED = 8


def read_settings(text):
    settings = configparser.ConfigParser(interpolation=None, strict=False)
    settings.read_string(text.lstrip("\ufeff"))
    return settings


def update_settings(text, changes):
    # Se conservan las preferencias y los comentarios de las demás secciones.
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    text = text.removeprefix(bom)
    sections = re.split(r"(?m)^(\[[^\]\r\n]+\][^\S\r\n]*)(?=\r?$)", text)
    newline = "\r\n" if "\r\n" in text else "\n"
    for section, values in changes.items():
        marker = next((i for i in range(1, len(sections), 2)
                       if sections[i].strip().casefold() == f"[{section}]".casefold()), None)
        if marker is None:
            if not sections[-1].endswith(("\r", "\n")) and any(sections):
                sections[-1] += newline
            sections.extend((f"[{section}]", newline))
            marker = len(sections) - 2
        body = sections[marker + 1]
        for key, value in values.items():
            pattern = rf"(?im)^[ \t]*{re.escape(key)}[ \t]*=[^\r\n]*"
            body, matches = re.subn(pattern, lambda _match: f"{key}={value}", body)
            if not matches:
                body = body.rstrip("\r\n") + newline + f"{key}={value}" + newline
        sections[marker + 1] = body
    return bom + "".join(sections)


def save_core_settings(path, original, updated):
    if updated == original:
        return
    if path.exists():
        try:
            with path.with_suffix(".conf.mulehub.bak").open("xb") as backup:
                backup.write(original.encode("utf-8", errors="surrogateescape"))
        except FileExistsError:
            pass
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(updated.encode("utf-8", errors="surrogateescape"))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def amule_is_running(*, include_api=True):
    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("process_id", wintypes.DWORD),
            ("heap_id", ctypes.c_size_t), ("module_id", wintypes.DWORD), ("threads", wintypes.DWORD),
            ("parent_id", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
            ("name", wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel.Process32NextW.argtypes = kernel.Process32FirstW.argtypes
    snapshot = kernel.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    entry = ProcessEntry()
    entry.size = ctypes.sizeof(entry)
    names = {"amule.exe", "amuled.exe"}
    if include_api:
        names.add("amuleapi.exe")
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.name.casefold() in names:
                return True
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(ctypes.get_last_error())
        return False
    finally:
        kernel.CloseHandle(snapshot)


def installed_amule_executable():
    uninstall_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\aMule"
    for root, view in (
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, 0),
    ):
        try:
            with winreg.OpenKey(root, uninstall_key, 0, winreg.KEY_READ | view) as key:
                location, _ = winreg.QueryValueEx(key, "InstallLocation")
        except OSError:
            continue
        if isinstance(location, str) and location:
            executable = Path(os.path.expandvars(location)) / "bin" / "amule.exe"
            if executable.is_absolute() and executable.is_file():
                return executable
    for variable in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        directory = os.getenv(variable)
        if directory:
            executable = Path(directory) / "aMule" / "bin" / "amule.exe"
            if executable.is_file():
                return executable
    return None


def start_local_amule(stop_event):
    try:
        if stop_event.is_set() or amule_is_running(include_api=False):
            return
        executable = installed_amule_executable()
        if executable and not stop_event.is_set():
            # SW_SHOWMINNOACTIVE abre aMule minimizado sin quitar el foco a MuleHub.
            os.startfile(str(executable), cwd=str(executable.parent), show_cmd=7)
    except OSError as error:
        record_error("Inicio de aMule local", error)


def port_is_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.25):
            return True
    except OSError:
        return False


def prompt_admin_password(new_password):
    label = ("Elige la contraseña de administrador de la API de aMule."
             if new_password else "Introduce la contraseña de administrador actual de la API de aMule.")
    while True:
        password, accepted = QInputDialog.getText(
            None, "Configuración de aMule", label, QLineEdit.EchoMode.Password,
            flags=Qt.WindowType.WindowStaysOnTopHint,
        )
        if not accepted:
            return None
        if not password.strip():
            label = "La contraseña de administrador no puede estar vacía."
            continue
        if not new_password:
            return password
        confirmation, accepted = QInputDialog.getText(
            None, "Configuración de aMule", "Confirma la nueva contraseña de administrador.",
            QLineEdit.EchoMode.Password, flags=Qt.WindowType.WindowStaysOnTopHint,
        )
        if not accepted:
            return None
        if password == confirmation:
            return password
        label = "Las contraseñas no coinciden. Elige la contraseña de administrador."


def save_connection(store, preferences, url, password):
    if preferences.password != password or preferences.url != url:
        store.save(replace(preferences, url=url, password=password), preferences)


def verify_connection(store, preferences, url, password, prompt):
    try:
        Mule(url, password).downloads()
    except ServiceError as error:
        if error.status not in (401, 403):
            return SetupResult.API_UNAVAILABLE
        if prompt is None or password != preferences.password:
            return SetupResult.EXISTING_PASSWORD
        password = prompt(False)
        if password is None:
            return SetupResult.CANCELLED
        try:
            Mule(url, password).downloads()
        except ServiceError as retry_error:
            return (SetupResult.EXISTING_PASSWORD if retry_error.status in (401, 403)
                    else SetupResult.API_UNAVAILABLE)
    save_connection(store, preferences, url, password)
    return SetupResult.READY


def configure_installed_amule(bin_directory, *, interactive=True):
    try:
        # Los binarios externos deben usar sus propias bibliotecas en la versión empaquetada.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        return provision_amule(Path(bin_directory), Path(os.environ["APPDATA"]) / "aMule", PreferenceStore(),
                               prompt_admin_password if interactive else None)
    except (OSError, KeyError, ValueError, configparser.Error, subprocess.SubprocessError, ServiceError):
        return SetupResult.ERROR


def provision_amule(bin_directory, profile, store, prompt):
    core, api = bin_directory / "amule.exe", bin_directory / "amuleapi.exe"
    if not (core.is_file() and api.is_file()):
        return SetupResult.MISSING_COMPONENT
    if (bin_directory / "config" / "amule.conf").is_file():
        return SetupResult.CUSTOM_CONFIGURATION
    config = profile / "amule.conf"
    original = config.read_bytes().decode("utf-8", errors="surrogateescape") if config.is_file() else ""
    settings = read_settings(original)
    port = settings.getint("AmuleApi", "HttpPort", fallback=4713)
    if not 1 <= port <= 65535:
        return SetupResult.CUSTOM_CONFIGURATION
    url = f"http://127.0.0.1:{port}"
    preferences, warning = store.load()
    if warning:
        return SetupResult.ERROR
    if preferences.url or os.getenv("AMULE_URL"):
        configured = urlsplit(preferences.mule_url)
        if (configured.scheme != "http" or configured.hostname not in {"127.0.0.1", "localhost"}
                or configured.port != port or configured.path.rstrip("/")
                or configured.username or configured.query or configured.fragment):
            return SetupResult.CUSTOM_CONFIGURATION
    ec_address = settings.get("ExternalConnect", "ECAddress", fallback="127.0.0.1")
    api_address = settings.get("AmuleApi", "BindAddress", fallback="127.0.0.1")
    ec_enabled = settings.getboolean("ExternalConnect", "AcceptExternalConnections", fallback=False)
    if (ec_enabled and ec_address != "127.0.0.1" or api_address != "127.0.0.1"
            or settings.get("ExternalConnect", "ECNetworkInterface", fallback="")):
        return SetupResult.CUSTOM_CONFIGURATION
    api_enabled = settings.getboolean("AmuleApi", "Enabled", fallback=False)
    ec_password = settings.get("ExternalConnect", "ECPassword", fallback="")
    needs_configuration = not (ec_enabled and api_enabled and ec_password)
    running = amule_is_running()
    port_open = port_is_open(port)
    if running and (needs_configuration or not port_open):
        return SetupResult.RUNNING
    if not running and port_open:
        return SetupResult.API_UNAVAILABLE

    has_admin_store = (profile / "amuleapi-passwords").exists()
    new_password = not has_admin_store and not running
    password = preferences.password
    if not password or (new_password and prompt is not None):
        if prompt is None:
            return SetupResult.EXISTING_PASSWORD
        password = prompt(new_password)
        if password is None:
            return SetupResult.CANCELLED
    if running:
        return verify_connection(store, preferences, url, password, prompt)

    profile.mkdir(parents=True, exist_ok=True)
    if new_password:
        subprocess.run(
            [str(api), f"--config-dir={profile}", "--set-admin-pass-stdin"],
            input=(password + "\n").encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        save_connection(store, preferences, url, password)
        preferences = replace(preferences, url=url, password=password)
    if needs_configuration:
        if not ec_password:
            # Formato heredado exigido por aMule para la contraseña del protocolo EC.
            ec_password = hashlib.md5(secrets.token_bytes(32).hex().encode("ascii"), usedforsecurity=False).hexdigest()
        updated = update_settings(original, {
            "ExternalConnect": {"AcceptExternalConnections": "1", "ECAddress": "127.0.0.1",
                                "ECPassword": ec_password, "UPnPECEnabled": "0"},
            "AmuleApi": {"Enabled": "1", "BindAddress": "127.0.0.1", "HttpPort": str(port)},
        })
        save_core_settings(config, original, updated)
    subprocess.Popen([str(core), f"--config-dir={profile}"], cwd=bin_directory)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if port_is_open(port):
            return verify_connection(store, preferences, url, password, None if new_password else prompt)
        time.sleep(0.25)
    return SetupResult.API_UNAVAILABLE
