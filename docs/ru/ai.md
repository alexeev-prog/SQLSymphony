# AI, эмбеддинги и поиск по смыслу

SQLSymphony включает небольшой AI-слой с минимумом зависимостей: он превращает
строки моделей в векторы и собирает промпты с релевантным контекстом. В
базовом сценарии нет внешнего сервиса: клиент эмбеддингов выбираете вы, а LLM —
любая переданная функция.

Стек состоит из четырёх частей:

| Часть | Модуль | Назначение |
| --- | --- | --- |
| Клиенты эмбеддингов | `sqlsymphony_orm.ai` | Превращают текст в `list[float]` |
| Векторный поиск | `sqlsymphony_orm.vectors` | Хранит векторы и ищет ближайшие строки |
| RAG-harness | `sqlsymphony_orm.ai.AgentHarness` | Индексирует строки, достаёт контекст, строит промпты |
| Чанкинг | `sqlsymphony_orm.ai.chunk_text` | Режет длинные документы на части |

## Установка

```bash
# Облачные эмбеддинги OpenAI
pip install "sqlsymphony-orm[ai]"

# Локальные sentence-transformers (скачает torch)
pip install "sqlsymphony-orm[ai-local]"

# Необязательное расширение sqlite-vec для SQLite
pip install "sqlsymphony-orm[vectors]"

# Всё, что есть на стороне Python
pip install "sqlsymphony-orm[all]"
```

Ничего не импортируется заранее. Создание `OpenAIEmbeddingClient` или
`LocalEmbeddingClient` не подтягивает `openai`, `llama_cpp` или
`sentence_transformers` до первого вызова эмбеддинга, поэтому ORM работает и
без этих extras.

## Выбор клиента эмбеддингов

| Клиент | Сеть | Семантика | Когда использовать |
| --- | --- | --- | --- |
| `HashingEmbeddingClient` | нет | нет | Тесты, офлайн-демо, поиск по словам |
| `OpenAIEmbeddingClient` | да | да | Продакшен с минимальной настройкой |
| `LocalEmbeddingClient` | нет (после загрузки) | да | Приватность, офлайн-серверы, без оплаты за вызов |
| свой `EmbeddingClient` | зависит | зависит | Своя модель или внутренний сервис |

### Интерфейс

У каждого клиента два метода и необязательный размер вектора:

```python
from sqlsymphony_orm.ai import EmbeddingClient


class EmbeddingClient(ABC):
    dimensions: int | None = None

    def embed(self, text: str) -> list[float]: ...
    def embed_many(self, texts: list[str]) -> list[list[float]]: ...
```

Благодаря `dimensions` `AgentHarness` сам узнаёт размерность. Если у клиента
там `None`, передайте `dimensions=` в harness явно.

### Офлайн-эмбеддинги на хешах

```python
from sqlsymphony_orm.ai import HashingEmbeddingClient

embedder = HashingEmbeddingClient(dimensions=256)
vector = embedder.embed("refund policy")
print(len(vector), embedder.dimensions)
```

`HashingEmbeddingClient` использует signed feature hashing (BLAKE2b) и
L2-нормализацию. Он воспроизводим между процессами, не имеет зависимостей и
подходит как значение по умолчанию для тестов и туториалов. Это **не**
семантическая модель: тексты близки, только если у них общие токены.

### Эмбеддинги OpenAI

```python
from sqlsymphony_orm.ai import OpenAIEmbeddingClient

embedder = OpenAIEmbeddingClient(
    "text-embedding-3-small",
    dimensions=512,      # необязательное усечение для text-embedding-3-*
    batch_size=64,       # дробим большие embed_many
    normalize=True,      # храним единичные векторы
    timeout=30.0,
    max_retries=2,       # повторяем временные сбои с backoff
    retry_delay=0.1,
)
print(embedder.embed_many(["first", "second"]))
```

`api_key=`/`api_base=` задают OpenAI-совместимый endpoint. Пустой батч
возвращает `[]` без запроса. Если в ответе не хватает элемента, клиент
бросает `ValueError`, а не возвращает `None` молча.

### Локальные эмбеддинги

```python
from sqlsymphony_orm.ai import LocalEmbeddingClient

sentence = LocalEmbeddingClient(
    "sentence-transformers/all-MiniLM-L6-v2",
    backend="sentencetransformers",
    dimensions=384,
    normalize=True,
    batch_size=32,
)

llama = LocalEmbeddingClient(
    "models/nomic-embed-text.gguf",
    backend="llama",
    dimensions=768,
    n_ctx=2048,
)
```

`dimensions`, `normalize` и `batch_size` забирает сам клиент и не передаёт в
модель. `sentence-transformers` учитывает `normalize` и `batch_size`;
llama-cpp кодирует по одному тексту.

### Кэш эмбеддингов

Повторная индексация неизменённых строк не должна снова ходить в сеть:

