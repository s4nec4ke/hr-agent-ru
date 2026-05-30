import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR     = Path(__file__).resolve().parent.parent     # engine/
PROJECT_ROOT = BASE_DIR.parent                            # корень проекта
DATA_DIR     = BASE_DIR / "data"

load_dotenv(BASE_DIR / "config" / ".env")

TELEGRAM_API_ID   = int(os.getenv("TELEGRAM_API_ID", "0"))
TELEGRAM_API_HASH = os.getenv("TELEGRAM_API_HASH", "")

PROXY_TYPE     = os.getenv("PROXY_TYPE", "")
PROXY_HOST     = os.getenv("PROXY_HOST", "")
PROXY_PORT     = int(os.getenv("PROXY_PORT", "0")) if os.getenv("PROXY_PORT") else 0

SESSION_PATH = str(DATA_DIR / "telegram_session")


def get_proxy():
    if not PROXY_TYPE or not PROXY_HOST:
        return None
    import socks
    types = {"socks5": socks.SOCKS5, "socks4": socks.SOCKS4, "http": socks.HTTP}
    return (types.get(PROXY_TYPE.lower(), socks.SOCKS5), PROXY_HOST, PROXY_PORT, True, None, None)
