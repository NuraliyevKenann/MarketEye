import os
from dotenv import load_dotenv

# Загружаем переменные из файла .env
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN не найден в .env")

# Ключ Alpha Vantage (новости и настроение). Бесплатно: 25 запросов в день
ALPHAVANTAGE_KEY = os.getenv("ALPHAVANTAGE_KEY")

# Ключ Finnhub (новости с историей). Бесплатно: 60 запросов в минуту
FINNHUB_KEY = os.getenv("FINNHUB_KEY")
