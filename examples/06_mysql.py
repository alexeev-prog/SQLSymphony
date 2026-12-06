"""MySQL/MariaDB example.

Set SQLSYMPHONY_MYSQL_URL, for example:
    export SQLSYMPHONY_MYSQL_URL='mysql://user:password@localhost:3306/app'
"""

from __future__ import annotations

import os

from sqlsymphony_orm import (
    BooleanField,
    CharField,
    DatabaseError,
    DriverNotInstalledError,
    IntegerField,
    Model,
    configure,
)


def main() -> None:
    url = os.getenv("SQLSYMPHONY_MYSQL_URL")
    if not url:
        print("Set SQLSYMPHONY_MYSQL_URL to run this example.")
        return

    engine = configure(url)

    class Product(Model):
        name = CharField(max_length=120, null=False, unique=True)
        price = IntegerField(default=0)
        active = BooleanField(default=True)

    try:
        engine.create_all(Product)
        Product.objects.create(name="Keyboard", price=5000)
        Product.objects.create(name="Mouse", price=2500)
        print("products:", Product.objects.count())
        print("active:", Product.objects.filter(active=True).values_list("name", flat=True))
        with engine.transaction():
            Product.objects.filter(name="Mouse").update(price=2200)
        print("mouse price:", Product.objects.get(name="Mouse").price)
    except DriverNotInstalledError as exc:
        print(exc)
    except DatabaseError as exc:
        print(f"Database error: {exc}")
    finally:
        engine.close()


if __name__ == "__main__":
    main()