```python
from sqlsymphony_orm.ai import CachedEmbeddingClient, HashingEmbeddingClient

embedder = CachedEmbeddingClient(
    HashingEmbeddingClient(256),
    max_size=4096,
    ttl=3600,       # секунды; 0 отключает истечение
)
embedder.embed("refund policy")
embedder.embed("refund policy")
print(embedder.stats())   # {'hits': 1, 'misses': 1, 'size': 1}
```

`embed_many` отправляет только недостающие тексты и схлопывает повторы внутри
батча. Кэш — LRU-словарь с TTL на запись.

### Нормализация

```python
from sqlsymphony_orm.ai import l2_normalize

print(l2_normalize([3.0, 4.0]))   # [0.6, 0.8]
print(l2_normalize([0.0, 0.0]))   # [0.0, 0.0]
```

Единичные векторы удешевляют косинус и делают ранжирование L2 и cosine
согласованным.

## Хранение векторов

Векторы лежат в обычной текстовой колонке как JSON:

```python
from sqlsymphony_orm import CharField, Model, TextField

class Doc(Model):
    title = CharField(max_length=120, null=False)
    embedding = TextField(null=True)
```

На SQLite JSON-массив хранится текстом. На PostgreSQL пишется литерал
`[1.0,2.0]`, который ожидает pgvector; для нативного пути с оператором колонка
должна быть типом `vector`, созданным миграцией или сырым SQL (отдельного
векторного поля в ORM нет).

## Векторный поиск

```python
from sqlsymphony_orm import VectorIndex

index = VectorIndex(Doc, "embedding", dimensions=256, metric="l2")
index.add_many(docs)
hits = index.knn(query_vector, k=5)
for doc, distance in hits:
    print(doc.title, distance)
```

### Метрики

`metric="l2"` (по умолчанию) — евклидово расстояние. `metric="cosine"` —
`1 - cosine_similarity`: 0 означает совпадение направления, 2 — противоположные.
В обоих случаях ближайшая строка идёт первой.

```python
from sqlsymphony_orm.vectors import cosine_distance, cosine_similarity, euclidean_distance

cosine_similarity([1.0, 0.0], [0.0, 1.0])   # 0.0
cosine_distance([1.0, 0.0], [1.0, 0.0])     # 0.0
euclidean_distance([0.0, 0.0], [3.0, 4.0])  # 5.0
```

### Бэкенды

`index.backend` показывает активный путь:

| Бэкенд | Как выбирается |
| --- | --- |
| `pgvector` | Движок PostgreSQL; в `ORDER BY` используется `<->` или `<=>` |
| `sqlite-vec` | SQLite и успешно загруженный пакет `sqlite_vec` |
| `scan` | Всё остальное, включая SQLite без расширения |

На SQLite в обоих случаях строки оцениваются в Python; загрузка `sqlite-vec`
сейчас фиксирует доступность (`backend == "sqlite-vec"`), а не включает
нативный ANN-индекс. Scan-путь точный и нормален для тысяч строк; для
миллионов используйте PostgreSQL с pgvector и индексом.

Явная инициализация расширения:

```python
index.create_extension()   # загружает sqlite-vec или выполняет CREATE EXTENSION vector
```

### Обслуживание

```python
index.add(instance)          # закодировать и сохранить один вектор
index.add_many(instances)    # пакетно закодировать и сохранить
index.remove(instance)       # очистить вектор, строку оставить
```

`add`/`add_many` возвращают атрибуты объекта после сохранения, поэтому ваши
модели сохраняют заданные значения.

Размерность запроса проверяется сразу: запрос неправильной длины бросает
`ValueError` даже на пустой таблице. Строки, у которых длина сохранённого
вектора не совпадает с `dimensions`, пропускаются.

## RAG-harness

```python
from sqlsymphony_orm import AgentHarness
from sqlsymphony_orm.ai import HashingEmbeddingClient

harness = AgentHarness(
    Doc,
    "embedding",
    HashingEmbeddingClient(256),
    top_k=3,
    metric="cosine",
    context_columns=["title", "body"],
    max_context_chars=2000,
)
harness.index_documents()
```

### Индексация

```python
harness.index_documents()                    # все строки
harness.index_documents(only_missing=True)   # только строки без вектора
harness.index_documents([doc], columns=["body"])
```

Harness склеивает выбранные колонки через перевод строки, вызывает
`embed_many` один раз на все строки и сохраняет векторы одним `bulk_update`.
Если клиент вернул не то количество векторов, будет `ValueError`, а не
смещение данных.

### Поиск

```python
for hit in harness.retrieve("what is the refund policy?"):
    print(hit.score, hit.text)
    print(hit.instance.pk)
```

`Retrieved` содержит объект модели, расстояние и готовый текст. `similar()`
остаётся доступным и возвращает пары `(instance, distance)`.

### Промпты с цитатами

```python
def my_llm(prompt: str) -> str:
    ...

answer = harness.answer_with_sources("what is the refund policy?", llm=my_llm)
print(answer.text)
print(answer.prompt)          # нумерованный контекст [1] [2]
print([source.instance.pk for source in answer.sources])
```

Шаблон по умолчанию:

