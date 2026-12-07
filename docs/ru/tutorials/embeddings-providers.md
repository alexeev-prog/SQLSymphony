# Туториал: выбор и настройка провайдеров эмбеддингов

От эмбеддингов зависит качество поиска и его стоимость. Этот гайд сравнивает
три встроенных провайдера, показывает батчи и кэш и объясняет, что менять при
миграции.

## Как выбрать

| Требование | Рекомендуемый клиент |
| --- | --- |
| Тесты, CI, офлайн-демо | `HashingEmbeddingClient` |
| Лучшее качество при минимуме операций | `OpenAIEmbeddingClient` |
| Данные не должны покидать машину | `LocalEmbeddingClient` |
| Сервер только на CPU, небольшой размер | `LocalEmbeddingClient` (sentence-transformers) |
| Уже есть GGUF-модели | `LocalEmbeddingClient` (`backend="llama"`) |
| Внутренний сервис эмбеддингов | свой `EmbeddingClient` |

У всех клиентов общий интерфейс, поэтому harness и векторный индекс не меняются
при переключении.

## Офлайн: эмбеддинги на хешах

```python
from sqlsymphony_orm.ai import HashingEmbeddingClient

embedder = HashingEmbeddingClient(dimensions=256, normalize=True)
embedder.embed("refund policy")
```

- детерминированный и без зависимостей;
- воспроизводим между процессами и машинами;
- сопоставляет только общие токены — без синонимов и семантики.

Используйте его в юнит-тестах, при отладке пайплайна до выбора модели и в
демонстрациях, которые должны работать без сети.

## Облако: эмбеддинги OpenAI

### Настройка

```bash
pip install "sqlsymphony-orm[ai]"
export OPENAI_API_KEY="sk-..."
```

```python
import os

from sqlsymphony_orm.ai import OpenAIEmbeddingClient

embedder = OpenAIEmbeddingClient(
    "text-embedding-3-small",
    api_key=os.environ["OPENAI_API_KEY"],
    dimensions=512,
    batch_size=64,
    normalize=True,
    timeout=30.0,
    max_retries=2,
)
```

### Что делает каждая опция

| Опция | Эффект |
| --- | --- |
| `model` | Имя модели; зафиксируйте его и храните вместе с данными |
| `dimensions` | Усечение векторов `text-embedding-3-*` (меньше индекс и стоимость) |
| `batch_size` | Максимум текстов на запрос; большие батчи уменьшают round trip |
| `normalize` | L2-нормализация возвращённых векторов |
| `timeout` | Таймаут запроса, передаётся клиенту OpenAI |
| `max_retries` | Число повторов временных сбоев (0 отключает) |
| `retry_delay` | Базовая задержка; клиент делает экспоненциальный backoff |

`embed_many([])` возвращает `[]` без запроса.

### Компромисс размера батча

- маленькие батчи: больше запросов, меньше задержка на запрос, меньше радиус
  поражения при сбое;
- большие батчи: меньше round trip, выше пропускная способность, но один сбой
  повторяет весь батч.

Начните с 64 и измеряйте. Клиент проверяет, что вернулись все элементы; короткий
ответ бросает `ValueError`, а не оставляет дырки.

### Стоимость и хранение

Стоимость растёт с объёмом индексируемого текста и числом запросов. Важнее
всего два рычага:

- `dimensions` — 512-мерный вектор занимает вдвое меньше места, чем 1024, и
  часто почти не теряет качество;
- `only_missing=True` — не переэмбеддивает неизменённые строки.

Грубая формула для планирования:

```text
cost ≈ (indexed_tokens + query_tokens) × price_per_token
storage ≈ rows × dimensions × 4 bytes
```

Подставляйте актуальные цены провайдера; не берите цифры из статей.

## Локально: sentence-transformers

```bash
pip install "sqlsymphony-orm[ai-local]"
```

```python
from sqlsymphony_orm.ai import LocalEmbeddingClient

embedder = LocalEmbeddingClient(
    "sentence-transformers/all-MiniLM-L6-v2",
    backend="sentencetransformers",
    dimensions=384,
    normalize=True,
    batch_size=32,
)
```

