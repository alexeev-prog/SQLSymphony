# Tutorial: build a knowledge-base Q&A with RAG

In this tutorial you will build a small, fully offline question-answering system
over your own documents.  At the end you will know how to:

- store documents and chunks in SQLite with SQLSymphony;
- embed them with the built-in offline embedder;
- retrieve the most relevant chunks for a question;
- build a prompt with numbered citations and call any LLM;
- switch to OpenAI or a local model without changing the rest of the code;
- re-index only changed documents.

The complete code also exists as
[`examples/18_rag_chunking.py`](../../../examples/18_rag_chunking.py).

## Prerequisites

- Python 3.12+;
- SQLSymphony installed (`pip install sqlsymphony-orm`);
- no API key: the offline embedder is enough for the first half.

## 1. Project layout

```text
kb-qa/
├── kb.py          # models, indexing and answering
└── data/          # your .txt files (optional)
```

## 2. Models

Two tables keep responsibilities clear: a document is what you cite, a chunk is
what you embed.

```python
from sqlsymphony_orm import (
    CharField,
    DateTimeField,
    ForeignKey,
    IntegerField,
    Model,
    TextField,
    configure,
)

engine = configure("sqlite:///kb.db")


class Document(Model):
    title = CharField(max_length=200, null=False, unique=True)
    body = TextField(null=False)
    updated_at = DateTimeField(auto_now=True)


class Chunk(Model):
    document = ForeignKey(Document, related_name="chunks", on_delete="CASCADE")
    position = IntegerField(default=0)
    text = TextField(null=False)
    embedding = TextField(null=True)


engine.create_all(Document, Chunk)
```

`ForeignKey` creates `document_id` and an index.  `embedding` is a plain text
column; the harness stores JSON there.

## 3. Chunk the documents

Long documents must be split so retrieval can point at a small passage:

```python
from sqlsymphony_orm.ai import chunk_text

DOCUMENTS = {
    "Refund policy": (
        "You can return any item within 30 days of purchase. "
        "Refunds are issued to the original payment method within five business days. "
        "Shipping costs are refunded only for defective items."
    ),
    "Shipping": (
        "Standard delivery takes two business days inside the country. "
        "Express delivery is available at checkout and arrives the next day. "
        "We do not ship to PO boxes."
    ),
}


def load_documents() -> None:
    for title, body in DOCUMENTS.items():
        document, created = Document.objects.get_or_create(title=title, defaults={"body": body})
        if not created:
            continue
        pieces = chunk_text(body, chunk_size=160, overlap=40)
        Chunk.objects.bulk_create(
            [
                Chunk(document=document, position=index, text=piece)
                for index, piece in enumerate(pieces)
            ]
        )


load_documents()
print("documents:", Document.objects.count(), "chunks:", Chunk.objects.count())
```

`chunk_text` is word-aware: it never cuts a word and keeps whole-word overlap
between neighbours.  For production, tune `chunk_size` to your embedding model
and the citation granularity you want (500–1000 characters is a good start).

## 4. Embed the chunks offline

```python
from sqlsymphony_orm import AgentHarness
from sqlsymphony_orm.ai import HashingEmbeddingClient

embedder = HashingEmbeddingClient(256)
harness = AgentHarness(
    Chunk,
    "embedding",
    embedder,
    top_k=3,
    context_columns=["text"],
)
print("indexed:", harness.index_documents())
```

`index_documents()` joins the selected columns, calls `embed_many` once and
writes the vectors with a single `bulk_update`.  `dimensions` is inferred from
`embedder.dimensions`.

## 5. Retrieve

```python
question = "How long does delivery take?"

for number, hit in enumerate(harness.retrieve(question), start=1):
    print(f"[{number}] score={hit.score:.3f}")
    print(hit.text)
    print("document:", hit.instance.document.title)
```

`Retrieved` carries `instance`, `score` and the rendered `text`.  With
`HashingEmbeddingClient` scores are keyword-driven; with a semantic model they
reflect meaning.

If retrieval returns nothing useful, check in this order:

1. the chunk text actually contains the answer;
2. `context_columns` include the right fields;
3. the query and the documents share a token space (`HashingEmbeddingClient`
   matches words, not synonyms);
4. `k` is large enough.

## 6. Answer with citations

The LLM is any callable `prompt -> answer`.  For the tutorial a deterministic
stand-in keeps everything offline:

```python
PROMPT_TEMPLATE = """\
Answer the question using only the context below.
Cite the source number in square brackets.
If the context does not contain the answer, say that you do not know.

CONTEXT:
{context}

QUESTION: {question}
"""


def fake_llm(prompt: str) -> str:
    if "delivery" in prompt.lower():
        return "Standard delivery takes two business days."
    return "I do not know."


harness = AgentHarness(
    Chunk,
    "embedding",
    embedder,
    top_k=3,
    context_columns=["text"],
    prompt_template=PROMPT_TEMPLATE,
)

result = harness.answer_with_sources(question, llm=fake_llm)
print(result.text)
for number, source in enumerate(result.sources, start=1):
    print(f"[{number}] {source.instance.document.title}: {source.text[:60]}...")
```

