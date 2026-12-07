"""Получение рыночных данных.

Этот файл ничего не знает про Telegram — только данные.
Поэтому потом его же используем для анализа данных и ML.
"""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import urlparse

import pandas as pd
import yfinance as yf

from core import finnhub
from core.yahoo import quick, yahoo_history

# Кэш истории цен Yahoo: (тикер, период) -> (когда скачали, таблица).
# Прошлые цены не меняются — незачем скачивать их заново каждый раз
_history_cache = {}
HISTORY_TTL = 10 * 60  # 10 минут

# Сколько истории скачивать для каждого периода (с запасом, чтобы найти начало периода)
YAHOO_PERIOD = {"1d": "5d", "5d": "1mo", "1mo": "3mo", "6mo": "1y", "1y": "2y"}

# Периоды для кнопок: код -> (подпись, сколько дней назад)
PERIODS = {
    "1d": ("1 день", 1),
    "5d": ("5 дней", 7),      # 5 торговых дней = календарная неделя
    "1mo": ("1 месяц", 30),
    "6mo": ("6 месяцев", 182),
    "1y": ("1 год", 365),
}


class TickerNotFound(Exception):
    """Тикер не найден или по нему нет данных."""


def get_company(ticker):
    """Название компании и домен её сайта (для логотипа).

    Сначала Finnhub (быстро, ~1 сек), если там нет — Yahoo.
    """
    prof = finnhub.profile(ticker)
    if prof and prof.get("name"):
        website = prof.get("weburl")
    else:
        info = yf.Ticker(ticker).info or {}
        prof = {"name": info.get("shortName") or info.get("longName") or ticker}
        website = info.get("website")
    domain = urlparse(website).netloc.removeprefix("www.") if website else None
    return prof["name"], domain


# Finnhub отдаёт страну кодом ('US'), а код ниже ждёт название, как у Yahoo
COUNTRY_NAMES = {
    "US": "United States", "CA": "Canada", "GB": "United Kingdom", "DE": "Germany",
    "FR": "France", "NL": "Netherlands", "CH": "Switzerland", "IE": "Ireland",
    "SE": "Sweden", "DK": "Denmark", "NO": "Norway", "FI": "Finland", "ES": "Spain",
    "IT": "Italy", "BE": "Belgium", "LU": "Luxembourg", "JP": "Japan", "CN": "China",
    "HK": "Hong Kong", "TW": "Taiwan", "KR": "South Korea", "IN": "India",
    "SG": "Singapore", "AU": "Australia", "IL": "Israel", "BR": "Brazil",
    "MX": "Mexico", "AR": "Argentina", "BM": "Bermuda", "KY": "Cayman Islands",
    "UY": "Uruguay", "CL": "Chile", "ZA": "South Africa", "TR": "Turkey", "GR": "Greece",
}