- модель скачивается один раз при первом использовании;
- инференс идёт на CPU или GPU в зависимости от сборки torch;
- `normalize=True` делает cosine-расстояние эквивалентным ранжированию по
  скалярному произведению;
- `batch_size` передаётся в `SentenceTransformer.encode`.

Выбирайте модель по языку и размеру. Для мультиязычных корпусов нужна
мультиязычная модель; для узкого домена может понадобиться дообучение.

## Локально: llama-cpp (GGUF)

```bash
pip install "sqlsymphony-orm[ai]"
```

```python
from sqlsymphony_orm.ai import LocalEmbeddingClient

embedder = LocalEmbeddingClient(
    "models/nomic-embed-text.gguf",
    backend="llama",
    dimensions=768,
    n_ctx=2048,
)
```

llama-cpp кодирует по одному тексту; клиент сам обходит `embed_many`. Лишние
keyword-аргументы (например, `n_ctx`) уходят в конструктор `Llama`.

## Кэшируем всё горячее

```python
from sqlsymphony_orm.ai import CachedEmbeddingClient, HashingEmbeddingClient

embedder = CachedEmbeddingClient(
    HashingEmbeddingClient(256),
    max_size=8192,
    ttl=24 * 3600,
)

embedder.embed_many(["refund policy", "refund policy", "shipping"])
print(embedder.stats())   # misses считаются по вхождениям, hits — по повторам
```

`embed_many` отправляет только уникальные недостающие тексты. Размер кэша —
по числу разных документов плюс рабочий набор запросов. `ttl=0` отключает
истечение.

Для продакшен-сервиса стоит завернуть кэш в собственное хранилище, чтобы
рестарты его не теряли.

## Свой провайдер

Подойдёт любой класс с `embed`, `embed_many` и (необязательно) `dimensions`:

```python
from sqlsymphony_orm.ai import EmbeddingClient


class InternalClient(EmbeddingClient):
    dimensions = 768

    def __init__(self, url: str) -> None:
        self.url = url

    def embed(self, text: str) -> list[float]:
        return self.embed_many([text])[0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        ...  # вызовите сервис и верните по вектору на текст
```

Если `embed_many` вернёт меньше векторов, чем текстов, harness бросит
`ValueError` — это намеренно, смещённые векторы портят индекс.

## Миграция между провайдерами

Пространства векторов не взаимозаменяемы. При смене модели, размерности или
нормализации:

1. остановите индексацию;
2. очистите сохранённые векторы (`Chunk.objects.filter(...).update(embedding=None)`
   или обновление всей таблицы);
3. пересоберите индекс новым клиентом;
4. прогоните оценочный набор заново.

Смешивание векторов двух моделей в одной колонке молча даёт бессмысленных
соседей, поэтому частичной миграции быть не должно.

## Измеряем качество

Держите golden-набор и измеряйте recall@k, а не один score:

```python
CASES = [
    ("how long does delivery take", "shipping"),
    ("when are refunds issued", "refunds"),
]

def recall_at_k(harness, k: int = 3) -> float:
    hits = 0
    for question, expected in CASES:
        titles = [hit.instance.title.lower() for hit in harness.retrieve(question, k=k)]
        hits += int(expected in titles)
    return hits / len(CASES)
```

Сравнивайте провайдеров на одинаковом чанкинге и `k`. Большая модель не всегда
лучше для коротких фрагментов.

## Диагностика

| Симптом | Причина |
| --- | --- |
| `ImportError: ... openai` | `pip install "sqlsymphony-orm[ai]"` |
| `ImportError: ... sentence-transformers` | `pip install "sqlsymphony-orm[ai-local]"` |
| `ValueError: batch_size must be positive` | Передайте `batch_size >= 1` |
| Ретраи не срабатывают | `max_retries=0`; поставьте больше нуля |
| Векторы не нормализованы | `normalize=False` (по умолчанию у OpenAI) |
| Качество упало после изменения | Переэмбеддите все строки; не смешивайте модели |
| Первый вызов долгий | Загрузка/скачивание локальной модели; прогрейте на старте |

## Дальше

- [Туториал: база знаний с RAG](rag-knowledge-base.md) — провайдеры в полном
  пайплайне.
- [Гид по AI и поиску](../ai.md) — справочник API и диагностика.
- `examples/17_embeddings_providers.py` — запускаемое сравнение.
