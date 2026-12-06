"""ACID transactions: commit, rollback and nested savepoints."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import CharField, IntegerField, Model, configure


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        engine = configure(f"sqlite:///{Path(directory) / 'transactions.db'}")

        class Account(Model):
            owner = CharField(max_length=80, null=False, unique=True)
            balance = IntegerField(default=0)

        Account.create_table()
        alice = Account.objects.create(owner="Alice", balance=1000)
        bob = Account.objects.create(owner="Bob", balance=500)

        with engine.transaction():
            alice.refresh()
            bob.refresh()
            alice.balance -= 250
            bob.balance += 250
            alice.save()
            bob.save()
        print("after transfer:", alice.balance, bob.balance)

        try:
            with engine.transaction():
                alice.refresh()
                alice.balance -= 100
                alice.save()
                raise RuntimeError("rollback transfer")
        except RuntimeError:
            pass
        alice.refresh()
        print("after rollback:", alice.balance)

        with engine.transaction():
            alice.refresh()
            bob.refresh()
            alice.balance -= 10
            alice.save()
            try:
                with engine.transaction():
                    bob.balance += 5
                    bob.save()
                    raise RuntimeError("rollback nested savepoint")
            except RuntimeError:
                pass
            bob.balance += 10
            bob.save()
        alice.refresh()
        bob.refresh()
        print("after nested savepoint:", alice.balance, bob.balance)

        engine.close()


if __name__ == "__main__":
    main()
