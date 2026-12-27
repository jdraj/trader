"""AI provider keys. Stored in the operating system's keychain when there is one, otherwise in a
private file. Keys are never sent back to the browser."""
import json
import os

import keyring
from keyring.errors import KeyringError

from . import db

SERVICE = "trader-app"
PROVIDERS = ("anthropic", "gemini", "openai", "qwen")


def _file():
    return db.DATA_DIR / "keys.json"


def _read_file() -> dict:
    return json.loads(_file().read_text("utf-8")) if _file().exists() else {}


def _write_file(values: dict) -> None:
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = _file().with_suffix(".tmp")
    temp.unlink(missing_ok=True)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(values, f)
    os.replace(temp, _file())


def get(provider: str) -> str | None:
    try:
        if value := keyring.get_password(SERVICE, provider):
            return value
    except KeyringError:
        pass
    return _read_file().get(provider)


def save(provider: str, key: str) -> None:
    remove(provider)
    try:
        keyring.set_password(SERVICE, provider, key)
    except KeyringError:
        _write_file({**_read_file(), provider: key})


def remove(provider: str) -> None:
    try:
        if keyring.get_password(SERVICE, provider):
            keyring.delete_password(SERVICE, provider)
    except KeyringError:
        pass
    values = _read_file()
    if values.pop(provider, None):
        _write_file(values)


def where(provider: str) -> str | None:
    if _read_file().get(provider):
        return "a private file in the app's data folder"
    return "your computer's keychain" if get(provider) else None
