# Настроение новостей для команды /sentiment.
#
# ЦЕЛЬ: функция get_sentiment(symbol)
#   получает:  тикер ("NKE")
#   отдаёт:    словарь: общее настроение + список статей с их оценками
#
# Новости — из yfinance, оценка настроения — VADER.

import yfinance as yf
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

# Анализатор настроения. Создаём один раз — он загружает словарь слов
analyzer = SentimentIntensityAnalyzer()


def get_sentiment(symbol):
    ticker = yf.Ticker(symbol)
    main = ticker.news

    mood = []
    for article in main:
        content = article['content']

        title = content['title']
        summary = content['summary']

        score = analyzer.polarity_scores(title + ' ' + summary)['compound']

        item = {
            'title': title,
            'summary': summary,
            'pubDate': content['pubDate'],
            'provider': content['provider']['displayName'],
            'url': content['canonicalUrl']['url'],
            'score': score,
        }
        mood.append(item)

    sum_score = 0
    positive = 0
    negative = 0
    neutral = 0
    for item in mood:
        sum_score += item['score'];
        if item['score'] > 0.05 :
            positive +=1
        elif item['score'] < -0.05 :
            negative +=1 
        else :
            neutral += 1

    average = (sum_score / len(mood))

    return {
        'average': average,
        'mood': mood,
        'positive': positive,
        'negative': negative,
        'neutral': neutral,
    }

