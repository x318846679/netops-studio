"""凭据主密钥损坏时的备份与重建测试。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.security import credential_vault as vault
from app.security.credential_vault import CredentialVaultError


def test_invalid_keyfile_is_backed_up_and_recreated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_path = tmp_path / "master.key"
    key_path.write_bytes(b"bad-key")
    monkeypatch.setenv("NETOPS_CREDENTIAL_KEY_PATH", str(key_path))
    monkeypatch.setenv("NETOPS_CREDENTIAL_KEY_SOURCE", "keyfile")

    ciphertext, nonce, source = vault.encrypt_secret("secret")
    assert source == "keyfile"
    assert vault.decrypt_secret(ciphertext, nonce, source) == "secret"
    assert key_path.stat().st_size == 32

    backups = list(tmp_path.glob("master.key.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == b"bad-key"


@pytest.mark.skipif(os.name != "nt", reason="DPAPI 仅适用于 Windows")
def test_undecryptable_dpapi_master_key_is_backed_up_and_recreated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _key_path() 在 dpapi 模式下会自动追加 .dpapi 后缀
    actual_path = tmp_path / "master.key.dpapi"
    actual_path.write_bytes(b"legacy-dpapi-blob")
    monkeypatch.setenv("NETOPS_CREDENTIAL_KEY_PATH", str(tmp_path / "master.key"))
    monkeypatch.setenv("NETOPS_CREDENTIAL_KEY_SOURCE", "dpapi")

    original_unprotect = vault._dpapi_unprotect
    state = {"calls": 0}

    def fake_unprotect(data: bytes) -> bytes:
        state["calls"] += 1
        if state["calls"] == 1:
            raise CredentialVaultError("legacy key cannot be unsealed")
        return original_unprotect(data)

    monkeypatch.setattr(vault, "_dpapi_unprotect", fake_unprotect)
    ciphertext, nonce, source = vault.encrypt_secret("secret")
    assert source == "dpapi"
    assert vault.decrypt_secret(ciphertext, nonce, source) == "secret"

    backups = list(tmp_path.glob("master.key.dpapi.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == b"legacy-dpapi-blob"
