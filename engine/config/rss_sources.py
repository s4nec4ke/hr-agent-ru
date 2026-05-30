"""
RSS-источники для rss_collector. Каждый источник полит независимо, вакансии
после title-фильтра кладутся в `vacancies/parsing result/` в едином формате
с Telegram-парсером — дальше их обрабатывает /hr-collect.

Поле `name` используется как идентификатор канала (попадает в шапку .txt и
в card.md «Канал»). `lookback_days` применяется только при первом запуске
(rss_state.json пустой), чтобы не вывалить весь архив фида.
"""

RSS_SOURCES = [
    {
        "name": "weworkremotely",
        "url": "https://weworkremotely.com/remote-jobs.rss",
        "active": True,
        "lookback_days": 14,
    },
    # Сюда легко добавляются другие борды — структура идентичная.
    # Пример (закомментировано, можно включить когда понадобится):
    # {
    #     "name": "remoteok-crypto",
    #     "url": "https://remoteok.com/remote-crypto-jobs.rss",
    #     "active": False,
    #     "lookback_days": 30,
    # },
]
