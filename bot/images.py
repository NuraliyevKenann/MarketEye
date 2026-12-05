"""Картинки для сообщений: широкий баннер с логотипом компании."""
import io

from PIL import Image

BANNER_SIZE = (1200, 600)  # 2:1 — Telegram показывает такие без размытых полос по бокам


def make_banner(logo_bytes):
    """Квадратный логотип -> широкий баннер с фоном цвета логотипа. PNG в байтах."""
    logo = Image.open(io.BytesIO(logo_bytes)).convert("RGBA")
    width, height = BANNER_SIZE

    # Фон: цвет левого верхнего угла логотипа (у логотипов Finnhub фон сплошной).
    # Если угол прозрачный (иконка сайта) — белый фон
    r, g, b, a = logo.getpixel((2, 2))
    background = (r, g, b) if a > 200 else (255, 255, 255)
    banner = Image.new("RGB", BANNER_SIZE, background)

    # Большой логотип (Finnhub, уже с отступами внутри) — на всю высоту,
    # маленькую иконку сайта — поменьше, чтобы не расплылась
    big = logo.width >= 500
    target = height if big else min(height // 2, logo.width * 2)
    logo = logo.resize((target, target), Image.LANCZOS)
    left = (width - target) // 2

    if big and a > 200:
        # Фон бывает градиентом: растягиваем крайние столбики пикселей логотипа
        # влево и вправо, чтобы не было видно швов
        side = left + 1
        left_strip = logo.crop((0, 0, 1, target)).resize((side, target))
        right_strip = logo.crop((target - 1, 0, target, target)).resize((width - left - target + 1, target))
        banner.paste(left_strip, (0, 0))
        banner.paste(right_strip, (left + target - 1, 0))

    banner.paste(logo, (left, (height - target) // 2), logo)

    buf = io.BytesIO()
    banner.save(buf, format="PNG")
    return buf.getvalue()
