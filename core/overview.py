# Информация о компании для команды /overview.
#
# ЦЕЛЬ: функция get_overview(symbol)
#   получает:  тикер ("AAPL")
#   отдаёт:    словарь с данными о компании, например:
#              {'name': 'Apple Inc.', 'sector': 'Technology', 'market_cap': 5118960861184, ...}
#
# Бот возьмёт этот словарь и красиво покажет его в Telegram.

from core.market import company_info


def get_overview(symbol):
    # Данные в том же виде, что yfinance .info, но из Finnhub (быстро) + Yahoo для недостающего
    info = company_info(symbol)

    # Свой словарь: 'наш ключ': значение из info по ключу yfinance
    overview = {
        'name': info.get('longName'),
        'sector': info.get('sector'),
        'industry': info.get('industry'),
        'country': info.get('country'),
        'employees': info.get('fullTimeEmployees'),
        'price': info.get('currentPrice'),
        'market_cap': info.get('marketCap'),
        'pe': info.get('trailingPE'),
        'forward_pe': info.get('forwardPE'),
        'dividend_yield': info.get('dividendYield'),
        'low_52w': info.get('fiftyTwoWeekLow'),
        'high_52w': info.get('fiftyTwoWeekHigh'),
        'target_price': info.get('targetMeanPrice'),
        'recommendation': info.get('recommendationKey'),
        'analysts': info.get('numberOfAnalystOpinions'),
    }

    # Оценка из 10. Yahoo даёт рейтинг от 1 (активно покупать) до 5 (продавать):
    # 1 -> 10 баллов, 5 -> 0 баллов
    mean = info.get('recommendationMean')
    if mean is None:
        overview['score'] = None
    else:
        overview['score'] = round((5 - mean) / 4 * 10, 1)

    return overview
