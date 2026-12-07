"""Semantic search over a model column with L2 or cosine distance."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import CharField, Model, TextField, VectorIndex, configure
from sqlsymphony_orm.ai import HashingEmbeddingClient


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        configure(f"sqlite:///{Path(directory) / 'search.db'}")

        class Doc(Model):
            title = CharField(max_length=80, null=False)
            text = TextField(null=False)
            embedding = TextField(null=True)

        Doc.create_table()
        embedder = HashingEmbeddingClient(64)

        # 1. Index rows without vectors in one batch.
        docs = Doc.objects.bulk_create(
            [
                Doc(title="refunds", text="Refunds within 30 days"),
                Doc(title="shipping", text="Delivery takes two days"),
                Doc(title="office", text="Office hours 9 to 18"),
            ]
        )
        for doc in docs:
            doc.embedding = embedder.embed(f"{doc.title} {doc.text}")
        cosine = VectorIndex(Doc, "embedding", dimensions=64, metric="cosine")
        print("indexed rows:", cosine.add_many(docs))
        print("backend:", cosine.backend)

        # 2. Query with cosine distance (0 = identical direction).
        query = embedder.embed("when do refunds arrive")
        print("-- cosine --")
        for doc, score in cosine.knn(query, k=3):
            print(f"{doc.title:10s} {score:.3f}")

        # 3. The same rows with Euclidean distance.
        euclidean = VectorIndex(Doc, "embedding", dimensions=64, metric="l2")
        print("-- l2 --")
        for doc, score in euclidean.knn(query, k=3):
            print(f"{doc.title:10s} {score:.3f}")

        # 4. Drop a vector without deleting the row.
        cosine.remove(docs[2])
        print("removed vector for:", docs[2].title)
        print("rows left in search:", len(cosine.knn(query, k=10)))


if __name__ == "__main__":
    main()
