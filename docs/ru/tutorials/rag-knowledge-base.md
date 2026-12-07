# Туториал: база знаний с RAG и цитатами

В этом туториале вы соберёте небольшую полностью офлайновую систему
«вопрос — ответ» по своим документам. В конце вы будете знать, как:

- хранить документы и чанки в SQLite через SQLSymphony;
- получать эмбеддинги встроенным офлайн-эмбеддером;
- находить самые релевантные чанки под вопрос;
- собирать промпт с нумерованными цитатами и вызывать любую LLM;
- переключиться на OpenAI или локальную модель без изменения остального кода;
- переиндексировать только изменённые документы.

Полный код есть в
[`examples/18_rag_chunking.py`](../../../examples/18_rag_chunking.py).

## Что понадобится

- Python 3.12+;
- установленный SQLSymphony (`pip install sqlsymphony-orm`);
- API-ключ не нужен: офлайн-эмбеддера хватит для первой половины.

## 1. Структура проекта

```text
kb-qa/
├── kb.py          # модели, индексация и ответы
└── data/          # ваши .txt (по желанию)
```

## 2. Модели

Две таблицы разделяют ответственность: документ — то, на что вы ссылаетесь,
чанк — то, что вы индексируете.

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

`ForeignKey` создаёт `document_id` и индекс. `embedding` — обычная текстовая
колонка, harness кладёт туда JSON.

## 3. Режем документы на чанки

Длинные документы нужно резать, чтобы поиск указывал на небольшой фрагмент:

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

`chunk_text` режет по словам: он не разрывает слово и сохраняет перекрытие
целыми словами между соседями. Для продакшена подберите `chunk_size` под модель
эмбеддингов и нужную гранулярность цитат (500–1000 символов — хорошая
отправная точка).

## 4. Индексируем чанки офлайн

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

`index_documents()` склеивает выбранные колонки, один раз вызывает `embed_many`
и сохраняет векторы одним `bulk_update`. `dimensions` берётся из
`embedder.dimensions`.

## 5. Поиск

```python
question = "How long does delivery take?"

for number, hit in enumerate(harness.retrieve(question), start=1):
    print(f"[{number}] score={hit.score:.3f}")
    print(hit.text)
    print("document:", hit.instance.document.title)
```

`Retrieved` содержит `instance`, `score` и готовый `text`. С
`HashingEmbeddingClient` score определяется словами; с семантической моделью —
смыслом.

Если поиск возвращает не то, проверяйте по порядку:

1. в тексте чанка действительно есть ответ;
2. `context_columns` включает нужные поля;
3. запрос и документы в одном пространстве токенов (`HashingEmbeddingClient`
   сопоставляет слова, а не синонимы);
4. `k` достаточно велик.

## 6. Отвечаем с цитатами

LLM — любая функция `prompt -> answer`. В туториале детерминированная заглушка
сохраняет всё офлайн:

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

`answer_with_sources` возвращает `Answer` с `text`, `prompt` и `sources`.
В промпте есть нумерованные блоки `[1] [2] …` — модель может ссылаться на них.
`max_context_chars` ограничивает бюджет токенов:

```python
harness = AgentHarness(
    Chunk,
    "embedding",
    embedder,
    top_k=3,
    max_context_chars=2000,
)
```

## 7. Подключаем настоящую LLM

Подойдёт любой объект с нужной сигнатурой. С OpenAI SDK:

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

Harness не импортирует SDK: клиент, модель и политику ретраев выбираете вы.

## 8. Переходим на семантические эмбеддинги

Офлайн-эмбеддер хорош для отладки пайплайна, но не понимает синонимы.
Замените его на OpenAI или локальную модель:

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
harness.index_documents()   # перезапишет векторы в тех же колонках
```

Важно: векторы разных моделей лежат в разных пространствах. После смены
эмбеддера нужно переэмбеддить **все** строки — никогда не смешивайте векторы
двух моделей в одном индексе.

Локальная альтернатива без отправки данных наружу:

```python
from sqlsymphony_orm.ai import LocalEmbeddingClient

embedder = LocalEmbeddingClient(
    "sentence-transformers/all-MiniLM-L6-v2",
    backend="sentencetransformers",
    dimensions=384,
    normalize=True,
)
```

## 9. Переиндексируем только изменения

`index_documents(only_missing=True)` пропускает строки, у которых уже есть
вектор:

```python
def reindex_changed(document: Document) -> None:
    document.save()  # обновляет updated_at
    Chunk.objects.filter(document=document).update(embedding=None)
    chunks = Chunk.objects.filter(document=document)
    harness.index_documents(chunks, only_missing=True)
```

Сбрасывайте вектор при изменении текста; harness пересчитает только эти чанки.
Кэш эмбеддингов делает повторные прогоны по неизменённому тексту почти
бесплатными.

## 10. Настройка и оценка

- **`k`** — сколько чанков попадает в промпт. Обычно 3–5; больше контекста
  может ухудшить точность и увеличить стоимость.
- **`chunk_size` / `overlap`** — меньше чанки — точнее цитаты; больше — больше
  контекста. После изменения нужно переэмбеддить.
- **`metric`** — `cosine` — обычный выбор для нормализованных эмбеддингов;
  `l2` тоже подходит для единичных векторов.
- **Оценка** — держите небольшой набор вопросов с ожидаемыми документами и
  измеряйте recall@k до и после изменений.

```python
CASES = [
    ("How long does delivery take?", "Shipping"),
    ("When are refunds issued?", "Refund policy"),
]

for question_text, expected in CASES:
    titles = [hit.instance.document.title for hit in harness.retrieve(question_text)]
    print(question_text, "->", titles, "OK" if expected in titles else "MISS")
```

## 11. Чек-лист для продакшена

- [ ] Модель эмбеддингов зафиксирована и хранится вместе с данными (имя и
      размерность), чтобы знать, как переэмбеддить.
- [ ] Смена модели запускает полную переиндексацию.
- [ ] `chunk_size`/`overlap` зафиксированы и задокументированы.
- [ ] `only_missing=True` и флаг изменений экономят вызовы API.
- [ ] Эмбеддер обёрнут в кэш: запросы повторяются чаще, чем меняются документы.
- [ ] `max_context_chars` и `top_k` ограничивают размер промпта и стоимость.
- [ ] Промпт требует говорить «не знаю», если контекста нет.
- [ ] Источники сохраняются вместе с ответами для аудита.
- [ ] Для больших корпусов — PostgreSQL + pgvector вместо scan-пути.

## Диагностика

| Симптом | Решение |
| --- | --- |
| Пустой поиск | Проверьте `context_columns`, текст и `k`; офлайн-хеши требуют общих слов |
| `ValueError: dimensions is required` | У клиента нет `dimensions`; передайте `dimensions=` в harness |
| Промпт слишком длинный | Уменьшите `top_k` или задайте `max_context_chars` |
| Ответы игнорируют контекст | Ужесточите шаблон («use only the context»), снизьте temperature |
| Переиндексация дорогая | `only_missing=True`, сброс только изменённых строк, кэш |
| Результаты смешались после смены модели | Переэмбеддите все строки; не смешивайте пространства |

## Дальше

- [Гид по AI и поиску](../ai.md) — полный справочник API.
- [Туториал по провайдерам эмбеддингов](embeddings-providers.md) — сравнение и
  стоимость/задержки.
- `examples/19_semantic_search.py` — метрики, `add_many` и `remove`.
