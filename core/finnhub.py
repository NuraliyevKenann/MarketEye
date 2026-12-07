"""Finnhub — официальный API: цена, профиль компании, поиск тикера.

Бесплатно (проверено): quote, stock/profile2, search, stock/recommendation,
stock/metric, company-news. Платно: price-target, upgrade-downgrade, candle.
Лимит: 60 запросов в минуту — поэтому ответы кэшируем.
"""
import time

import requests

from core.config import FINNHUB_KEY

BASE_URL = "https://finnhub.io/api/v1/"

# Кэш: ключ запроса -> (когда получили, ответ)
_cache = {}


def fh_get(path, ttl=60, **params):
    """GET-запрос к Finnhub с кэшем на ttl секунд. При ошибке — None."""
    if not FINNHUB_KEY:
        return None
    key = (path, tuple(sorted(params.items())))
    saved = _cache.get(key)
    if saved and time.time() - saved[0] < ttl:
        return saved[1]
    try:
        resp = requests.get(BASE_URL + path, params={**params, "token": FINNHUB_KEY}, timeout=10)
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        return None
    _cache[key] = (time.time(), data)
    return data


def quote(symbol):
    """Текущая цена. {'c': цена, 'd': изменение, 'dp': изменение %, 'pc': вчерашнее закрытие}.
    Для несуществующего тикера Finnhub отдаёт c = 0 — тогда возвращаем None."""
    data = fh_get("quote", ttl=60, symbol=symbol)
    if not data or not data.get("c"):
        return None
    return data


def profile(symbol):
    """Профиль компании: name, country, weburl, logo, finnhubIndustry… Кэш на сутки."""
    data = fh_get("stock/profile2", ttl=24 * 3600, symbol=symbol)
    return data or None  # для неизвестного тикера приходит пустой словарь


def search_ticker(query):
    """Название компании -> тикер: 'microsoft' -> 'MSFT'. Не нашли — None."""
    data = fh_get("search", ttl=24 * 3600, q=query, exchange="US")
    if not data:
        return None
    for item in data.get("result", []):
        # Берём обычные акции, без точек в тикере (BRK.A и т.п. — отдельные классы)
        if item.get("type") == "Common Stock" and "." not in item.get("symbol", ""):
            return item["symbol"]
    return None


def metrics(symbol):
    """Финансовые показатели: peTTM, forwardPE, 52WeekHigh, marketCapitalization… Кэш на час."""
    data = fh_get("stock/metric", ttl=3600, symbol=symbol, metric="all")
    return (data or {}).get("metric") or {}


def recommendations(symbol):
    """Рейтинги аналитиков по месяцам, свежий месяц первым:
    [{'period': '2026-12-01', 'strongBuy': 22, 'buy': 40, 'hold': 2, 'sell': 0, 'strongSell': 0}, …]"""
    return fh_get("stock/recommendation", ttl=3600, symbol=symbol) or []


def company_news(symbol, days=3):
    """Новости компании за последние days дней, свежие первыми."""
    from datetime import date, timedelta

    today = date.today()
    data = fh_get(
        "company-news", ttl=600, symbol=symbol,
        **{"from": (today - timedelta(days=days)).isoformat(), "to": today.isoformat()},
    )
    return sorted(data or [], key=lambda a: a.get("datetime", 0), reverse=True)


def resolve_ticker(text):
    """То, что ввёл пользователь, -> настоящий тикер.

    'msft' -> 'MSFT' (тикер существует), 'microsoft' -> 'MSFT' (нашли поиском).
    Если ничего не нашли — возвращаем как есть, в верхнем регистре.
    """
    text = text.strip()
    upper = text.upper()
    if quote(upper):
        return upper
    return search_ticker(text) or upper
