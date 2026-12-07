"""История цен напрямую из Yahoo Finance (без yfinance).

yfinance перед каждым запросом проходит у Yahoo «авторизацию» (cookie + crumb),
и этот шаг иногда зависает на 30+ секунд. Эндпоинт графика /v8/finance/chart
авторизации не требует — отвечает за доли секунды.
"""
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

# Отдельные потоки для медленных запросов yfinance
_pool = ThreadPoolExecutor(max_workers=4)

# «Предохранитель»: если yfinance завис, не спрашиваем его 5 минут
_yahoo_down_until = 0
PAUSE_AFTER_FAIL = 5 * 60


def quick(fn, default, timeout=6):
    """Выполнить fn() не дольше timeout секунд. Завис или упал — вернуть default.

    Нужно для yfinance: иногда он висит по 30+ секунд на «авторизации» у Yahoo.
    После сбоя 5 минут сразу возвращаем default, не тратя время на ожидание.
    """
    global _yahoo_down_until
    if time.time() < _yahoo_down_until:
        return default
    try:
        result = _pool.submit(fn).result(timeout=timeout)
    except Exception:
        _yahoo_down_until = time.time() + PAUSE_AFTER_FAIL
        return default
    # Пустой ответ — тоже признак, что Yahoo не отдаёт данные
    if result is None or (hasattr(result, "__len__") and len(result) == 0):
        _yahoo_down_until = time.time() + PAUSE_AFTER_FAIL
    return result

HOSTS = ["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com"]
HEADERS = {"User-Agent": "Mozilla/5.0"}  # без этого Yahoo может отказать


def yahoo_history(symbol, period="1mo", interval="1d"):
    """Таблица цен как у yfinance: индекс — дата/время, колонки Open/High/Low/Close/Volume.

    period: 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y …   interval: 5m, 30m, 1h, 1d …
    Если данных нет — пустая таблица.
    """
    for host in HOSTS:
        try:
            resp = requests.get(
                f"{host}/v8/finance/chart/{symbol}",
                params={"range": period, "interval": interval},
                headers=HEADERS,
                timeout=10,
            )
            result = resp.json()["chart"]["result"]
        except Exception:
            continue  # этот хост не ответил — пробуем следующий
        if not result or "timestamp" not in result[0]:
            return pd.DataFrame()

        data = result[0]
        quote = data["indicators"]["quote"][0]
        tz = data["meta"].get("exchangeTimezoneName", "America/New_York")
        index = pd.to_datetime(data["timestamp"], unit="s", utc=True).tz_convert(tz)
        table = pd.DataFrame(
            {
                "Open": quote.get("open"),
                "High": quote.get("high"),
                "Low": quote.get("low"),
                "Close": quote.get("close"),
                "Volume": quote.get("volume"),
            },
            index=index,
        )
        return table.dropna(subset=["Close"])  # Yahoo иногда отдаёт пустые точки
    return pd.DataFrame()
