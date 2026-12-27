# Шлюзы моделей

Шаг 1 (без живого ключа): записанные ответы для тестов; шаг 2: `AnthropicGateway` и `OpenAICompatGateway` на `httpx`,
проверены **только на подставном транспорте** (`httpx.MockTransport`). Ни одного живого вызова не делалось.

| Файл | Что |
|---|---|
| `recorded.py` | `RecordedGateway`: ответы и сбои по списку; воспроизведение хода |
| `anthropic.py` | Anthropic Messages API |
| `openai_compat.py` | свой сервер с протоколом OpenAI Chat Completions, адрес задаётся снаружи (`base_url`) |
| `wire.py` | общее: журнал отправленного, запрос, разбор ошибок, `Retry-After` |
| `pricing.py`, `prices.toml` | цены за токены; файл правит человек |
| `keys.py`, `set_key.py` | ключ в хранилище Windows через `keyring` |
| `base.py` | ошибки и протоколы |

## Ключи

Хранилище Windows (`keyring`), служба `analyst-desktop/model-key`, имя — имя подключения. Ввод владельцем:

    python -m analyst.models.set_key <имя подключения>

Ввод скрытый. Ключ берётся перед каждой отправкой; нет ключа — ошибка настройки (`config`) до отправки. Ключ не попадает
в журнал, ошибки (`redact`) и `repr` (`Secret`, `repr(gateway)`). Сервер без ключа (свой, локальный): `key_name` не задавать.

## Деньги

`prices.toml`: вход, чтение кеша, запись кеша, выход, цена за миллион токенов; рядом `source` и `as_of`. Нужны все четыре цены.
Нет цены у модели — `ModelConfigError`, не ноль; цену 0 для своего сервера человек пишет сам. Цены Anthropic взяты со страницы
Prompt caching (таблица Pricing) на 2026-12-25. Haiku 5.5 не внесён: цена зависит от длины запроса, у шлюза одна цена на модель.

`Usage.input_tokens` = весь вход (обычный + чтение кеша + запись кеша), `cached_tokens` = чтение кеша, `money` — по ценам файла.
Сервер без `usage` в ответе — ошибка протокола (расход не посчитать), а не бесплатный ответ.

## Ошибки и повторы

Шлюз сам не повторяет: повторы и ожидание делает цикл агента (учитывает `retry_after`, не больше 120 с).
Предел времени на один вызов: `timeout` (по умолчанию 600 с: 16000 токенов с размышлениями без стриминга; предел времени хода всё равно остановит ход, цикл ограничивает вызов остатком времени). 429 (кроме предела расходов `enforced_spend_limit_reached`),
408, 409, 5xx, 529, тайм-аут и обрыв — `retryable`. 401 и 403 — `auth`, 400/404/413/422 — `request`, `x-should-retry: false` —
не повторять. Мусор вместо JSON, нет полей — `protocol`. `refusal` и `content_filter` — `refusal`. Без стриминга (при 16000 токенов и размышлениях ответ может идти долго; предел времени вызова настраивается).

## Размышления и неизменная история (Anthropic)

У Opus 5.5/5.6 и Sonnet 5.5/5.6 размышления включены по умолчанию (`adaptive`), выключить нельзя (`disabled` даёт 400); поле `thinking`
шлюз не шлёт. Текст размышлений по умолчанию пустой (`display: omitted`), но блок с подписью (`signature`) нужен. По странице
Thinking with tool use: внутри цикла инструментов ход ассистента возвращается целиком, каждый `thinking` и `redacted_thinking`
в исходном порядке; правка, перестановка, пропуск части — 400; потеря всех — модель теряет ход мысли. Поэтому:
- `ModelReply.raw` = блоки `content` ответа как пришли; шлюз отправляет ход ассистента ровно из них (и только из них, если `raw` есть).
- Подпись блока привязана к `system`, `tools` и всем прошлым сообщениям. Изменилось что-то до блока — у Opus/Sonnet 5.6 400, у 5.5
  «возможно 400 или молчаливая работа по чужим размышлениям». Поэтому история только дописывается (см. `agent/README.md`), `system`
  и `tools` собираются один раз за ход.
