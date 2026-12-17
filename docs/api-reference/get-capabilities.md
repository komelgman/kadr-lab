---
status: implemented-subset
---

# `GET /api/v1/capabilities`

[К справочнику API](README.md#методы)

## Действующий контракт

`GET /api/v1/capabilities` возвращает `200 OK` и следующий объект. Для вызова нужны [управляющий токен и допустимые Host/Origin](README.md#доступ-и-url).

```json
{
  "application": "kadr-engine",
  "version": "0.15",
  "open_replicas": true,
  "subtitles": true,
  "subtitle_formats": ["srt", "vtt", "ass", "ssa"],
  "embedded_text_subtitles": true,
  "subtitle_catalogs": ["gestdown", "opensubtitles"],
  "allowed_subtitle_catalogs": [],
  "max_interval_s": 60,
  "stages": ["recognition", "translation", "synthesis", "mix"],
  "source_kinds": ["file", "torrserver", "pcm_stream"],
  "continuous_playback": true,
  "persistent_history": true,
  "trace": true,
  "orchestration": "langgraph",
  "profiles": [{"id":"ru-single-voice-react","version":"5"}],
  "archive_audio": true,
  "source_analysis": true,
  "recording": ["save_text", "save_inputs", "save_stage_audio"]
}
```

`max_interval_s` ограничивает только конечный отрезок с `range`. Непрерывный просмотр поддерживает локальный файл, [TorrServer](post-sessions.md#просмотр-выбранного-файла-torrserver) и [поступающий PCM](post-sessions.md#поступающий-звук-pcm) с известным концом до 24 часов. Список `stages` описывает операции. Наличие весов и готовность моделей проверяются при подготовке.

`open_replicas` указывает, что при непрерывном просмотре ReAct может дождаться продолжения оборванной фразы.

Поле `profiles` перечисляет доступные [профили и версии](#встроенный-профиль). В `subtitle_catalogs` перечислены поддерживаемые каталоги, в `allowed_subtitle_catalogs` — разрешённые для этого процесса.

Поле `version` содержит [версию движка](README.md#версия-и-совместимость). При отказе в доступе метод возвращает `403 forbidden`.

## Встроенный профиль

Для нового сеанса движок 0.15 поддерживает профиль `ru-single-voice-react` версии `5`. Клиент передаёт идентификатор и версию при [открытии сеанса](post-sessions.md#запрос). При несовместимости движок возвращает `422 profile_incompatible`.

Параметры `react_v5` управляют выбором действий, сборкой фразы и сверкой с субтитрами. Проверка перевода перед синтезом входит в [граф V5](get-workflows.md) при любых настройках сборки и сверки.

## Связанные команды

- [`POST /api/v1/sessions`](post-sessions.md) — Открыть сеанс просмотра и получить URL озвучки.
