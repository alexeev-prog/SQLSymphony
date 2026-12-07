"""Chunked RAG: split long documents, index chunks and cite sources.

A single vector per document loses detail.  The usual pattern is a separate
chunk table: each chunk is embedded and retrieved on its own, while the parent
document id keeps the provenance.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import AgentHarness, CharField, IntegerField, Model, TextField, configure
from sqlsymphony_orm.ai import HashingEmbeddingClient, chunk_text

DOCUMENTS = {
    "refunds": (
        "Refund policy. You can return any item within 30 days of purchase. "
        "Refunds are issued to the original payment method within five business days. "
        "Shipping costs are refunded only for defective items."
    ),
    "shipping": (
        "Shipping. Standard delivery takes two business days inside the country. "
        "Express delivery is available at checkout and arrives the next day. "
        "We do not ship to PO boxes."
    ),
}


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        configure(f"sqlite:///{Path(directory) / 'rag.db'}")

        class Chunk(Model):
            source = CharField(max_length=80, null=False)
            position = IntegerField(default=0)
            text = TextField(null=False)
            embedding = TextField(null=True)

        Chunk.create_table()

        rows = []
        for source, document in DOCUMENTS.items():
            for position, piece in enumerate(chunk_text(document, chunk_size=120, overlap=30)):
                rows.append(Chunk(source=source, position=position, text=piece))
        Chunk.objects.bulk_create(rows)
        print("chunks:", len(rows))

        harness = AgentHarness(
            Chunk,
            "embedding",
            HashingEmbeddingClient(64),
            top_k=3,
            context_columns=["source", "text"],
        )
        print("indexed:", harness.index_documents())
        print("reindex missing only:", harness.index_documents(only_missing=True))

        query = "How long does delivery take?"
        print("-- top chunks --")
        for number, hit in enumerate(harness.retrieve(query), start=1):
            source = hit.instance.source
            print(f"[{number}] {source}: {hit.text[:70]}...")

        def fake_llm(prompt: str) -> str:
            if "delivery" in prompt.lower():
                return "Standard delivery takes two business days."
            return "I do not know."

        answer = harness.answer_with_sources(query, llm=fake_llm)
        print("answer:", answer.text)
        print("citations:", [f"[{i}] {s.instance.source}" for i, s in enumerate(answer.sources, 1)])


if __name__ == "__main__":
    main()