- `cache_control` на блоке размышлений даёт 400: метка ставится только на последний блок последнего сообщения (user) и на `system`.
- Оборванный ответ: `tool_use` убирается, размышления остаются (см. `agent/README.md`).
- `max_tokens` включает размышления: по умолчанию 16000, настройка. `effort` (`output_config.effort`) — настройка, по умолчанию не
  отправляется. Для обоих `prefix check` не важен (параметры не сравниваются).
- Не использовано: `thinking.block_binding` (бета `thinking-binding-controls-2026-08-01`) и `input_transformations`. При желании следить, не ломается ли
  история, их можно включить позже: заголовок бета и журнал `input_transformations` ответа.

## Кеш Anthropic

Точки `cache_control` (разрешено до 4): конец блока `system` (покрывает и инструменты) и последний блок последнего сообщения.
Запись в кеш идёт только в точках, проверка смотрит назад на 20 блоков и находит запись прошлого шага, потому что история только
растёт; серия `tool_use` или `tool_result` подряд считается одной позицией. Метка «переезжает» на новый последний блок: сама метка
в сравнение содержимого не входит. Минимум для кеша 512 токенов у Sonnet 5.5; ниже API молча не кеширует (смотри `cache_*` в `usage`).

## Что нашлось на странице миграции на 2026-10-21

(`/docs/en/api/migration-2026-10-21`.) Нас задевает или может задеть:
- `temperature`, `top_p`, `top_k` дают 400 в любом значении. Шлюз их не отправляет (есть тест).
- SDK шлют ключ как `Authorization: Bearer`; сервер принимает ключ и в `x-api-key` (сказано на странице), шлюз шлёт `x-api-key`, как в примерах cURL.
  Если появится прокси, читающий заголовки, это место надо сверить.
- Блоки `document` в сообщениях ассистента и `citations` в сообщениях пользователя дают 400: шлюз таких блоков не формирует,
  а блоки из `raw` возвращает как пришли.
- Остальное (типы `MessageParam`, compaction в tool runner, Text Completions, `betas` у Models, лицензия SDK) относится к SDK, которого мы не используем.

## Документация, с которой сверено (прочитана 2026-12-25)

- Prompt caching: https://platform.claude.com/docs/en/build-with-claude/prompt-caching (точки, поля `usage`, цены, минимумы)
- Ошибки и повторы: https://platform.claude.com/docs/en/api/errors (коды, `x-should-retry`, `retry-after`, `request-id`)
- Вызовы инструментов: https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls (`tool_use`, `tool_result` первыми, `is_error`)
- Причины остановки: https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons
- Размышления в цикле инструментов: https://platform.claude.com/docs/en/build-with-claude/thinking/reference/tool-use
- Блоки размышлений и как их возвращать: https://platform.claude.com/docs/en/build-with-claude/thinking/reference/blocks
- Настройка размышлений, `effort`, `max_tokens`: https://platform.claude.com/docs/en/build-with-claude/thinking/reference/configuration
- Проверка начала запроса: https://platform.claude.com/docs/en/build-with-claude/preserved-thinking/prefix-checks
- Миграция на 2026-10-21: https://platform.claude.com/docs/en/api/migration-2026-10-21
- Рассуждения у сервера vLLM (поле `reasoning`, назад не возвращать): https://docs.vllm.ai/en/latest/features/reasoning_outputs.html
- OpenAI Chat Completions, объект ответа: https://developers.openai.com/api/reference/resources/chat (`tool_calls[].function.arguments` — строка JSON,
  `finish_reason`, `usage.prompt_tokens_details.cached_tokens`, `max_completion_tokens` вместо устаревшего `max_tokens`)

Не подтверждено по документации (страница guide описывает Responses API): точная форма сообщений `role: tool` и `tool_calls` в запросе
Chat Completions. Сделано по описанию объекта ответа и обычной совместимости серверов; на живом сервере не проверялось.
Заголовок `anthropic-version` взят из примеров документации (2026-10-21), переопределяется параметром `version`.
