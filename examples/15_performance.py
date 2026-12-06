"""Performance tools: eager loading, N+1 detection, query plans, caching, tracing."""

from __future__ import annotations

import tempfile
import warnings
from pathlib import Path

from sqlsymphony_orm import (
    CharField,
    ForeignKey,
    Model,
    N1Detector,
    N1Warning,
    SQLSymphonyTracer,
    configure,
)
from sqlsymphony_orm.performance.cache import InMemoryCache


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        engine = configure(f"sqlite:///{Path(directory) / 'perf.db'}")

        class Author(Model):
            name = CharField(max_length=80, null=False)

        class Book(Model):
            title = CharField(max_length=120, null=False)
            author = ForeignKey(Author, related_name="books")

        Author.create_table()
        Book.create_table()

        author = Author.objects.create(name="Ursula K. Le Guin")
        Book.objects.bulk_create([Book(title=f"book {i}", author=author) for i in range(6)])

        # 1. N+1 detection: one query per book plus one per author lookup.
        detector = N1Detector(min_queries=4)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with detector.observe(engine):
                for book in Book.objects.all():
                    _ = book.author.name
        print("n+1 warnings:", sum(isinstance(w.message, N1Warning) for w in caught))

        # 2. select_related resolves the foreign key in a single extra query.
        with warnings.catch_warnings(record=True) as caught_ok:
            warnings.simplefilter("always")
            with detector.observe(engine):
                for book in Book.objects.filter(title="book 0").select_related("author"):
                    _ = book.author.name
        print("warnings with select_related:", len(caught_ok))

        # 3. Query plan without executing the query.
        print("plan:")
        print(Book.objects.filter(author=author).explain())

        # 4. Small LRU/TTL cache for hot reads.
        cache = InMemoryCache(max_size=16, ttl=60)
        cache.set("authors", list(Author.objects.values_list("name", flat=True)))
        print("cached authors:", cache.get("authors"), "hit:", cache.has("authors"))

        # 5. Tracing is a safe no-op when OpenTelemetry is not installed.
        tracer = SQLSymphonyTracer(engine)
        tracer.install()
        print("books:", Book.objects.count())
        tracer.uninstall()
        with tracer.trace("report"):
            print("traced block ran")


if __name__ == "__main__":
    main()
