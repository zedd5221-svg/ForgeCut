"""API keys. They are kept in the password store of Windows, never in a file, the log or a project."""

import logging

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from ..core.log import hide
from .provider import AIError

SERVICE = "ForgeCut"
log = logging.getLogger(__name__)


def load_key(provider: str) -> str:
    try:
        key = keyring.get_password(SERVICE, provider) or ""
    except KeyringError as e:
        log.warning("The Windows password store can't be read: %s", type(e).__name__)
        return ""
    hide(key)
    return key


def save_key(provider: str, key: str) -> None:
    key = key.strip()
    hide(key)
    try:
        if key:
            keyring.set_password(SERVICE, provider, key)
        elif keyring.get_password(SERVICE, provider) is not None:
            keyring.delete_password(SERVICE, provider)
    except PasswordDeleteError:
        pass
    except KeyringError as e:
        log.warning("The Windows password store can't be changed: %s", type(e).__name__)
        raise AIError("other", "Windows could not save the key.") from None
