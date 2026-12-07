# Новости с историей из Finnhub — основа для визуализаций /sentiment:
# Media Coverage, Media Buzz, News Sentiment, News Score.
#
# ШАГ 1. get_news_day(symbol, day)
#   получает:  тикер ("AAPL") и день (дата)
#   отдаёт:    список статей за этот день
#
# ШАГ 2. get_news_history(symbol, days)
#   получает:  тикер и сколько дней назад смотреть (7, 30, 90)
#   отдаёт:    все статьи за эти дни одним списком, у каждой — оценка VADER
#
# ШАГ 3. по дням / неделям: сколько bullish, neutral, bearish (pandas)

import requests

from core.config import FINNHUB_KEY

FINNHUB_URL = "https://finnhub.io/api/v1/company-news"


def get_news_day(symbol, day):
    payload = {'symbol': symbol,
                'from' : day , 
                'to' : day,
                'token' : FINNHUB_KEY}
    r = requests.get(FINNHUB_URL,params = payload)
    return r.json()

