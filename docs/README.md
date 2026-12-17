# Документация «Кадра»

«Кадр» переводит речь в видео на русский язык по ходу просмотра. В лаборатории можно сравнить исходную и русскую дорожки, открыть историю сеанса и проследить, как движок перевёл отдельную реплику.

[Презентации](presentations/README.md) · [Установка и первый запуск](../infra/README.md) · [Сборка установщика](../infra/setup/README.md#сборка) · [Запуск из исходников](../src/README.md#запуск-лаборатории) · [API плеера](api-reference/README.md#как-начать-просмотр)

## Порядок чтения

| Документ | Что можно проверить |
|---|---|
| [Требования к системе](requirements.md) | Сценарии просмотра и интеграции, границы MVP, показатели качества и способы приёмки |
| [Архитектура · ADD](architecture.md) · проект документа | [Стратегия](architecture.md#стратегия-решения), [обработка звука](architecture.md#технические-решения-по-обработке-звука), [ReAct V5](architecture.md#интеллектуальное-ядро), [результаты перевода](architecture.md#оценка-перевода-на-golden-dataset-v14), [методика оценки](architecture.md#как-измеряли-качество-текста), [сквозная проверка на 15 клипах](architecture.md#приложение-в-сквозная-проверка-на-15-клипах), [риски](architecture.md#архитектурные-риски) и [глоссарий](architecture.md#глоссарий) |
| [Развёртывание на компьютере пользователя](architecture.md#развёртывание) | [Режимы установки](architecture.md#режимы-установки), [ресурсы](architecture.md#расчёт-ресурсов), [сборка и запуск](../infra/README.md), [проверка на чистой Windows](architecture.md#проверка-установки-на-чистой-машине) |
| [Сравнение вариантов V5](architecture.md#оценка-перевода-на-golden-dataset-v14) | Шесть вариантов на сохранённых входах и [сквозной проход с общим бюджетом на 1×](architecture.md#сквозной-проход-с-общим-бюджетом) |
| [Проверка качества на независимых данных](architecture.md#приложение-г-проверка-качества-на-независимых-данных) | «Диалоги» и FLEURS с субтитрами и без них, [результаты по языкам](architecture.md#результаты-по-языкам), [анализ ошибок](architecture.md#анализ-ошибок) |
| [Запросы к моделям](architecture.md#приложение-а-запросы-к-моделям) | [Reason](architecture.md#а1-reason-до-сборки) · [Reconcile](architecture.md#а3-reconcile) · [Translate](architecture.md#а4-translate) · [Проверка и доработка перевода](architecture.md#а5-evaluatoroptimizer) |
| [Проверка готового перевода](architecture.md#допуск-перевода-к-синтезу) | [Выбор варианта и ограничения](adr/ADR-009-Допуск-перевода-к-синтезу.md) · [Вклад EO на сохранённых входах](architecture.md#вклад-проверки-готового-перевода) · [Решения в потоке](architecture.md#как-бюджет-повлиял-на-проверку-перевода) |
| [Архитектурные решения · ADR](architecture.md#архитектурные-решения) | Обоснование выбора, альтернативы и ограничения. Статус каждого решения указан в его записи |
| [Справочник API](api-reference/README.md) | [Методы версии 0.15](api-reference/README.md#методы) и [условия доступа](api-reference/README.md#доступ-и-url) |
| [Мониторинг по архиву](architecture.md#мониторинг-по-архиву-телеметрии) | [Запуск Grafana и импорт](../infra/observability/README.md) · длительность вызовов, сбои и трассы сеансов |
| [Паузы на 1×, 2× и 3×](load-report.md#паузы-на-разных-скоростях) | Сравнение трёх прогонов одного фильма до последнего решения EO |
| [Производительность V5 с EO на 1×](load-report.md) | [Частота запросов](load-report.md#нагрузка-на-переводчик) · [задержки и тайм-ауты](load-report.md#задержки-и-тайм-ауты) · [старт и воспроизведение на 15 клипах](load-report.md#старт-и-воспроизведение-по-клипам) · [стенд](load-report.md#стенд-и-условия-повторения) |

## Архитектурные схемы

SVG сохраняет компоновку рисунка. Исходник Mermaid описывает связи.

| Рисунок | Раздел ADD | Изображение | Исходник |
|---|---|---|---|
| 1а | [C4 L1 · Приложение «Кадр»](architecture.md#приложение-кадр) | [SVG](images/architecture-c4l1-kadr.svg) | [Mermaid](images/architecture-c4l1-kadr.mmd) |
| 1б | [C4 L1 · Лаборатория](architecture.md#лаборатория) | [SVG](images/architecture-c4l1-lab.svg) | [Mermaid](images/architecture-c4l1-lab.mmd) |
| 2 | [C4 L2 · Контейнеры движка аудиоперевода](architecture.md#c4-l2--контейнеры) | [SVG](images/architecture-c4l2-containers.svg) | [Mermaid](images/architecture-c4l2-containers.mmd) |
| 3 | [C4 L3 · Компоненты сервиса аудиоперевода](architecture.md#c4-l3--сервис-аудиоперевода) | [SVG](images/architecture-c4l3-components-audio.svg) | [Mermaid](images/architecture-c4l3-components-audio.mmd) |
| 4 | [C4 L3 · Компоненты сервиса обогащения контекста](architecture.md#c4-l3--сервис-обогащения-контекста) | [SVG](images/architecture-c4l3-components-context.svg) | [Mermaid](images/architecture-c4l3-components-context.mmd) |
| 5 | [Потоки данных при просмотре и отладке в лаборатории](architecture.md#потоки-данных) | [SVG](images/data-flow.svg) | [Mermaid](images/data-flow.mmd) |
| 6 | [Обработка аудиопотока и формирование озвучки](architecture.md#от-аудиопотока-к-готовой-дорожке) | [SVG](images/audio-stream.svg) | [Mermaid](images/audio-stream.mmd) |
| 7 | [Нейросети и обработка звука](architecture.md#технические-решения-по-обработке-звука) | [SVG](images/audio-models.svg) | [Mermaid](images/audio-models.mmd) |
| 8 | [Диаграмма последовательности обработки аудиопотока](architecture.md#сквозная-последовательность-обработки-аудио) | [SVG](images/sequence-audio-stream.svg) | [Mermaid](images/sequence-audio-stream.mmd) |
| 9 | [ReAct V5 · Интеллектуальное ядро сервиса аудиоперевода](architecture.md#граф-принятия-решений-react-v5) | [SVG](images/translation-core.svg) | [Mermaid](images/translation-core.mmd) |
| 10 | [Диаграмма последовательности уточнения реплики](architecture.md#последовательность-уточнения-реплики) | [SVG](images/sequence.svg) | [Mermaid](images/sequence.mmd) |
| 11 | [ER · Модель данных сеанса](architecture.md#модель-данных--er) | [SVG](images/data-model-er.svg) | [Mermaid](images/data-model-er.mmd) |
| 12 | [Развёртывание движка и лаборатории на Windows x64](architecture.md#развёртывание) | [SVG](images/deployment.svg) | [Mermaid](images/deployment.mmd) |
