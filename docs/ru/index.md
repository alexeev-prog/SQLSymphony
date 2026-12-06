# Документация SQLSymphony ORM

SQLSymphony — типизированная ORM для Python 3.12+ с поддержкой SQLite,
PostgreSQL и MySQL/MariaDB.

## С чего начать

- [README](../../README.md) — установка, быстрый старт, запросы, связи,
  индексы, транзакции и миграции.
- [Примеры](../../examples/README.md) — SQLite, PostgreSQL, MySQL, транзакции,
  сессии и хэширование.
- [История изменений](../../CHANGELOG.md).

## Бэкенды

| Бэкенд | URL | Драйвер |
| --- | --- | --- |
| SQLite | `sqlite:///app.db` | стандартная библиотека |
| PostgreSQL | `postgresql://user:pass@host:5432/app` | `psycopg[binary]` или `psycopg2` |
| MySQL/MariaDB | `mysql://user:pass@host:3306/app` | `pymysql` |

```python
from sqlsymphony_orm import CharField, Model, configure

configure("sqlite:///app.db")


class User(Model):
    name = CharField(max_length=80, null=False, index=True)


User.create_table()
User.objects.create(name="Alice")
```

## Возможности

- `Model`, `Manager`, `QuerySet` — модели и CRUD.
- `Q`, `QueryBuilder` — безопасные выражения с параметрами.
- `ForeignKey`, `OneToOneField` — связи и обратные менеджеры.
- `Index`, `UniqueConstraint`, `CheckConstraint` — индексы и ограничения.
- `Engine.transaction()` — транзакции с вложенными savepoint.
- `SQLiteSession`, `SQLiteMigrationManager` — совместимый session API и миграции.