def rating_summary(rec):
    """Строка рейтингов Finnhub -> (средний рейтинг 1..5, ключ как у Yahoo, всего аналитиков).
    1 = strong buy … 5 = strong sell — та же шкала, что recommendationMean у Yahoo."""
    counts = [rec.get(k, 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")]
    total = sum(counts)
    if not total:
        return None, None, 0
    mean = sum((i + 1) * c for i, c in enumerate(counts)) / total
    if mean < 1.5:
        key = "strong_buy"
    elif mean < 2.5:
        key = "buy"
    elif mean < 3.5:
        key = "hold"
    elif mean < 4.5:
        key = "underperform"
    else:
        key = "sell"
    return round(mean, 2), key, total


def company_info(symbol):
    """Данные о компании в том же виде, что yfinance .info — только быстрее и надёжнее.

    Основное — Finnhub. Чего у Finnhub бесплатно нет (сотрудники, отрасль, целевая цена) —
    дополняем из Yahoo, но ждём его не дольше 8 секунд.
    """
    # 4 запроса к Finnhub одновременно, а не по очереди: ~1 сек вместо ~4
    # (Yahoo тоже запускаем сразу — он самый медленный)
    with ThreadPoolExecutor(max_workers=5) as pool:
        f_prof = pool.submit(finnhub.profile, symbol)
        f_metric = pool.submit(finnhub.metrics, symbol)
        f_quote = pool.submit(finnhub.quote, symbol)
        f_recs = pool.submit(finnhub.recommendations, symbol)
        f_yahoo = pool.submit(quick, lambda: yf.Ticker(symbol).info or {}, {})
        prof = f_prof.result() or {}
        m = f_metric.result()
        q = f_quote.result() or {}
        recs = f_recs.result()
        yahoo = f_yahoo.result() or {}
    mean, key, total = rating_summary(recs[0]) if recs else (None, None, 0)

    info = {
        "longName": prof.get("name"),
        "sector": prof.get("finnhubIndustry"),
        "country": COUNTRY_NAMES.get(prof.get("country"), prof.get("country")),
        "website": prof.get("weburl"),
        "currentPrice": q.get("c"),
        "marketCap": prof["marketCapitalization"] * 1e6 if prof.get("marketCapitalization") else None,
        "trailingPE": m.get("peTTM"),
        "forwardPE": m.get("forwardPE"),
        "dividendYield": m.get("currentDividendYieldTTM"),
        "fiftyTwoWeekLow": m.get("52WeekLow"),
        "fiftyTwoWeekHigh": m.get("52WeekHigh"),
        "recommendationMean": mean,
        "recommendationKey": key,
        "numberOfAnalystOpinions": total or None,
    }

    # Дополняем из Yahoo то, чего нет в Finnhub (если Yahoo быстро ответил)
    for field in ("industry", "fullTimeEmployees", "targetMeanPrice"):
        info[field] = yahoo.get(field)
    for field, value in yahoo.items():
        if info.get(field) is None:
            info[field] = value  # пробелы Finnhub (например, у не-американских акций)
    return info


def recommendations_table(symbol):
    """Рейтинги аналитиков таблицей, как yfinance .get_recommendations(): свежий месяц первым."""
    recs = finnhub.recommendations(symbol)
    if recs:
        return pd.DataFrame(recs)
    return quick(lambda: yf.Ticker(symbol).get_recommendations(), default=pd.DataFrame())


def price_targets(symbol):
    """Целевые цены аналитиков (только Yahoo — у Finnhub платно). Ждём не дольше 8 секунд."""
    targets = quick(lambda: yf.Ticker(symbol).analyst_price_targets, default={}) or {}
    if not targets.get("current"):
        q = finnhub.quote(symbol)
        targets = {**targets, "current": q["c"] if q else None}
    return targets


def upgrades_table(symbol):
    """Повышения/понижения рейтингов (только Yahoo — у Finnhub платно)."""
    table = quick(lambda: yf.Ticker(symbol).upgrades_downgrades, default=None)
    return table if table is not None else pd.DataFrame()


def latest_news(symbol, limit=10):
    """Свежие новости в том же виде, что yfinance .news (список с ключом 'content').

    Основное — Finnhub; если пусто — Yahoo.
    """
    items = []
    for a in finnhub.company_news(symbol)[:limit]:
        items.append({
            "content": {
                "title": a.get("headline", ""),
                "summary": a.get("summary", ""),
                "pubDate": pd.Timestamp(a.get("datetime", 0), unit="s", tz="UTC").isoformat(),
                "provider": {"displayName": a.get("source", "")},
                "canonicalUrl": {"url": a.get("url", "")},
            }
        })
    if items:
        return items
    return quick(lambda: yf.Ticker(symbol).news, default=[]) or []


def get_history(ticker, yahoo_period):
    """История цен закрытия из Yahoo, с кэшем на 10 минут."""
    key = (ticker, yahoo_period)
    saved = _history_cache.get(key)
    if saved and time.time() - saved[0] < HISTORY_TTL:
        return saved[1]
    table = yahoo_history(ticker, yahoo_period)
    closes = table["Close"] if not table.empty else table
    if len(closes) >= 2:
        _history_cache[key] = (time.time(), closes)
    return closes


def get_price_change(ticker, period):
    """Текущая цена и её изменение за период.

    Возвращает (цена, изменение, изменение в %).
    Текущая цена — Finnhub (быстро и надёжно), история для периодов — Yahoo.
    """
    q = finnhub.quote(ticker)

    # За 1 день Finnhub даёт всё сам — Yahoo вообще не нужен
    if q and period == "1d":
        return float(q["c"]), float(q["d"]), float(q["dp"])

    closes = get_history(ticker, YAHOO_PERIOD[period])
    if len(closes) < 2:
        raise TickerNotFound(ticker)

    # Самая свежая цена — из Finnhub, если он ответил
    price = q["c"] if q else closes.iloc[-1]

    if period == "1d":
        # За день — сравниваем с закрытием предыдущего торгового дня
        start_price = closes.iloc[-2]
    else:
        days_back = PERIODS[period][1]
        start_date = closes.index[-1] - timedelta(days=days_back)
        # Последняя цена закрытия на дату начала периода или раньше
        start_price = closes[closes.index <= start_date].iloc[-1]

    change = price - start_price
    change_pct = change / start_price * 100
    return float(price), float(change), float(change_pct)
