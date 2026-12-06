"""Full-text search with FTS5 and vector similarity search."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import CharField, Model, TextField, VectorIndex, configure, cosine_similarity
from sqlsymphony_orm.search import FTS5Index


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        configure(f"sqlite:///{Path(directory) / 'search.db'}")

        class Article(Model):
            title = CharField(max_length=120, null=False)
            body = TextField(null=False)

        Article.create_table()
        articles = Article.objects.bulk_create(
            [
                Article(title="Rust ownership", body="Borrow checker and lifetimes explained"),
                Article(title="Python typing", body="Generics with PEP 695 and mypy"),
                Article(title="SQL indexes", body="B-tree indexes and query planning"),
            ]
        )

        # --- FTS5 (SQLite only) -----------------------------------------
        fts = FTS5Index(Article, columns=["title", "body"])
        fts.create()
        for article in articles:
            fts.insert(article)

        hits = fts.search("indexes")
        print("fts hits:", [hit.title for hit in hits])
        print("fts ids:", fts.search_ids("typing"))

        # --- Vector index ------------------------------------------------
        class Doc(Model):
            name = CharField(max_length=80, null=False)
            embedding = TextField(null=True)

        Doc.create_table()
        docs = Doc.objects.bulk_create(
            [
                Doc(name="cat", embedding=[1.0, 0.0, 0.0]),
                Doc(name="dog", embedding=[0.9, 0.1, 0.0]),
                Doc(name="car", embedding=[0.0, 1.0, 0.0]),
            ]
        )

        index = VectorIndex(Doc, "embedding", dimensions=3)
        for doc in docs:
            index.add(doc)

        nearest = index.knn([1.0, 0.0, 0.0], k=2)
        print("nearest:", [(doc.name, round(distance, 3)) for doc, distance in nearest])
        print("cosine(cat, dog):", round(cosine_similarity([1.0, 0.0, 0.0], [0.9, 0.1, 0.0]), 3))


if __name__ == "__main__":
    main()