```text
Answer the question using only the context below.
If the context does not contain the answer, say that you do not know.

CONTEXT:
[1] ...
[2] ...

QUESTION: <query>
```

Свой шаблон задаётся плейсхолдерами `{context}` и `{question}`:

```python
harness = AgentHarness(
    Doc,
    "embedding",
    embedder,
    prompt_template="Use the notes below.\n\n{context}\n\nUser: {question}\nAssistant:",
)
```

`max_context_chars` обрезает целые источники (добавляя `...`) и останавливается,
когда бюджет исчерпан. Если ничего не найдено, контекст становится
`(no relevant context found)` — форма промпта остаётся стабильной.

`answer()` — тонкая обёртка, возвращающая только `answer_with_sources(...).text`.

## Чанкинг длинных документов

Один вектор на документ теряет детали. Режьте текст и храните по строке на
чанк:

```python
from sqlsymphony_orm import CharField, IntegerField, Model, TextField
from sqlsymphony_orm.ai import AgentHarness, HashingEmbeddingClient, chunk_text

class Chunk(Model):
    source = CharField(max_length=80, null=False)
    position = IntegerField(default=0)
    text = TextField(null=False)
    embedding = TextField(null=True)

Chunk.create_table()
rows = [
    Chunk(source="manual", position=i, text=piece)
    for i, piece in enumerate(chunk_text(long_text, chunk_size=800, overlap=120))
]
Chunk.objects.bulk_create(rows)

harness = AgentHarness(
    Chunk,
    "embedding",
    HashingEmbeddingClient(256),
    context_columns=["source", "text"],
)
harness.index_documents()
```

`chunk_text(text, chunk_size=1000, overlap=100)` режет по границам слов и
оставляет до `overlap` символов целыми словами между соседними чанками.
`overlap` должен быть меньше `chunk_size`. Пустой текст даёт `[]`.

Размер чанка выбирайте под контекст модели эмбеддингов и нужную гранулярность
цитат. Типичная отправная точка — 500–1000 символов с перекрытием 10–20%.

## Стоимость, задержки и приватность

- **Батчи** — `OpenAIEmbeddingClient` отправляет не больше `batch_size` текстов
  за запрос. Большие батчи уменьшают число round trip, но повышают задержку и
  размер неудачного запроса.
- **Кэш** — `CachedEmbeddingClient` превращает повторную индексацию в no-op, а
  повторные запросы делает бесплатными. Размер кэша — по числу разных текстов.
- **Размерность** — `dimensions=256` хранит вчетверо меньше, чем 1024, и часто
  сохраняет большую часть качества поиска; проверяйте на своих данных.
- **Приватность** — `HashingEmbeddingClient` и локальные модели не покидают
  машину. `OpenAIEmbeddingClient` отправляет индексируемый текст и каждый
  запрос на настроенный endpoint. Не индексируйте данные, которые нельзя
  отправлять.
- **Затраты** — у облачного провайдера стоимость растёт с объёмом текста и
  числом запросов. Индексируйте один раз, переиндексируйте только изменённые
  строки (`only_missing=True` плюс свой флаг изменения) и кэшируйте повторные
  запросы.

## Тестирование пайплайна

В юнит-тестах используйте `HashingEmbeddingClient` — быстро, детерминированно и
без сети:

```python
def test_retrieval():
    harness = AgentHarness(Doc, "embedding", HashingEmbeddingClient(64), top_k=1)
    harness.index_documents()
    assert harness.similar("refund")[0][0].title == "refunds"
```

Для сквозной проверки реального провайдера держите небольшой golden-набор
запросов и проверяйте, что нужный документ попал в top *k*, а не фиксированный
score.

## Диагностика

| Симптом | Причина и решение |
| --- | --- |
| `ImportError: ... requires openai` | Установите extra: `pip install "sqlsymphony-orm[ai]"` |
| `ImportError: ... requires sentence-transformers` | Установите `sqlsymphony-orm[ai-local]` |
| `ValueError: dimensions is required` | У клиента `dimensions = None`; передайте `dimensions=` |
| `ValueError: Unknown vector column` | Имя колонки не является полем модели |
| `ValueError: Query vector has N dimensions` | Размер запроса не совпадает с индексом |
| Все cosine-расстояния 1.0 | Векторы нулевые (пустой текст) или другое пространство токенов |
| Медленные запросы на SQLite | Scan-путь точный; добавьте `sqlite-vec` или переезжайте на pgvector |
| Ошибка оператора pgvector | Колонка должна быть реальным `vector`, а не `text` |

## См. также

- [Туториал: база знаний с RAG](tutorials/rag-knowledge-base.md) — пошаговая
  сборка Q&A-системы.
- [Туториал по провайдерам эмбеддингов](tutorials/embeddings-providers.md) —
  выбор, батчи, кэш и миграция между провайдерами.
- Запустите `examples/13_ai_harness.py`, `examples/17_embeddings_providers.py`,
  `examples/18_rag_chunking.py` и `examples/19_semantic_search.py`.
