"""Transparent field encryption and password hashing."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import (
    CharField,
    EncryptedTextField,
    IntegerField,
    Model,
    configure,
    hash_password,
    verify_password,
)
from sqlsymphony_orm.security.crypto import KeyManager


def main() -> None:
    KeyManager.generate_key("app-key")
    KeyManager.set_default_key("app-key")

    with tempfile.TemporaryDirectory() as directory:
        engine = configure(f"sqlite:///{Path(directory) / 'secure.db'}")

        class Account(Model):
            name = CharField(max_length=80, null=False)
            api_secret = EncryptedTextField(null=True)
            age = IntegerField(default=0)

        Account.create_table()
        account = Account.objects.create(name="Alice", api_secret="sk-live-12345", age=31)

        # The value is readable through the model...
        print("python value:", Account.objects.get(pk=account.pk).api_secret)
        # ...but stored as ciphertext.
        raw = engine.execute(
            "SELECT api_secret FROM account WHERE id = ?", (account.pk,)
        ).fetchone()
        print("stored ciphertext prefix:", raw[0][:8])

        # Password hashing with a server-side pepper.
        hashed = hash_password("correct horse", pepper="server-pepper")
        print("hash algorithm:", "argon2id" if "argon2" in hashed else "pbkdf2")
        print("verify ok:", verify_password("correct horse", hashed, pepper="server-pepper"))
        print("verify bad:", verify_password("wrong", hashed, pepper="server-pepper"))

        # Rotating keys: register a second key and inspect the active one.
        KeyManager.register_key("backup", b"0123456789abcdef0123456789abcdef")
        print("default key id:", KeyManager.default_key_id())
        print("backup key present:", KeyManager.get_key("backup") is not None)


if __name__ == "__main__":
    main()
