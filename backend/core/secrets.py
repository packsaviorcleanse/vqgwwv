# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Broker credentials storage. Secrets never touch the SQLite DB, the logs or any API response.

Primary store: the OS keyring (Windows Credential Manager / macOS Keychain / Secret Service).
Fallback (no usable keyring, e.g. headless Linux or tests): a Fernet-encrypted JSON file whose key lives next to it
in ``backend/.secrets/`` (git-ignored, created with owner-only permissions where the OS supports it).
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Optional

log = logging.getLogger("quantpilot.secrets")
SERVICE = "QuantPilot"


def mask(value: str) -> str:
    """Show only that a secret exists and its last 4 characters."""
    if not value:
        return ""
    return "••••" + value[-4:] if len(value) > 8 else "••••"


class SecretStore:
    def __init__(self, folder: Path, use_keyring: bool = True) -> None:
        self.folder = Path(folder)
        self._lock = threading.Lock()
        self._kr = None
        if use_keyring:
            try:
                import keyring
                from keyring.backends import fail

                kr = keyring.get_keyring()
                if not isinstance(kr, fail.Keyring) and "null" not in type(kr).__name__.lower():
                    self._kr = keyring
            except Exception:  # noqa: BLE001 - any keyring problem means: use the encrypted file
                self._kr = None
        self.backend = "os-keyring" if self._kr else "encrypted-file"

    # ------------------------------------------------------------------ encrypted file fallback
    def _fernet(self):
        from cryptography.fernet import Fernet

        self.folder.mkdir(parents=True, exist_ok=True)
        key_file = self.folder / "master.key"
        if not key_file.exists():
            key_file.write_bytes(Fernet.generate_key())
            try:
                os.chmod(key_file, 0o600)
            except OSError:
                pass
        return Fernet(key_file.read_bytes())

    def _file_load(self) -> dict:
        f = self.folder / "secrets.enc"
        if not f.exists():
            return {}
        return json.loads(self._fernet().decrypt(f.read_bytes()).decode())

    def _file_save(self, data: dict) -> None:
        f = self.folder / "secrets.enc"
        f.write_bytes(self._fernet().encrypt(json.dumps(data).encode()))
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass

    # ------------------------------------------------------------------ API
    def get(self, account_id: str) -> dict[str, str]:
        with self._lock:
            if self._kr:
                try:
                    raw = self._kr.get_password(SERVICE, account_id)
                    return json.loads(raw) if raw else {}
                except Exception:  # noqa: BLE001
                    log.exception("keyring read failed for %s", account_id)
                    return {}
            return dict(self._file_load().get(account_id, {}))

    def set(self, account_id: str, values: dict[str, str]) -> None:
        clean = {k: str(v) for k, v in values.items() if v not in (None, "")}
        with self._lock:
            if self._kr:
                self._kr.set_password(SERVICE, account_id, json.dumps(clean))
                return
            data = self._file_load()
            data[account_id] = clean
            self._file_save(data)

    def update(self, account_id: str, values: dict[str, str]) -> None:
        """Merge: empty values keep what is stored (the UI never sees stored secrets, so it sends blanks)."""
        cur = self.get(account_id)
        cur.update({k: v for k, v in values.items() if v not in (None, "")})
        self.set(account_id, cur)

    def delete(self, account_id: str) -> None:
        with self._lock:
            if self._kr:
                try:
                    self._kr.delete_password(SERVICE, account_id)
                except Exception:  # noqa: BLE001 - nothing stored
                    pass
                return
            data = self._file_load()
            if data.pop(account_id, None) is not None:
                self._file_save(data)

    def masked(self, account_id: str) -> dict[str, str]:
        return {k: mask(v) for k, v in self.get(account_id).items()}


_default: Optional[SecretStore] = None


def default_store(folder: Path) -> SecretStore:
    global _default
    if _default is None or _default.folder != Path(folder):
        _default = SecretStore(folder, use_keyring=os.getenv("QP_SECRETS_BACKEND", "keyring") != "file")
    return _default