`answer_with_sources` returns an `Answer` with `text`, `prompt` and `sources`.
The prompt contains numbered `[1] [2] …` blocks; models can cite them directly.
`max_context_chars` lets you cap the token budget:

```python
harness = AgentHarness(
    Chunk,
    "embedding",
    embedder,
    top_k=3,
    max_context_chars=2000,
)
```

## 7. Switch to a real LLM

Any object with the right call signature works.  With the OpenAI SDK:

```python
from openai import OpenAI

client = OpenAI()


def openai_llm(prompt: str) -> str:
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )
    return response.choices[0].message.content or ""


print(harness.answer_with_sources(question, llm=openai_llm).text)
```

The harness does not import the SDK; you own the client, the model and the
retry policy.

## 8. Switch to semantic embeddings

The offline embedder is great for wiring, but it does not understand synonyms.
Replace it with OpenAI or a local model:

```python
import os

from sqlsymphony_orm.ai import CachedEmbeddingClient, OpenAIEmbeddingClient

embedder = CachedEmbeddingClient(
    OpenAIEmbeddingClient(
        "text-embedding-3-small",
        api_key=os.environ["OPENAI_API_KEY"],
        dimensions=512,
        normalize=True,
        batch_size=64,
    )
)

harness = AgentHarness(
    Chunk,
    "embedding",
    embedder,
    top_k=3,
    metric="cosine",
)
harness.index_documents()   # writes new vectors in the same columns
```

Important: vectors from different models live in different spaces.  After
changing the embedder you must re-embed **all** rows — never mix vectors from
two models in one index.

A local alternative without sending data anywhere:

```python
from sqlsymphony_orm.ai import LocalEmbeddingClient

embedder = LocalEmbeddingClient(
    "sentence-transformers/all-MiniLM-L6-v2",
    backend="sentencetransformers",
    dimensions=384,
    normalize=True,
)
```

## 9. Re-index only what changed

`index_documents(only_missing=True)` skips rows that already have a vector:

```python
def reindex_changed(document: Document) -> None:
    document.save()  # bumps updated_at
    Chunk.objects.filter(document=document).update(embedding=None)
    chunks = Chunk.objects.filter(document=document)
    harness.index_documents(chunks, only_missing=True)
```

Reset the vector when the text changes; the harness will recompute just those
chunks.  The embedding cache makes repeated runs with unchanged text nearly
free.

## 10. Tune and evaluate

- **`k`** — how many chunks enter the prompt.  3–5 is typical; more context can
  hurt precision and cost.
- **`chunk_size` / `overlap`** — smaller chunks improve precision and citation
  quality; larger chunks preserve more context.  Re-embed after changing them.
- **`metric`** — `cosine` is the usual choice for normalised embeddings;
  `l2` is fine for unit vectors too.
- **Evaluation** — keep a small set of questions with expected document titles
  and measure recall@k before and after changes.

```python
CASES = [
    ("How long does delivery take?", "Shipping"),
    ("When are refunds issued?", "Refund policy"),
]

for question_text, expected in CASES:
    titles = [hit.instance.document.title for hit in harness.retrieve(question_text)]
    print(question_text, "->", titles, "OK" if expected in titles else "MISS")
```

## 11. Production checklist

- [ ] The embedder model is pinned and stored with the data (model name and
      dimensions), so you know how to re-embed.
- [ ] Changing the model triggers a full re-index.
- [ ] `chunk_size`/`overlap` are fixed and documented.
- [ ] `only_missing=True` plus a dirty flag avoids needless API calls.
- [ ] A cache wraps the embedder; queries repeat more often than documents
      change.
- [ ] `max_context_chars` and `top_k` bound prompt size and cost.
- [ ] The prompt tells the model to say “I don't know” when context is missing.
- [ ] Sources are stored with answers for auditability.
- [ ] For large corpora move to PostgreSQL + pgvector instead of the scan path.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Empty retrieval | Check `context_columns`, text content and `k`; offline hashing needs shared words |
| `ValueError: dimensions is required` | The client has no `dimensions`; pass `dimensions=` to the harness |
| Prompt too long | Lower `top_k` or set `max_context_chars` |
| Answers ignore context | Tighten the template ("use only the context") and lower temperature |
| Re-index is slow or expensive | Use `only_missing=True`, reset only changed rows, wrap in a cache |
| Mixed results after model change | Re-embed all rows; never mix vector spaces |

## Next steps

- [AI and retrieval guide](../ai.md) — the full API reference.
- [Embedding providers tutorial](embeddings-providers.md) — compare providers
  and manage cost/latency.
- `examples/19_semantic_search.py` — metrics, `add_many` and `remove`.
