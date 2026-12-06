"""PostgreSQL example.

Set SQLSYMPHONY_POSTGRES_URL, for example:
    export SQLSYMPHONY_POSTGRES_URL='postgresql://user:password@localhost:5432/app'
"""

from __future__ import annotations

import os

from sqlsymphony_orm import (
    CharField,
    DatabaseError,
    DriverNotInstalledError,
    IntegerField,
    Model,
    TextField,
    configure,
)


def main() -> None:
    url = os.getenv("SQLSYMPHONY_POSTGRES_URL")
    if not url:
        print("Set SQLSYMPHONY_POSTGRES_URL to run this example.")
        return

    engine = configure(url)

    class Article(Model):
        title = CharField(max_length=200, null=False)
        views = IntegerField(default=0)
        body = TextField(null=True)

    try:
        engine.create_all(Article)
        article = Article.objects.create(title="Hello PostgreSQL", body="Typed ORM")
        Article.objects.create(title="Second article", views=10)
        print("created:", Article.objects.count())
        print("first:", Article.objects.first())
        with engine.transaction():
            article.views += 1
            article.save()
        article.refresh()
        print("views:", article.views)
    except DriverNotInstalledError as exc:
        print(exc)
    except DatabaseError as exc:
        print(f"Database error: {exc}")
    finally:
        engine.close()


if __name__ == "__main__":
    main()
