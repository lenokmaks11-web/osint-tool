#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Person-OSINT v11.0 — TG Username OSINT Tool
Основной фокус: поиск по TG username → вытягивание номера телефона.

Методы:
1. SangMata bot — история смены юзернеймов, имён, телефонов
2. Contacts sync trick — добавление в контакты для получения номера
3. Telethon API — прямой lookup через Telegram API
4. DSFD / GetContact / Telemetr — дополнительные боты для пробива

v11.0: Полная переработка:
- TG username поиск = основной режим (mode 1)
- Только проверенные рабочие боты (5 штук)
- Парсинг SangMata: история юзернеймов, дат, телефонов
- Contacts sync trick для скрытых номеров
- Чёткие индикаторы совпадений (ПОДТВЕРЖДЕНО / ВОЗМОЖНО)
- Убраны 103 платформы и поиск по движкам (источник мусора)
"""

from __future__ import annotations

import subprocess
import sys
import importlib

_REQUIRED = {
    "aiohttp": "aiohttp>=3.9.0",
    "aiohttp_socks": "aiohttp-socks>=0.8.0",
    "phonenumbers": "phonenumbers>=8.13.0",
    "colorama": "colorama>=0.4.6",
    "fake_useragent": "fake-useragent>=1.4.0",
    "telethon": "Telethon>=1.34.0",
    "certifi": "certifi>=2024.0.0",
    "pystyle": "pystyle>=0.1.0",
}


def _ensure_deps():
    for mod, pkg in _REQUIRED.items():
        try:
            importlib.import_module(mod)
        except ImportError:
            print(f"[SETUP] Установка {pkg} ...")
            try:
                subprocess.check_call(
                    [sys.executable, "-m", "pip", "install", "-q", pkg],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except subprocess.CalledProcessError:
                print(f"[SETUP] ОШИБКА установки {pkg}")


_ensure_deps()

import asyncio
import json
import re
import random
import time
import logging
import traceback
import warnings
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
import ssl as ssl_mod
import certifi
import phonenumbers
from phonenumbers import carrier, geocoder, timezone as ph_tz
from colorama import Fore, Back, Style, init as colorama_init
from pystyle import Colors, Colorate, Write, System

import network_tools
import db_downloader

warnings.filterwarnings("ignore", category=DeprecationWarning)

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

# Принудительно UTF-8 для Windows консоли
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


_SCRIPT_DIR = Path(__file__).resolve().parent
# Базы данных: сначала D:\goog_database (новые скачанные), потом папка рядом со скриптом
_SELF_DB = _SCRIPT_DIR / "database"
_D_DRIVE_DB = Path("D:\\goog_database")
if _D_DRIVE_DB.exists():
    DB_DIR = _D_DRIVE_DB
elif _SELF_DB.exists():
    DB_DIR = _SELF_DB
else:
    DB_DIR = _SELF_DB  # заглушка, всё равно спросят путь
CONFIG_PATH = _SCRIPT_DIR / "config.json"
RESULTS_DIR = _SCRIPT_DIR / "results"
SESSIONS_DIR = _SCRIPT_DIR / "sessions"

DEFAULT_CONFIG: Dict[str, Any] = {
    "telegram_api": {"api_id": "", "api_hash": "", "session_name": "person_osint"},
    "telegram_sessions": [],
    "api_keys": {
        "leakcheck": "",
        "dehashed": "",
        "dehashed_email": "",
        "truecaller": "",
        "truecaller_installation_id": "",
        "intelx": "",
    },
    "settings": {"timeout": 15, "max_concurrent_requests": 40},
}


def load_config() -> Dict[str, Any]:
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                user_cfg = json.load(fh)
            merged = dict(DEFAULT_CONFIG)
            for k, v in user_cfg.items():
                if isinstance(v, dict) and k in merged and isinstance(merged[k], dict):
                    merged[k] = {**merged[k], **v}
                else:
                    merged[k] = v
            return merged
        except Exception as exc:
            logger.warning("Ошибка загрузки config.json: %s", exc)
    return dict(DEFAULT_CONFIG)


def save_config(config: Dict[str, Any]) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(config, fh, ensure_ascii=False, indent=4)
    except Exception as exc:
        print(f"{Fore.RED}[!] Ошибка сохранения конфигурации: {exc}{Style.RESET_ALL}")


# ═══════════════════════════════════════════════════════════════════════════════
# DARK RED COLOR SCHEME
# ═══════════════════════════════════════════════════════════════════════════════
DARK_RED = "\033[38;2;139;0;0m"
BLOOD_RED = "\033[38;2;180;30;30m"
BRIGHT_RED = "\033[38;2;255;60;60m"
GOLD = "\033[38;2;255;180;0m"
DIM_WHITE = "\033[38;2;180;180;180m"
ORANGE = "\033[38;2;255;120;0m"

def print_header(text: str) -> None:
    print(Colorate.Horizontal(Colors.red_to_yellow, f"\n{text}"))

def print_ok(text: str) -> None:
    print(f"{BRIGHT_RED}{text}{Style.RESET_ALL}")

def print_err(text: str) -> None:
    print(f"{Fore.RED}{Style.BRIGHT}{text}{Style.RESET_ALL}")

def print_info(text: str) -> None:
    print(f"{GOLD}{text}{Style.RESET_ALL}")

def print_warn(text: str) -> None:
    print(f"{Fore.LIGHTYELLOW_EX}{text}{Style.RESET_ALL}")

def print_dim(text: str) -> None:
    print(f"{DIM_WHITE}{text}{Style.RESET_ALL}")

def print_found(text: str) -> None:
    print(f"{BRIGHT_RED}{Style.BRIGHT}{text}{Style.RESET_ALL}")

def print_error(text: str) -> None:
    print(f"{Fore.RED}{Style.BRIGHT}{text}{Style.RESET_ALL}")

def input_prompt(prompt: str) -> str:
    return Write.Input(prompt, Colors.red_to_yellow, interval=0.005)

# Индикаторы совпадений
CONFIRMED = f"{BRIGHT_RED}{Style.BRIGHT}[ПОДТВЕРЖДЕНО]{Style.RESET_ALL}"
POSSIBLE  = f"{GOLD}[ВОЗМОЖНО]{Style.RESET_ALL}"
UNVERIFIED = f"{DIM_WHITE}[НЕ ПРОВЕРЕНО]{Style.RESET_ALL}"


# ═══════════════════════════════════════════════════════════════════════════════
# DATA CLASSES
# ═══════════════════════════════════════════════════════════════════════════════
@dataclass
class PhoneRecord:
    raw: str
    e164: str = ""
    national: str = ""
    country_code: str = ""
    region: str = ""
    carrier: str = ""
    line_type: str = ""
    valid: bool = False
    timezones: List[str] = field(default_factory=list)


@dataclass
class UsernameHistoryEntry:
    """Одна запись из истории SangMata."""
    date: str = ""
    username: str = ""
    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    action: str = ""  # "+" добавлен, "-" удалён, ">" изменён


@dataclass
class SangMataResult:
    """Результат парсинга ответа SangMata бота."""
    raw_response: str = ""
    user_id: str = ""
    username_history: List[UsernameHistoryEntry] = field(default_factory=list)
    phones_found: List[str] = field(default_factory=list)
    names_found: List[str] = field(default_factory=list)
    all_usernames: List[str] = field(default_factory=list)
    contact_sync_phone: str = ""  # номер из контактов


# ═══════════════════════════════════════════════════════════════════════════════
# PHONE PARSER
# ═══════════════════════════════════════════════════════════════════════════════
def parse_phone(raw: str, region: str = "US") -> PhoneRecord:
    rec = PhoneRecord(raw=raw)
    try:
        parsed = phonenumbers.parse(raw, region)
        if not phonenumbers.is_valid_number(parsed):
            return rec
        rec.valid = True
        rec.e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
        rec.national = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.NATIONAL)
        rec.country_code = str(parsed.country_code)
        reg_desc = geocoder.description_for_number(parsed, "ru")
        rec.region = reg_desc if reg_desc else ""
        car_desc = carrier.name_for_number(parsed, "en")
        rec.carrier = car_desc if car_desc else ""
        type_map = {
            phonenumbers.PhoneNumberType.MOBILE: "mobile",
            phonenumbers.PhoneNumberType.FIXED_LINE: "landline",
            phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE: "fixed_or_mobile",
            phonenumbers.PhoneNumberType.VOIP: "voip",
            phonenumbers.PhoneNumberType.TOLL_FREE: "toll_free",
        }
        rec.line_type = type_map.get(phonenumbers.number_type(parsed), "unknown")
        tzs = ph_tz.time_zones_for_number(parsed)
        rec.timezones = list(tzs) if tzs else []
    except Exception:
        rec.valid = False
    return rec


def clean_phone(raw: str) -> str:
    """Очистка номера телефона от мусора."""
    clean = re.sub(r'[^\d+]', '', raw)
    # Убираем ведущий 8 для российских номеров
    if clean.startswith('8') and len(clean) == 11:
        clean = '+7' + clean[1:]
    elif not clean.startswith('+') and len(clean) >= 10:
        clean = '+' + clean
    return clean


def is_valid_phone_format(phone: str) -> bool:
    """Базовая проверка что строка выглядит как номер телефона."""
    digits = re.sub(r'[^\d]', '', phone)
    return 10 <= len(digits) <= 15


# ═══════════════════════════════════════════════════════════════════════════════
# USER-AGENT ROTATOR + ASYNC HTTP
# ═══════════════════════════════════════════════════════════════════════════════
class UserAgentRotator:
    _FALLBACK = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36",
    ]

    def __init__(self):
        self._ua = None
        try:
            from fake_useragent import UserAgent as _UA
            self._ua = _UA(fallback=None, browsers=["chrome", "firefox"])
        except Exception:
            pass

    def get(self) -> str:
        try:
            return self._ua.random if self._ua else random.choice(self._FALLBACK)
        except Exception:
            return random.choice(self._FALLBACK)


class AsyncHTTP:
    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.ua_rotator = UserAgentRotator()
        self._session: Optional[aiohttp.ClientSession] = None
        self.timeout = config.get("settings", {}).get("timeout", 10)

    def _get_ssl_context(self) -> Optional[ssl_mod.SSLContext]:
        try:
            ctx = ssl_mod.create_default_context(cafile=certifi.where())
            ctx.check_hostname = False
            ctx.verify_mode = ssl_mod.CERT_NONE
            return ctx
        except Exception:
            return None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            ssl_ctx = self._get_ssl_context()
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                connector=aiohttp.TCPConnector(limit=40, ssl=ssl_ctx, force_close=True),
            )
        return self._session

    async def get(self, url: str, *, extra_headers: Optional[Dict[str, str]] = None,
                  params: Optional[Dict[str, str]] = None) -> Tuple[int, str, Any]:
        for attempt in range(3):
            if attempt > 0:
                await asyncio.sleep([0, 2, 4][attempt])
            try:
                sess = await self._get_session()
                headers = {
                    "User-Agent": self.ua_rotator.get(),
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
                }
                if extra_headers:
                    headers.update(extra_headers)
                async with sess.get(url, headers=headers, params=params, allow_redirects=True) as resp:
                    text = await resp.text(errors="replace")
                    try:
                        data = json.loads(text)
                    except (json.JSONDecodeError, ValueError):
                        data = None
                    if resp.status in (429, 503) and attempt < 2:
                        continue
                    return resp.status, text, data
            except asyncio.TimeoutError:
                if attempt >= 2:
                    return 0, "", None
            except Exception as exc:
                if attempt >= 2:
                    return 0, "", None
        return 0, "", None

    async def post_json(self, url: str, payload: dict = None, *,
                        extra_headers: dict = None) -> Tuple[int, str, Any]:
        for attempt in range(3):
            if attempt > 0:
                await asyncio.sleep([0, 2, 4][attempt])
            try:
                sess = await self._get_session()
                headers = {
                    "User-Agent": self.ua_rotator.get(),
                    "Accept": "application/json,text/html,*/*",
                    "Content-Type": "application/json",
                    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
                }
                if extra_headers:
                    headers.update(extra_headers)
                async with sess.post(url, json=payload or {}, headers=headers) as resp:
                    text = await resp.text(errors="replace")
                    try:
                        data = json.loads(text)
                    except (json.JSONDecodeError, ValueError):
                        data = None
                    if resp.status in (429, 503) and attempt < 2:
                        continue
                    return resp.status, text, data
            except Exception:
                if attempt >= 2:
                    return 0, "", None
        return 0, "", None

    async def post_form(self, url: str, data: dict = None, *,
                        extra_headers: dict = None) -> Tuple[int, str, Any]:
        for attempt in range(3):
            if attempt > 0:
                await asyncio.sleep([0, 2, 4][attempt])
            try:
                sess = await self._get_session()
                headers = {
                    "User-Agent": self.ua_rotator.get(),
                    "Accept": "text/html,*/*",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
                }
                if extra_headers:
                    headers.update(extra_headers)
                async with sess.post(url, data=data or {}, headers=headers) as resp:
                    text = await resp.text(errors="replace")
                    try:
                        data = json.loads(text)
                    except (json.JSONDecodeError, ValueError):
                        data = None
                    if resp.status in (429, 503) and attempt < 2:
                        continue
                    return resp.status, text, data
            except Exception:
                if attempt >= 2:
                    return 0, "", None
        return 0, "", None

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()


# ═══════════════════════════════════════════════════════════════════════════════
# TELETHON CLIENT
# ═══════════════════════════════════════════════════════════════════════════════
class TelegramLookupClient:
    """Клиент для TG API через Telethon."""

    def __init__(self, config: Dict[str, Any]):
        tg_cfg = config.get("telegram_api", {})
        self.api_id = tg_cfg.get("api_id", "")
        self.api_hash = tg_cfg.get("api_hash", "")
        self.session_name = tg_cfg.get("session_name", "person_osint")
        self._client = None
        self._ready = False
        self._session_path = _SCRIPT_DIR / "sessions"

    def has_credentials(self) -> bool:
        return bool(self.api_id and str(self.api_id).strip() and self.api_hash and self.api_hash.strip())

    async def connect(self) -> bool:
        if not self.has_credentials():
            return False
        try:
            from telethon import TelegramClient
            from telethon.errors import SessionPasswordNeededError, PhoneNumberInvalidError
        except ImportError:
            print_err("  [!] telethon не установлен")
            return False

        try:
            self._session_path.mkdir(parents=True, exist_ok=True)
            self._client = TelegramClient(
                str(self._session_path / self.session_name),
                int(self.api_id), self.api_hash,
            )
            await self._client.connect()

            if not await self._client.is_user_authorized():
                print_warn("  Telegram: требуется авторизация.")
                phone_input = input_prompt("    Телефон (с кодом страны): ")
                try:
                    await self._client.send_code_request(phone_input)
                except PhoneNumberInvalidError:
                    print_err("  [!] Некорректный номер телефона")
                    return False
                except Exception as exc:
                    print_err(f"  [!] Ошибка отправки кода: {exc}")
                    return False

                code = input_prompt("    Код подтверждения: ")
                try:
                    await self._client.sign_in(phone_input, code)
                except SessionPasswordNeededError:
                    import getpass
                    password = getpass.getpass(f"{Fore.CYAN}    Двухфакторный пароль: {Style.RESET_ALL}")
                    await self._client.sign_in(password=password)

            self._ready = True
            return True
        except Exception as exc:
            logger.error("Telegram connect: %s", exc)
            print_err(f"  [!] Telegram: ошибка подключения - {exc}")
            return False

    async def disconnect(self) -> None:
        if self._client and self._ready:
            try:
                await self._client.disconnect()
            except Exception:
                pass
            self._ready = False


# ═══════════════════════════════════════════════════════════════════════════════
# TG BOT COMMUNICATION ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

async def _send_with_flood_wait(client: Any, entity: Any, text: str, max_retries: int = 3) -> bool:
    """Отправить сообщение с обходом FloodWait."""
    from telethon.errors import (
        FloodWaitError, ChatWriteForbiddenError, ChannelPrivateError, UserBlockedError,
    )
    for attempt in range(max_retries):
        try:
            await client.send_message(entity, text)
            return True
        except FloodWaitError as exc:
            wait = exc.seconds + 1
            if attempt < max_retries - 1:
                sys.stdout.write(f"\r    {Fore.YELLOW}FloodWait: {wait}с (попытка {attempt+1}){Style.RESET_ALL}        ")
                sys.stdout.flush()
                await asyncio.sleep(wait)
                continue
            return False
        except (ChatWriteForbiddenError, ChannelPrivateError, UserBlockedError):
            return False
        except Exception:
            if attempt < max_retries - 1:
                await asyncio.sleep(3)
                continue
            return False
    return False


async def query_tg_bot(
    client: Any,
    bot_username: str,
    query: str,
    wait_time: float = 6,
    try_reset: bool = True,
    commands: Optional[List[str]] = None,
) -> dict:
    """Отправить запрос TG-боту и собрать ответ.
    Пробует несколько команд если первая не сработала.

    Returns:
        {"bot": str, "found": bool, "response": str, "error": str}
    """
    result = {"bot": bot_username, "found": False, "response": "", "error": ""}
    if commands is None:
        commands = [query]

    try:
        from telethon.errors import (
            PeerFloodError, FloodWaitError, UserBlockedError,
            BotMethodInvalidError, ChatWriteForbiddenError, ChannelPrivateError,
        )

        # 1. Получаем entity
        try:
            entity = await asyncio.wait_for(client.get_input_entity(bot_username), timeout=12)
        except Exception as exc:
            err = str(exc)[:60]
            if "not found" in err.lower() or "no user" in err.lower():
                result["error"] = "Бот не существует"
            else:
                result["error"] = f"Не найден: {err}"
            return result

        if not entity:
            result["error"] = "Бот не найден"
            return result

        # 2. Запоминаем before_id
        before_id = 0
        try:
            last_msgs = await asyncio.wait_for(client.get_messages(entity, limit=1), timeout=10)
            if last_msgs and hasattr(last_msgs[0], 'id'):
                before_id = last_msgs[0].id
        except Exception:
            pass

        # 3. /start
        start_ok = await _send_with_flood_wait(client, entity, "/start", max_retries=2)
        if not start_ok:
            result["error"] = "Не удалось отправить /start"
            return result
        await asyncio.sleep(3)

        # 4. Обновляем before_id после /start (исключаем приветствие из сбора)
        try:
            last_msgs = await asyncio.wait_for(client.get_messages(entity, limit=1), timeout=10)
            if last_msgs and hasattr(last_msgs[0], 'id'):
                before_id = last_msgs[0].id
        except Exception:
            pass

        # 5. Пробуем каждую команду по очереди (без повторного /start)
        found_response = ""
        for cmd_idx, cmd_template in enumerate(commands):
            cmd_text = cmd_template.replace("{phone}", query)
            query_ok = await _send_with_flood_wait(client, entity, cmd_text, max_retries=2)
            if not query_ok:
                continue

            # Собираем сообщения после команды (только ID > before_id)
            cmd_msgs = []
            for _ in range(2):
                await asyncio.sleep(wait_time)
                try:
                    if before_id > 0:
                        async for msg in client.iter_messages(entity, limit=5, min_id=before_id):
                            if msg and hasattr(msg, "message") and msg.message:
                                cmd_msgs.append(msg.message)
                    else:
                        async for msg in client.iter_messages(entity, limit=5):
                            if msg and hasattr(msg, "message") and msg.message:
                                cmd_msgs.append(msg.message)
                except FloodWaitError as exc:
                    await asyncio.sleep(exc.seconds + 1)
                except Exception:
                    pass

            # Убираем дубликаты и выбираем самый длинный ответ
            unique_msgs = list(dict.fromkeys(cmd_msgs))
            for m in unique_msgs:
                if len(m.strip()) > len(found_response):
                    found_response = m.strip()

            if len(found_response) > 50:
                break

            # Обновляем before_id перед следующей командой
            try:
                last_msgs = await asyncio.wait_for(client.get_messages(entity, limit=1), timeout=10)
                if last_msgs and hasattr(last_msgs[0], 'id'):
                    before_id = last_msgs[0].id
            except Exception:
                pass

        if found_response and len(found_response) > 10:
            result["response"] = found_response[:3000]
            result["found"] = True
        else:
            result["error"] = result.get("error") or "Нет ответа"

    except asyncio.TimeoutError:
        result["error"] = "Таймаут"
    except UserBlockedError:
        result["error"] = "Бот заблокировал"
    except (PeerFloodError, FloodWaitError) as exc:
        result["error"] = f"Флуд: {str(exc)[:50]}"
    except Exception as exc:
        err = str(exc)[:80]
        result["error"] = err

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# LEAK SEARCH BY USERNAME
# ═══════════════════════════════════════════════════════════════════════════════
async def search_username_in_leaks(http: AsyncHTTP, username: str, config: Dict[str, Any]) -> List[Dict[str, str]]:
    """Поиск username в базах утечек для извлечения телефонов."""
    found_phones = []
    api_keys = config.get("api_keys", {})

    # 1. LeakCheck
    lc_key = api_keys.get("leakcheck", "")
    if lc_key:
        try:
            status, _, data = await http.get(
                f"https://leakcheck.io/api/v2/query/{username}",
                extra_headers={"X-API-Key": lc_key, "Accept": "application/json"}
            )
            if status == 200 and isinstance(data, dict):
                for r in data.get("result", []):
                    phone = r.get("phone", "")
                    if phone:
                        clean = clean_phone(phone)
                        if is_valid_phone_format(clean):
                            found_phones.append({"phone": clean, "source": "LeakCheck Pro"})
        except Exception:
            pass
    else:
        try:
            status, _, data = await http.get(
                f"https://leakcheck.io/api/public?check={username}",
                extra_headers={"Accept": "application/json"}
            )
            if status == 200 and isinstance(data, dict) and data.get("found", 0) > 0:
                # В бесплатной версии номера обычно скрыты, но проверим поля
                pass
        except Exception:
            pass

    # 2. DeHashed
    dh_key = api_keys.get("dehashed", "")
    dh_email = api_keys.get("dehashed_email", "")
    if dh_key and dh_email:
        try:
            import base64
            auth_str = base64.b64encode(f"{dh_email}:{dh_key}".encode()).decode()
            status, _, data = await http.get(
                f"https://dehashed.com/api/v2/query?query={username}",
                extra_headers={"Accept": "application/json", "Authorization": f"Basic {auth_str}"}
            )
            if status == 200 and isinstance(data, dict):
                for e in data.get("entries", []):
                    phone = e.get("phone", "")
                    if phone:
                        clean = clean_phone(phone)
                        if is_valid_phone_format(clean):
                            found_phones.append({"phone": clean, "source": "DeHashed"})
        except Exception:
            pass

    # 3. IntelX
    ix_key = api_keys.get("intelx", "")
    if ix_key:
        try:
            status, _, data = await http.post_json(
                "https://2.intelx.io/phonebook/search",
                {"term": username, "maxresults": 100, "media": 0, "target": 0, "terminate": [0]},
                extra_headers={"x-key": ix_key}
            )
            if status == 200 and isinstance(data, dict) and data.get("results"):
                # IntelX возвращает список записей, в которых может быть телефон
                for r in data["results"]:
                    text = str(r)
                    phones = re.findall(r'(?:\+?\d[\d\s\-().]{7,15}\d)', text)
                    for p in phones:
                        clean = clean_phone(p)
                        if is_valid_phone_format(clean):
                            found_phones.append({"phone": clean, "source": "IntelX"})
        except Exception:
            pass

    # 4. Leakosint (using the token from config)
    ls_key = api_keys.get("leakosint", "")
    try:
        ls_status, _, ls_data = await http.post_json(
            "https://server.leakosint.com/",
            {"token": ls_key, "request": username, "limit": 100},
        )
        if ls_status == 200 and isinstance(ls_data, dict) and "List" in ls_data:
            for type_name, details in ls_data["List"].items():
                if isinstance(details, dict) and "Data" in details:
                    for item in details["Data"]:
                        text = str(item)
                        phones = re.findall(r'(?:\+?\d[\d\s\-().]{7,15}\d)', text)
                        for p in phones:
                            clean = clean_phone(p)
                            if is_valid_phone_format(clean):
                                found_phones.append({"phone": clean, "source": f"Leakosint ({type_name})"})
    except Exception:
        pass

    # Убираем дубликаты
    unique_phones = []
    seen = set()
    for item in found_phones:
        if item["phone"] not in seen:
            seen.add(item["phone"])
            unique_phones.append(item)

    return unique_phones


# ═══════════════════════════════════════════════════════════════════════════════
# SANGMATA PARSER — ключевой модуль
# ═══════════════════════════════════════════════════════════════════════════════
def parse_sangmata_response(text: str, target_username: str) -> SangMataResult:
    """Парсинг ответа SangMata бота.

    SangMata показывает историю изменений:
    - Юзернеймы с датами
    - Имена (ФИО) с датами
    - Телефоны (если были когда-то публичны) с датами
    - Контакт-синхронизированные номера

    Формат ответа SangMata (пример):
        Оглавление по username: @username
        ID: 123456789
        Телефон: +380XXXXXXXXX

        26.06.2024 + @username, Name, 123456789
        14.11.2023 + @old_username, 123456789
        17.07.2023 — @deleted_username, 123456789
        23.08.2023 > @new_username, Name, 123456789

        Контактные номера:
        +380XXXXXXXXX
    """
    result = SangMataResult(raw_response=text)
    if not text or len(text.strip()) < 5:
        return result

    lines = text.split('\n')
    target_lower = target_username.lower().strip('@')

    for line in lines:
        line = line.strip()
        if not line:
            continue

        # ── Извлечение ID ──
        id_match = re.search(r'(?:ID|id)[:\s]+(\d{5,12})', line)
        if id_match and not result.user_id:
            result.user_id = id_match.group(1)

        # ── Извлечение телефонов из строки "Телефон:" ──
        if re.search(r'Телефон|phone|Phone', line, re.IGNORECASE):
            phones_in_line = re.findall(r'(?:\+?\d[\d\s\-().]{7,15}\d)', line)
            for p in phones_in_line:
                clean = clean_phone(p)
                if is_valid_phone_format(clean) and clean not in result.phones_found:
                    result.phones_found.append(clean)

        # ── Контактные номера ──
        if re.search(r'Контакт|contact|синхрон', line, re.IGNORECASE):
            phones_in_line = re.findall(r'(?:\+?\d[\d\s\-().]{7,15}\d)', line)
            for p in phones_in_line:
                clean = clean_phone(p)
                if is_valid_phone_format(clean):
                    if clean not in result.phones_found:
                        result.phones_found.append(clean)
                    result.contact_sync_phone = clean

        # ── Строки истории (дата + действие + данные) ──
        # Паттерн: DD.MM.YYYY +/@/-> @username, Name, ID, Phone
        history_match = re.match(
            r'(\d{1,2}[./]\d{1,2}[./]\d{2,4})\s*([+—>−])\s*(.*)',
            line
        )
        if history_match:
            date_str = history_match.group(1)
            action = history_match.group(2)
            rest = history_match.group(3)

            entry = UsernameHistoryEntry(date=date_str, action=action)

            # Извлекаем username из rest
            usernames_in_rest = re.findall(r'@([A-Za-z0-9_]{3,32})', rest)
            for un in usernames_in_rest:
                if un.lower() not in ('sangmata',) and not un.lower().endswith('bot'):
                    entry.username = '@' + un
                    if un.lower() not in [u.lower().lstrip('@') for u in result.all_usernames]:
                        result.all_usernames.append('@' + un)

            # Извлекаем телефоны из rest
            phones_in_rest = re.findall(r'(?:\+?\d[\d\s\-().]{7,15}\d)', rest)
            for p in phones_in_rest:
                clean = clean_phone(p)
                if is_valid_phone_format(clean) and clean not in result.phones_found:
                    result.phones_found.append(clean)
                    entry.phone = clean

            # Извлекаем ID (чистые цифры 7-10 знаков, не телефон)
            # ID обычно в конце строки и не начинается с +

            # Извлекаем имена (русские ФИО из rest, исключая username)
            name_text = re.sub(r'@[A-Za-z0-9_]+', '', rest)
            name_text = re.sub(r'\d{7,15}', '', name_text)
            name_text = re.sub(r'[+]\d[\d\s\-().]{7,}\d', '', name_text)
            name_text = name_text.strip(', ;:-')

            # Русские имена
            ru_names = re.findall(r'([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){0,2})', name_text)
            non_names = {
                'Телефон', 'Номер', 'Поиск', 'Результат', 'Пользователь',
                'Профиль', 'Аккаунт', 'Оглавление', 'Контакт', 'Данные',
                'История', 'Бесплатно', 'Сервис', 'Найден', 'Проверка',
            }
            for n in ru_names:
                words = n.split()
                if len(words) >= 2 and not any(w in non_names for w in words):
                    entry.first_name = n
                    if n not in result.names_found:
                        result.names_found.append(n)
                    break

            # Английские имена
            if not entry.first_name:
                en_names = re.findall(r'([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)', name_text)
                non_names_en = {'Phone', 'Number', 'Search', 'Result', 'User', 'Data',
                               'Profile', 'Account', 'Contact', 'Found', 'Name',
                               'Telegram', 'Channel', 'Group', 'Bot', 'OSINT'}
                for n in en_names:
                    if len(n.split()) >= 2 and not any(w in non_names_en for w in n.split()):
                        entry.first_name = n
                        if n not in result.names_found:
                            result.names_found.append(n)
                        break

            result.username_history.append(entry)

    # Также ищем все телефоны по всему тексту (на случай нестандартного формата)
    all_phones = re.findall(r'(?:\+?\d[\d\s\-().]{7,15}\d)', text)
    for p in all_phones:
        clean = clean_phone(p)
        if is_valid_phone_format(clean) and clean not in result.phones_found:
            result.phones_found.append(clean)

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# TG USERNAME FULL LOOKUP (через Telethon API)
# ═══════════════════════════════════════════════════════════════════════════════
async def lookup_tg_username(client: Any, username: str) -> dict:
    """Прямой lookup TG username через Telethon API.

    Возвращает базовую информацию + пытается получить номер через:
    1. get_entity (прямой)
    2. GetFullUserRequest
    3. AddContactRequest (contacts sync trick)
    """
    result = {
        "found": False, "username": username,
        "first_name": "", "last_name": "", "user_id": None,
        "phone": "", "phone_hidden": False, "bio": "",
        "bot": False, "verified": False, "restricted": False,
        "scam": False, "photo": False, "online": False,
        "last_seen": "", "premium": False, "lang_code": "",
        "error": "",
    }

    try:
        from telethon.tl.types import UserEmpty
        from telethon.errors import (
            FloodWaitError, UsernameInvalidError, UsernameNotOccupiedError,
        )
    except ImportError:
        result["error"] = "telethon не установлен"
        return result

    try:
        entity = await asyncio.wait_for(client.get_entity(username), timeout=15)
    except asyncio.TimeoutError:
        result["error"] = "Таймаут"
        return result
    except UsernameInvalidError:
        result["error"] = "Некорректный username"
        return result
    except UsernameNotOccupiedError:
        result["error"] = "Username не занят"
        return result
    except Exception as exc:
        result["error"] = f"Ошибка: {str(exc)[:80]}"
        return result

    if not entity or isinstance(entity, UserEmpty):
        result["error"] = "Не найден"
        return result

    result["found"] = True
    result["first_name"] = getattr(entity, "first_name", "") or ""
    result["last_name"] = getattr(entity, "last_name", "") or ""
    result["user_id"] = getattr(entity, "id", None)
    result["bot"] = getattr(entity, "bot", False) or False
    result["verified"] = getattr(entity, "verified", False) or False
    result["restricted"] = getattr(entity, "restricted", False) or False
    result["scam"] = getattr(entity, "scam", False) or getattr(entity, "fake", False) or False
    result["photo"] = getattr(entity, "photo", None) is not None
    result["bio"] = getattr(entity, "about", "") or ""
    result["lang_code"] = getattr(entity, "lang_code", "") or ""
    result["premium"] = getattr(entity, "premium", False) or False

    # Телефон
    phone_raw = getattr(entity, "phone", "") or ""
    if phone_raw:
        result["phone"] = clean_phone(phone_raw)
        result["phone_hidden"] = False
    else:
        result["phone_hidden"] = True

    # Online статус
    status_obj = getattr(entity, "status", None)
    if status_obj:
        result["online"] = getattr(status_obj, "was_online", None) is None and getattr(
            status_obj, "expires", None) is not None
        if hasattr(status_obj, "was_online") and status_obj.was_online:
            try:
                dt = status_obj.was_online
                result["last_seen"] = dt.strftime("%Y-%m-%d %H:%M UTC") if hasattr(dt, "strftime") else str(dt)
            except Exception:
                result["last_seen"] = "недавно"

    # FullUser
    try:
        from telethon.tl.functions.users import GetFullUserRequest
        full = await asyncio.wait_for(client(GetFullUserRequest(id=entity)), timeout=15)
        if full and hasattr(full, "full_user"):
            fu = full.full_user
            result["bio"] = getattr(fu, "about", "") or result["bio"]
            fu_phone = getattr(fu, "phone", "") or ""
            if fu_phone and not result["phone"]:
                result["phone"] = clean_phone(fu_phone)
                result["phone_hidden"] = False
    except Exception:
        pass

    # Contacts sync trick — добавляем в контакты чтобы получить номер
    if not result["phone"]:
        try:
            from telethon.tl.functions.contacts import AddContactRequest, DeleteContactsRequest
            contact_names = [
                ("OSINT", "Check"),
                (result.get("first_name") or "Alex", result.get("last_name") or "Smith"),
                ("Support", "Bot"),
                (result["first_name"] or "User", "Contact") if result.get("first_name") else ("v1", "beta"),
            ]
            for pass_num in range(4):
                fn, ln = contact_names[pass_num % len(contact_names)]
                try:
                    await client(DeleteContactsRequest(id=[entity.id]))
                except Exception:
                    pass
                await asyncio.sleep(1)
                use_exception = pass_num < 2  # первые 2 прохода с add_privacy_exception=True
                await client(AddContactRequest(
                    id=entity.id, first_name=fn, last_name=ln,
                    phone="", add_privacy_exception=use_exception,
                ))
                await asyncio.sleep(10)  # ждём 10 сек чтобы TG синхронизировался
                try:
                    entity2 = await client.get_entity(entity.id)
                    phone2 = getattr(entity2, "phone", "") or ""
                    if phone2:
                        result["phone"] = clean_phone(phone2)
                        result["phone_hidden"] = False
                        await client(DeleteContactsRequest(id=[entity.id]))
                        break
                except Exception:
                    pass
                # Пробуем получить через GetFullUserRequest после добавления
                try:
                    from telethon.tl.functions.users import GetFullUserRequest
                    full2 = await client(GetFullUserRequest(id=entity))
                    if full2 and hasattr(full2, "full_user"):
                        fu2 = full2.full_user
                        fu_phone2 = getattr(fu2, "phone", "") or ""
                        if fu_phone2:
                            result["phone"] = clean_phone(fu_phone2)
                            result["phone_hidden"] = False
                            await client(DeleteContactsRequest(id=[entity.id]))
                            break
                except Exception:
                    pass
                try:
                    await client(DeleteContactsRequest(id=[entity.id]))
                except Exception:
                    pass
        except Exception:
            try:
                from telethon.tl.functions.contacts import DeleteContactsRequest
                await client(DeleteContactsRequest(id=[entity.id]))
            except Exception:
                pass

    # Общие группы
    try:
        from telethon.tl.functions.messages import GetCommonChatsRequest
        common = await client(GetCommonChatsRequest(id=entity.id, max_id=0, limit=50))
        chats = getattr(common, "chats", []) or []
        result["common_groups"] = len(chats)
        result["common_groups_list"] = [getattr(c, "title", str(c.id)) for c in chats[:10]]
    except Exception:
        result["common_groups"] = 0

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# VERIFIED WORKING BOTS (only 5 that actually work)
# ═══════════════════════════════════════════════════════════════════════════════
OSINT_BOTS = [
    # SangMata — история юзернеймов, имён и телефонов
    {"username": "SangMataInfo_bot", "name": "SangMata", "type": "both", "desc": "История юзернеймов, имён, телефонов", "wait_time": 6, "commands": ["/id {phone}", "{phone}", "/userinfo {phone}", "/scan {phone}"]},
    # DSFD — второй по надёжности
    {"username": "dsfdsygbot",      "name": "DSFD",        "type": "both", "desc": "Пробив: ФИО, номера",         "wait_time": 6, "commands": ["{phone}", "/phone {phone}"]},
]


# ═══════════════════════════════════════════════════════════════════════════════
# БОТОВЫЙ ПРОБИВ: TG USERNAME → НОМЕР ТЕЛЕФОНА
# ═══════════════════════════════════════════════════════════════════════════════
async def probe_username_via_bots(client: Any, username: str) -> dict:
    """Отправляет username ботам и собирает данные.

    Returns:
        {
            "sangmata": SangMataResult,
            "bot_results": [{"bot": str, "found": bool, "response": str, "phones": list}],
            "all_phones": [str],
            "all_names": [str],
            "all_usernames": [str],
        }
    """
    outcome = {
        "sangmata": None,
        "bot_results": [],
        "all_phones": [],
        "all_names": [],
        "all_usernames": [],
    }

    query = f"@{username.lstrip('@')}"
    total = len(OSINT_BOTS)

    print_info(f"  Отправка запроса в {total} ботов...")

    for i, bot in enumerate(OSINT_BOTS):
        bot_user = bot["username"]
        bot_name = bot["name"]
        wait = bot.get("wait_time", 8)

        sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}...        ")
        sys.stdout.flush()

        result = await query_tg_bot(client, bot_user, query, wait_time=wait, commands=bot.get("commands"))

        bot_outcome = {
            "bot": bot_name,
            "bot_username": bot_user,
            "found": result["found"],
            "response": result["response"],
            "error": result["error"],
            "phones": [],
            "names": [],
        }

        if result["found"] and result["response"]:
            resp = result["response"]

            # SangMata — специальный парсинг
            if "SangMata" in bot_name:
                sangmata = parse_sangmata_response(resp, username)
                outcome["sangmata"] = sangmata
                bot_outcome["phones"] = sangmata.phones_found
                bot_outcome["names"] = sangmata.names_found

                for p in sangmata.phones_found:
                    if p not in outcome["all_phones"]:
                        outcome["all_phones"].append(p)
                for n in sangmata.names_found:
                    if n not in outcome["all_names"]:
                        outcome["all_names"].append(n)
                for u in sangmata.all_usernames:
                    if u.lower() not in [x.lower() for x in outcome["all_usernames"]]:
                        outcome["all_usernames"].append(u)

                if sangmata.phones_found:
                    sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}: {Fore.GREEN}НАЙДЕН НОМЕР{Style.RESET_ALL}        ")
                elif sangmata.username_history:
                    sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}: {Fore.GREEN}ИСТОРИЯ{Style.RESET_ALL}        ")
                else:
                    sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}: {Fore.LIGHTBLACK_EX}нет данных{Style.RESET_ALL}        ")
            else:
                # Другие боты — ищем телефоны и имена
                phones = re.findall(r'(?:\+?\d[\d\s\-().]{7,15}\d)', resp)
                for p in phones:
                    clean = clean_phone(p)
                    if is_valid_phone_format(clean) and clean not in bot_outcome["phones"]:
                        bot_outcome["phones"].append(clean)
                        if clean not in outcome["all_phones"]:
                            outcome["all_phones"].append(clean)

                # Ищем ФИО (русские)
                ru_names = re.findall(r'([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){1,3})', resp)
                junk_words = {
                    'Киев', 'Москва', 'Россия', 'Украина', 'Телефон', 'Номер',
                    'Поиск', 'Результат', 'Пользователь', 'Профиль', 'Аккаунт',
                    'Сервис', 'Поддержка', 'Информация', 'Данные', 'База',
                    'Проверка', 'Оператор', 'Регион', 'Абонент', 'Звонок',
                    'Лимит', 'Исчерпан', 'Бесплатно',
                }
                for n in ru_names:
                    words = n.split()
                    if len(words) >= 2 and not any(w in junk_words for w in words):
                        if n not in bot_outcome["names"]:
                            bot_outcome["names"].append(n)
                        if n not in outcome["all_names"]:
                            outcome["all_names"].append(n)

                if bot_outcome["phones"]:
                    sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}: {Fore.GREEN}НАЙДЕН НОМЕР{Style.RESET_ALL}        ")
                elif bot_outcome["names"]:
                    sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}: {Fore.GREEN}НАЙДЕНО ФИО{Style.RESET_ALL}        ")
                elif result["found"]:
                    sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}: {Fore.GREEN}ОТВЕТ{Style.RESET_ALL}        ")
                else:
                    sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}: {Fore.LIGHTBLACK_EX}пусто{Style.RESET_ALL}        ")
        else:
            err_short = result["error"][:30] if result["error"] else "нет ответа"
            sys.stdout.write(f"\r  [{i+1}/{total}] {bot_name}: {Fore.LIGHTBLACK_EX}{err_short}{Style.RESET_ALL}        ")

        sys.stdout.flush()
        outcome["bot_results"].append(bot_outcome)

        # Пауза между ботами
        if i < total - 1:
            await asyncio.sleep(2)

    sys.stdout.write("\r" + " " * 80 + "\r")
    sys.stdout.flush()

    return outcome


# ═══════════════════════════════════════════════════════════════════════════════
# РЕЖИМ 1: TG USERNAME ПОИСК (основной)
# ═══════════════════════════════════════════════════════════════════════════════
async def mode_tg_username_search(config: Dict[str, Any]) -> None:
    """Основной режим: поиск по TG username → номер телефона + история.

    Как в примере: вводишь @username → получаешь:
    1. Данные аккаунта (имя, ID, bio, фото, онлайн)
    2. История юзернеймов и имён (SangMata) с датами
    3. Номер телефона (если был публичен или через ботов)
    4. Результаты от других ботов
    """
    print_header("\n  ===== ПОИСК ПО TG USERNAME =====\n")
    username = input_prompt("  Введите TG username (@ или без @): ").strip().lstrip('@')
    if not username:
        print_err("  Username не указан.")
        return

    print_info(f"  Цель: @{username}\n")

    # Подключаем TG
    tg_client = TelegramLookupClient(config)
    if not tg_client.has_credentials():
        print_error("  [!] Нет api_id/api_hash в config.json!")
        print_dim("  Добавьте их в config.json -> telegram_api")
        return

    print_info("  Подключение к Telegram...")
    connected = await tg_client.connect()
    if not connected or not tg_client._ready:
        print_err("  Не удалось подключиться к Telegram")
        return
    print_ok("  Подключено!")

    tg_api_data = {}
    bot_probe = None

    # ═══ ШАГ 1: Telegram API — базовая информация ═══
    print_header("\n  --- Шаг 1: Данные аккаунта (Telegram API) ---")
    tg_api_data = await lookup_tg_username(tg_client._client, username)

    if tg_api_data.get("found"):
        name = f"{tg_api_data.get('first_name','')} {tg_api_data.get('last_name','')}".strip()
        print_found(f"  Имя: {name}" if name else "  Имя: (не указано)")
        print_info(f"  ID: {tg_api_data.get('user_id')}")
        print_info(f"  Username: @{username}")
        if tg_api_data.get("bio"):
            print_info(f"  Bio: {tg_api_data['bio'][:150]}")
        if tg_api_data.get("phone"):
            print_found(f"  Номер телефона: {tg_api_data['phone']}  {CONFIRMED}")
        else:
            print_warn(f"  Номер телефона: скрыт")
            print_dim(f"  (Пробуем получить через боты...)")

        status_parts = []
        if tg_api_data.get("online"):
            status_parts.append(f"{Fore.GREEN}В сети{Style.RESET_ALL}")
        elif tg_api_data.get("last_seen"):
            status_parts.append(f"Последний визит: {tg_api_data['last_seen']}")
        else:
            status_parts.append(f"{Fore.LIGHTBLACK_EX}Статус неизвестен{Style.RESET_ALL}")
        print(f"  Статус: {' | '.join(status_parts)}")

        extras = []
        if tg_api_data.get("premium"):
            extras.append("Premium")
        if tg_api_data.get("verified"):
            extras.append("Verified")
        if tg_api_data.get("scam"):
            extras.append("Scam/Fake")
        if tg_api_data.get("bot"):
            extras.append("Bot")
        if tg_api_data.get("photo"):
            extras.append("Фото")
        if extras:
            print_info(f"  Пометки: {', '.join(extras)}")
        if tg_api_data.get("common_groups"):
            print_info(f"  Общие группы: {tg_api_data['common_groups']}")
            for g in tg_api_data.get("common_groups_list", [])[:5]:
                print(f"    {Fore.GREEN}+{Style.RESET_ALL} {g}")
    else:
        print_err(f"  Не найден: {tg_api_data.get('error', 'ошибка')}")

    # ═══ ШАГ 1.5: Поиск юзернейма в диалогах ═══
    print_header("\n  --- Шаг 1.5: Поиск username в диалогах ---")
    try:
        search_term_username = f"@{username}"
        found_in_dialogs = []
        async for dialog in tg_client._client.iter_dialogs():
            try:
                from telethon.tl.types import Message
                async for msg in tg_client._client.iter_messages(dialog.id, limit=100, search=search_term_username):
                    if msg and msg.text and search_term_username.lower() in msg.text.lower():
                        preview = msg.text.strip()[:120].replace('\n', ' ')
                        found_in_dialogs.append({"chat": dialog.name or str(dialog.id), "preview": preview})
                        break
            except Exception:
                continue
        if found_in_dialogs:
            print_found(f"  Найден в {len(found_in_dialogs)} диалогах:")
            for d in found_in_dialogs[:5]:
                print(f"    {Fore.GREEN}+{Style.RESET_ALL} {d['chat']}: \"{d['preview'][:80]}\"")
        else:
            print_dim("  Не найден в диалогах")
    except Exception as exc:
        print_dim(f"  Ошибка поиска: {str(exc)[:40]}")

    # ═══ ШАГ 1.7: Поиск по базам утечек ═══
    print_header("\n  --- Шаг 1.7: Поиск по базам утечек (LeakCheck, DeHashed, IntelX) ---")
    leak_phones = []
    http = AsyncHTTP(config)
    try:
        leak_phones = await search_username_in_leaks(http, username, config)
        if leak_phones:
            print_found(f"  Найдено потенциальных номеров: {len(leak_phones)}")
            for item in leak_phones:
                print(f"    {Fore.GREEN}+{Style.RESET_ALL} {item['phone']} ({item['source']})")
        else:
            print_dim("  В базах утечек ничего не найдено")
    except Exception as exc:
        print_err(f"  Ошибка поиска по утечкам: {exc}")
    finally:
        await http.close()

    # ═══ ШАГ 2: Боты — SangMata (история) + DSFD ═══
    print_header(f"\n  --- Шаг 2: Боты (SangMata + DSFD) ---")
    bot_probe = await probe_username_via_bots(tg_client._client, username)

    # ═══ ШАГ 3: Собираем ВСЕ найденные номера ═══
    all_phones = []

    # Добавляем номера из утечек
    for lp in leak_phones:
        all_phones.append({"phone": lp["phone"], "source": lp["source"], "confidence": "НЕ ПРОВЕРЕНО"})
    if tg_api_data.get("phone"):
        all_phones.append({"phone": tg_api_data["phone"], "source": "Telegram API", "confidence": "ПОДТВЕРЖДЕНО"})

    for br in bot_probe["bot_results"]:
        for p in br.get("phones", []):
            if p not in [x["phone"] for x in all_phones]:
                # Определяем уверенность
                if "SangMata" in br["bot"]:
                    confidence = "ВОЗМОЖНО"
                else:
                    confidence = "НЕ ПРОВЕРЕНО"
                all_phones.append({"phone": p, "source": br["bot"], "confidence": confidence})

    # ═══ ШАГ 3.5: Автопробив найденных номеров (Leakosint + локальные базы) ═══
    if all_phones:
        import glob as glob_mod2, mmap as mmap_mod
        local_files_cache = []
        for ext in ["*.csv", "*.txt"]:
            local_files_cache.extend(glob_mod2.glob(str(_SCRIPT_DIR / "**" / ext), recursive=True))
            local_files_cache.extend(glob_mod2.glob(str(DB_DIR / "**" / ext), recursive=True))
        local_files_cache = [f for f in local_files_cache if Path(f).stat().st_size < 500 * 1024 * 1024]

        for fp in all_phones[:3]:
            fp_parsed = parse_phone(fp["phone"])
            if not fp_parsed.valid:
                continue
            print_header(f"\n  --- Шаг 3.5: Пробив номера {fp_parsed.e164} ({fp['source']}) ---")
            # Leakosint
            try:
                ls_conn = aiohttp.TCPConnector(ssl=False)
                ls_key = config.get("api_keys", {}).get("leakosint", "")
                async with aiohttp.ClientSession(connector=ls_conn, timeout=aiohttp.ClientTimeout(total=8)) as ls_sess:
                    async with ls_sess.post(
                        "https://server.leakosint.com/",
                        json={"token": ls_key, "request": fp_parsed.e164, "limit": 50},
                        headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
                    ) as ls_resp:
                        ls_text = await ls_resp.text()
                        ls_data = json.loads(ls_text) if ls_text else {}
                if isinstance(ls_data, dict) and "List" in ls_data:
                    for type_name, details in ls_data["List"].items():
                        if isinstance(details, dict) and "Data" in details:
                            for item in details["Data"][:3]:
                                print_found(f"  Leakosint ({type_name}): {str(item)[:200]}")
                else:
                    print_dim("  Leakosint: пусто")
            except Exception:
                print_dim("  Leakosint: нет ответа")
            # Локальные базы
            q = fp_parsed.e164.replace("+", "").replace("-", "")
            found_in_db = False
            for fpath in local_files_cache[:15]:
                try:
                    with open(fpath, "rb") as f:
                        with mmap_mod.mmap(f.fileno(), 0, access=mmap_mod.ACCESS_READ) as mm:
                            for line in iter(mm.readline, b""):
                                if q.encode() in line:
                                    decoded = line.decode("utf-8", errors="ignore").strip()[:200]
                                    print_found(f"  База {Path(fpath).name}: {decoded}")
                                    found_in_db = True
                                    break
                except Exception:
                    continue
            if not found_in_db:
                print_dim("  В локальных базах не найден")

    # ═══ ФИНАЛЬНЫЙ ОТЧЁТ ═══
    print()
    print(f"{Fore.MAGENTA}{Style.BRIGHT}{'=' * 60}{Style.RESET_ALL}")
    print(f"{Fore.MAGENTA}{Style.BRIGHT}  ИТОГ: @{username}{Style.RESET_ALL}")
    print(f"{Fore.MAGENTA}{Style.BRIGHT}{'=' * 60}{Style.RESET_ALL}")

    # ── Основная информация ──
    if tg_api_data.get("found"):
        name = f"{tg_api_data.get('first_name','')} {tg_api_data.get('last_name','')}".strip()
        print(f"\n  {Fore.CYAN}Имя:{Style.RESET_ALL}       {name}" if name else f"\n  {Fore.CYAN}Имя:{Style.RESET_ALL}       (не указано)")
        print(f"  {Fore.CYAN}ID:{Style.RESET_ALL}         {tg_api_data.get('user_id', 'N/A')}")
        if tg_api_data.get("bio"):
            print(f"  {Fore.CYAN}Bio:{Style.RESET_ALL}        {tg_api_data['bio'][:150]}")
    else:
        print(f"\n  {Fore.RED}Аккаунт не найден{Style.RESET_ALL}")

    # ── Телефоны ──
    print(f"\n  {Fore.CYAN}Номера телефонов:{Style.RESET_ALL}")
    if all_phones:
        for i, ph in enumerate(all_phones):
            conf = ph["confidence"]
            src = ph["source"]
            if conf == "ПОДТВЕРЖДЕНО":
                tag = CONFIRMED
            elif conf == "ВОЗМОЖНО":
                tag = POSSIBLE
            else:
                tag = UNVERIFIED
            print(f"  {Fore.GREEN}[{i+1}]{Style.RESET_ALL} {ph['phone']}  {tag}  ({src})")
    else:
        print(f"  {Fore.YELLOW}Номера не найдены (телефон скрыт){Style.RESET_ALL}")
        print_dim("  Владелец скрыл номер через Настройки > Конфиденциальность > Номер телефона")
        print_dim("  SangMata не нашёл истории — номер никогда не был публичным")
        print_dim("  Попробуйте режим 2 (поиск по номеру), если номер известен")

    # ── История юзернеймов (SangMata) ──
    sangmata = bot_probe.get("sangmata")
    if sangmata:
        if sangmata.user_id:
            print(f"\n  {Fore.CYAN}Telegram ID:{Style.RESET_ALL} {sangmata.user_id}  {CONFIRMED}")

        if sangmata.username_history:
            print(f"\n  {Fore.CYAN}История изменений:{Style.RESET_ALL}")
            # Показываем в обратном порядке (самые новые сверху)
            for entry in reversed(sangmata.username_history):
                parts = []
                parts.append(f"{Fore.CYAN}{entry.date}{Style.RESET_ALL}")

                # Иконка действия
                if entry.action == '+':
                    parts.append(f"{Fore.GREEN}+{Style.RESET_ALL}")
                elif entry.action == '—' or entry.action == '-':
                    parts.append(f"{Fore.RED}-{Style.RESET_ALL}")
                elif entry.action == '>':
                    parts.append(f"{Fore.YELLOW}>{Style.RESET_ALL}")
                else:
                    parts.append(entry.action)

                if entry.username:
                    parts.append(f"{Fore.GREEN}{entry.username}{Style.RESET_ALL}")
                if entry.first_name:
                    parts.append(f"{entry.first_name}")
                if entry.phone:
                    parts.append(f"{Fore.YELLOW}{entry.phone}{Style.RESET_ALL}")

                print(f"    {'  '.join(parts)}")
        else:
            print(f"\n  {Fore.LIGHTBLACK_EX}История изменений: нет данных от SangMata{Style.RESET_ALL}")

        # Все известные юзернеймы
        if sangmata.all_usernames:
            print(f"\n  {Fore.CYAN}Все известные юзернеймы:{Style.RESET_ALL} {', '.join(sangmata.all_usernames)}")

        # Контакт-синхронизированные номера
        if sangmata.contact_sync_phone:
            print(f"\n  {Fore.CYAN}Контакт-синхронизированный номер:{Style.RESET_ALL} {sangmata.contact_sync_phone}  {POSSIBLE}")
    else:
        print(f"\n  {Fore.LIGHTBLACK_EX}SangMata: не ответил{Style.RESET_ALL}")

    # ── ФИО от ботов ──
    all_names = []
    for br in bot_probe["bot_results"]:
        for n in br.get("names", []):
            if n not in all_names:
                all_names.append({"name": n, "source": br["bot"]})

    if all_names:
        print(f"\n  {Fore.CYAN}Найденные ФИО:{Style.RESET_ALL}")
        for n in all_names:
            # Если совпадает с именем из TG API — подтверждено
            tg_name = f"{tg_api_data.get('first_name','')} {tg_api_data.get('last_name','')}".strip().lower()
            if tg_name and n["name"].lower() in tg_name:
                tag = CONFIRMED
            else:
                tag = POSSIBLE
            print(f"    {n['name']}  {tag}  ({n['source']})")

    # ── Результаты других ботов (кроме SangMata) ──
    other_bots = [br for br in bot_probe["bot_results"] if br["bot"] != "SangMata" and br["found"]]
    if other_bots:
        print(f"\n  {Fore.CYAN}Данные от других ботов:{Style.RESET_ALL}")
        for br in other_bots:
            resp = br["response"]
            # Показываем первые 3 строки ответа
            lines = [l.strip() for l in resp.split('\n') if l.strip()][:5]
            print(f"\n    {Fore.GREEN}{br['bot']}{Style.RESET_ALL}:")
            for line in lines:
                # Убираем слишком длинные строки
                if len(line) > 100:
                    line = line[:100] + "..."
                print(f"      {line}")
    else:
        other_bots_all = [br for br in bot_probe["bot_results"] if br["bot"] != "SangMata"]
        if other_bots_all:
            failed = [br["bot"] for br in other_bots_all if br.get("error")]
            if failed:
                print(f"\n  {Fore.LIGHTBLACK_EX}Другие боты: {', '.join(failed)} — не ответили{Style.RESET_ALL}")

    # ═══ ШАГ 3: Автоматический пробив найденных номеров по телефонным книгам ═══
    found_phones_for_pb = []
    for ph in all_phones:
        phone_rec = parse_phone(ph["phone"])
        if phone_rec.valid and phone_rec.e164 not in [x["e164"] for x in found_phones_for_pb]:
            found_phones_for_pb.append({"e164": phone_rec.e164, "raw": ph["phone"], "record": phone_rec})

    if found_phones_for_pb:
        print_header(f"\n  --- Шаг 3: Пробив найденных номеров по телефонным книгам ({len(found_phones_for_pb)} шт.) ---")
        http = AsyncHTTP(config)
        try:
            for fi, fph in enumerate(found_phones_for_pb):
                print_info(f"\n  Номер {fi+1}: {fph['e164']}")
                pb_data = await check_phone_web_sources(http, fph["record"])
                truecaller_res = await lookup_truecaller(http, fph["record"], config)

                # Собираем имена
                pb_names = []
                for pb in pb_data.get("phonebooks", []):
                    if pb.get("found"):
                        pb_names.extend(pb.get("names", []))
                tc_name = truecaller_res.get("name", "") if truecaller_res.get("found") else ""
                if tc_name and tc_name not in pb_names:
                    pb_names.insert(0, f"{tc_name} (Truecaller)")

                if pb_names:
                    print_found(f"  Как подписан у других: {', '.join(pb_names[:5])}")
                else:
                    print_dim("  Нет данных из телефонных книг")

                # Связанные номера
                related_all = []
                for pb in pb_data.get("phonebooks", []):
                    if pb.get("found"):
                        related_all.extend(pb.get("phones", []))
                if related_all:
                    unique_rel = list(set(related_all))[:5]
                    print(f"  {Fore.CYAN}Связанные номера:{Style.RESET_ALL} {', '.join(unique_rel)}")

        except Exception as exc:
            print_err(f"  Ошибка пробива: {exc}")
        finally:
            try:
                await http.close()
            except Exception:
                pass

    # Закрываем TG
    await tg_client.disconnect()

    # ═══ Сохранение отчёта ═══
    print_header("\n  --- Сохранение отчёта ---")
    report = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + "Z",
        "target_username": username,
        "tg_api": tg_api_data,
        "phones": all_phones,
        "sangmata": {
            "user_id": sangmata.user_id if sangmata else "",
            "phones_found": sangmata.phones_found if sangmata else [],
            "names_found": sangmata.names_found if sangmata else [],
            "username_history": [
                {
                    "date": e.date, "username": e.username,
                    "first_name": e.first_name, "phone": e.phone,
                    "action": e.action,
                }
                for e in (sangmata.username_history if sangmata else [])
            ],
            "contact_sync_phone": sangmata.contact_sync_phone if sangmata else "",
        },
        "names_from_bots": all_names,
        "bot_results": [
            {
                "bot": br["bot"], "found": br["found"],
                "response": br["response"][:500],
                "phones": br["phones"],
                "names": br["names"],
                "error": br.get("error", ""),
            }
            for br in bot_probe["bot_results"]
        ],
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    report_file = RESULTS_DIR / f"tg_{username}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    try:
        with open(report_file, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print_ok(f"  Сохранено: {report_file}")
    except Exception as exc:
        print_err(f"  Ошибка сохранения: {exc}")


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕЛЕФОННЫЕ КНИГИ И РЕГИСТРАЦИЯ НА СОЦСЕТЯХ
# ═══════════════════════════════════════════════════════════════════════════════
def _extract_names_from_phonebook(html: str, phone: PhoneRecord) -> list:
    """Извлечение имён — только рядом с номером."""
    names = []
    if not html or len(html) < 100:
        return names
    phone_digits = re.sub(r'[^\d]', '', phone.e164)[-7:]
    # Ищем имя прямо перед номером (ФИО + телефон)
    near = re.findall(
        r'([А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+(?:[^.\n]{0,10}?\d{' + str(len(phone_digits)) + r',}))',
        html
    )
    for n in near:
        # Отсекаем телефон от имени
        name_only = re.sub(r'\d[\d\s\-().]{6,}', '', n).strip().strip(',;:')
        if name_only and len(name_only) > 3 and len(name_only) < 40:
            words = name_only.split()
            if len(words) >= 2 and name_only not in names:
                names.append(name_only)
    return names[:3]


# ═══════════════════════════════════════════════════════════════════════════════
# TRUECALLER LOOKUP
# ═══════════════════════════════════════════════════════════════════════════════
async def lookup_truecaller(http: AsyncHTTP, phone: PhoneRecord,
                            config: dict) -> dict:
    """Поиск номера в Truecaller.

    Использует:
    1. Business API (если есть api_keys.truecaller)
    2. Unofficial API (если есть api_keys.truecaller_installation_id)
    3. Public wrapper (бесплатно, если установлен truecallerpy)
    4. Web scrape (fallback)

    Returns:
        {"found": bool, "name": str, "email": str, "address": str, ...}
    """
    result = {
        "found": False, "name": "", "country": "", "carrier": "",
        "line_type": "", "email": "", "address": "", "social": [],
        "tags": [], "source": "",
    }

    formatted = phone.e164.replace("+", "").replace("-", "").replace(" ", "")
    api_keys = config.get("api_keys", {})

    # ── 1. Business API (платный ключ) ──
    tc_key = api_keys.get("truecaller", "")
    if tc_key:
        try:
            status, _, data = await http.get(
                f"https://api.truecaller.com/v2/search?phone={formatted}&key={tc_key}",
                extra_headers={"Accept": "application/json"},
            )
            if status == 200 and data and isinstance(data, dict):
                name = data.get("name", "") or data.get("firstName", "") or ""
                if name:
                    result["found"] = True
                    result["name"] = name
                    result["country"] = data.get("country", "") or ""
                    result["carrier"] = data.get("carrier", "") or ""
                    result["line_type"] = data.get("lineType", "") or ""
                    result["email"] = data.get("email", "") or ""
                    result["address"] = data.get("address", "") or ""
                    result["source"] = "Truecaller Business API"
                    if isinstance(data.get("socialUrls"), list):
                        result["social"] = data["socialUrls"]
                    return result
        except Exception:
            pass

    # ── 2. Unofficial API (installation_id из приложения Truecaller) ──
    inst_id = api_keys.get("truecaller_installation_id", "")
    if inst_id:
        inst_id = inst_id.strip()
        try:
            # Эндпоинт неофициального API Truecaller
            tc_api_urls = [
                f"https://api4.truecaller.com/v1/search?q={formatted}&countryCode={phone.country_code or 'UA'}",
                f"https://www.truecaller.com/api/v1/search?q={formatted}&countryCode={phone.country_code or 'UA'}",
            ]
            for api_url in tc_api_urls:
                try:
                    status, text, data = await http.get(
                        api_url,
                        extra_headers={
                            "Authorization": f"Bearer {inst_id}",
                            "x-requested-with": "XMLHttpRequest",
                            "Accept": "application/json",
                        },
                    )
                    if status == 200 and text:
                        if data and isinstance(data, dict):
                            name = data.get("name", "") or data.get("firstName", "") or ""
                            if name:
                                result["found"] = True
                                result["name"] = name
                                result["country"] = data.get("country", "") or data.get("countryCode", "") or ""
                                result["carrier"] = data.get("carrier", "") or ""
                                result["email"] = data.get("email", "") or ""
                                result["address"] = data.get("address", "") or ""
                                result["source"] = "Truecaller (installation_id)"
                                return result
                except Exception:
                    continue
        except Exception:
            pass

    # ── 3. Truecallerpy библиотека ──
    try:
        from truecallerpy import search_phonenumber
        # Если нет installation_id, попробуем без него (некоторые версии работают)
        tc_id = inst_id or "a1b2c3d4e5f6g7h8i9j0"  # заглушка
        tc_res = await asyncio.to_thread(search_phonenumber, formatted, tc_id)
        if tc_res and isinstance(tc_res, dict) and tc_res.get("data"):
            data = tc_res["data"]
            name = data.get("name", "") or ""
            if name:
                result["found"] = True
                result["name"] = name
                result["email"] = data.get("email", "") or ""
                result["address"] = data.get("address", "") or ""
                result["source"] = "Truecaller (truecallerpy)"
                return result
    except ImportError:
        pass  # truecallerpy не установлен — пропускаем
    except Exception:
        pass

    # ── 4. Web Scrape (fallback) ──
    try:
        status, text, _ = await http.get(
            f"https://www.truecaller.com/search/{phone.e164}",
            extra_headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        if status in (200, 404) and text and len(text) > 500:
            jsonld_match = re.search(
                r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
                text, re.DOTALL | re.IGNORECASE,
            )
            if jsonld_match:
                try:
                    ld = json.loads(jsonld_match.group(1))
                    if isinstance(ld, dict):
                        name = ld.get("name", "") or ""
                        if name:
                            result["found"] = True
                            result["name"] = name
                            result["source"] = "Truecaller Web"
                except json.JSONDecodeError:
                    pass

            if not result["found"]:
                title_match = re.search(r'<title[^>]*>(.*?)</title>', text, re.DOTALL | re.IGNORECASE)
                if title_match:
                    title = title_match.group(1).strip()
                    title_clean = title.replace(" - Truecaller", "").replace("Truecaller", "").strip()
                    # Пропускаем если это 404/ошибка/страница не найдена
                    skip_titles = {"404", "not found", "page not found", "error", "too many requests"}
                    if title_clean and not re.match(r'^[\+\d\s\-\(\)]{5,}$', title_clean) \
                       and not any(s in title_clean.lower() for s in skip_titles):
                        result["found"] = True
                        result["name"] = title_clean
                        result["source"] = "Truecaller Web"
    except Exception:
        pass

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# GETCONTACT RESPONSE PARSER
# ═══════════════════════════════════════════════════════════════════════════════
def parse_getcontact_tags(text: str) -> dict:
    """Парсинг ответа GetContact бота — извлекает теги/имена.

    GetContact показывает как номер подписан у других людей:
      👤 Имя: Александр
      🏷️ Теги: работа, коллега
      📅 Добавлен: 2023-05-15

    Returns:
        {"name": str, "tags": [str], "emails": [str], "social": [str]}
    """
    result = {"name": "", "tags": [], "emails": [], "social_links": []}
    if not text:
        return result

    # Имя после "Имя:" или "Name:"
    name_m = re.search(r'(?:Имя|Name)[:\s]+([A-Za-zА-Яа-яЁё\s\-\.]{2,40})', text)
    if name_m:
        result["name"] = name_m.group(1).strip()

    # Теги после "Теги:" или "Tags:"
    tags_m = re.search(r'(?:Теги|Tags|Tags?)[:\s]+(.+)', text)
    if tags_m:
        raw_tags = tags_m.group(1).strip()
        result["tags"] = [t.strip() for t in raw_tags.split(",") if t.strip()]

    # Email
    emails = re.findall(r'[\w\.\-]+@[\w\.\-]+\.\w{2,}', text)
    result["emails"] = list(set(emails))[:5]

    # Ссылки на соцсети
    for s in ["instagram.com", "facebook.com", "vk.com", "t.me", "twitter.com"]:
        if s in text.lower():
            result["social_links"].append(s)

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# PHONEBOOK + SOCIAL SOURCES CHECK
# ═══════════════════════════════════════════════════════════════════════════════
def _is_blocked_page(text: str) -> bool:
    """Проверяет, не вернула ли страница капчу / блокировку / заглушку."""
    if not text or len(text) < 200:
        return True
    low = text.lower()
    block_signals = [
        "captcha", "cf-browser-", "cf-challenge", "just a moment",
        "enable javascript", "enable cookies", "please turn javascript",
        "access denied", "access blocked", "404 not found",
        "this page could not be found", "page not found",
        "too many requests", "rate limit", "try again later",
        "sorry, we can't find", "unfortunately",
    ]
    return any(s in low for s in block_signals)


PHONE_RE = re.compile(r'\+?\d[\d\s\-()]{7,15}\d')

def _clean_text(text: str) -> str:
    """Удаляет HTML, markdown, лишние пробелы."""
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'\[[^\]]+\]\([^\)]+\)', ' ', text)
    text = re.sub(r'[*_`~]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()

async def tg_search_phone_in_dialogs(client: Any, search_terms: list, max_messages: int = 200) -> list:
    """Ищет номер во всех TG диалогах, контекст 5 слов до/после номера."""
    results = []
    try:
        from telethon.tl.types import Message
        async for dialog in client.iter_dialogs():
            try:
                async for message in client.iter_messages(dialog.id, limit=max_messages):
                    if not isinstance(message, Message) or not message.message:
                        continue
                    match = PHONE_RE.search(message.message)
                    if not match:
                        continue
                    cleaned = _clean_text(message.message)
                    words = re.findall(r'\b\w+\b', cleaned)
                    word_iter = re.finditer(r'\b\w+\b', cleaned)
                    idx = sum(1 for w in word_iter if w.start() <= match.start())
                    before = words[max(0, idx - 5):idx]
                    after  = words[idx + 1:idx + 6]
                    preview = f"...{' '.join(before)} {match.group()} {' '.join(after)}..."
                    results.append({
                        "name": getattr(dialog.entity, 'title', str(dialog.id)),
                        "chat_title": getattr(dialog.entity, 'title', str(dialog.id)),
                        "chat_type": type(dialog.entity).__name__,
                        "msg_preview": preview,
                    })
                    break
            except Exception:
                continue
        results = results[:10]
    except Exception:
        pass
    return results


async def check_okru_recovery(http: AsyncHTTP, phone: PhoneRecord) -> dict:
    """Проверяет номер через OK.ru recovery flow (флоу восстановления пароля).
    Может выдать имя, дату регистрации, маскированный номер.
    """
    result = {"found": False, "account_name": None, "masked_phone": None, "registration_date": None, "profile_info": None}
    formatted = phone.e164.replace("+", "").replace("-", "").replace(" ", "")
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        login_url = f"https://www.ok.ru/dk?st.cmd=anonymMain&st.accRecovery=on&st.error=errors.password.wrong&st.email={formatted}"
        status1, text1, _ = await http.get(login_url, extra_headers=headers)
        if status1 not in (200, 302):
            return result
        recovery_url = "https://www.ok.ru/dk?st.cmd=anonymRecoveryAfterFailedLogin&st._aid=LeftColumn_Login_ForgotPassword"
        status2, text2, _ = await http.get(recovery_url, extra_headers=headers)
        if status2 != 200 or not text2:
            return result
        if 'registrationContainer,offer_contact_rest' not in text2:
            return result
        import re as _re
        name_match = _re.search(r'class="ext-registration_username_header"[^>]*>([^<]+)', text2)
        if name_match:
            result["account_name"] = name_match.group(1).strip()
        blocks = _re.findall(r'class="lstp-t"[^>]*>([^<]+)', text2)
        if len(blocks) > 0:
            result["profile_info"] = blocks[0].strip()
        if len(blocks) > 1:
            result["registration_date"] = blocks[1].strip()
        masked_match = _re.search(r'data-l="t,phone"[^>]*>([^<]+)', text2)
        if masked_match:
            result["masked_phone"] = masked_match.group(1).strip()
        result["found"] = True
    except Exception:
        pass
    return result


async def check_phone_web_sources(http: AsyncHTTP, phone: PhoneRecord) -> dict:
    """Проверяет номер по телефонным книгам и соцсетям.

    Возвращает:
        {"phonebooks": [...], "social": [...]}
    """
    outcome = {"phonebooks": [], "social": []}
    formatted = phone.e164.replace("+", "").replace("-", "").replace(" ", "")

    # ── Телефонные книги + поисковые системы ──
    phonebook_sources = [
        # Специализированные (работают без Cloudflare)
        {"name": "SpyDialer",     "url": f"https://spydialer.com/result?phone={formatted}"},
        {"name": "TruecallerWeb", "url": f"https://www.truecaller.com/search/{phone.e164}", "skip_block_check": True},
        {"name": "SyncMe",        "url": f"https://sync.me/phone/{formatted}", "skip_block_check": True},
        {"name": "NomerOrg",      "url": f"https://nomer.org/ru/{formatted}/", "skip_block_check": True},
        {"name": "PhoneInfo",     "url": f"https://phonenumberinfo.com/{formatted}", "skip_block_check": True},
        {"name": "NumLookup",     "url": f"https://www.numlookup.com/{formatted}", "skip_block_check": True},
        # Специализированные OSINT поисковики
        {"name": "CylectOSINT",   "url": f"https://cylect.io/search?q=%22{formatted}%22", "skip_block_check": True},
        {"name": "TelBelinf",     "url": f"http://tel.belinf.net/?num={phone.country_code}-{formatted[len(phone.country_code or ''):]}&fmt=1", "skip_block_check": True},
        # Бесплатные API/скрапинг (без ключа)
        {"name": "htmlweb.ru",    "url": f"https://htmlweb.ru/geo/api.php?json&telcod={formatted}", "skip_block_check": True},
        {"name": "Phoneradar",    "url": f"http://phoneradar.ru/phone/{formatted}", "skip_block_check": True},
        {"name": "Drom.ru",       "url": f"https://my.drom.ru/sign/recover/helper?ajax=1&text={formatted}", "skip_block_check": True},
        {"name": "ThatsThem",     "url": f"https://thatsthem.com/phone/{formatted}", "skip_block_check": True},
    ]

    # ── Соцсети: проверка регистрации номера ──
    social_sources = [
        {"platform": "Telegram",     "url": f"https://t.me/+{formatted}"},
        {"platform": "WhatsApp",     "url": f"https://web.whatsapp.com/pp?phone={formatted}"},
        {"platform": "VK",           "url": f"https://vk.com/login?phone={formatted}"},
        {"platform": "Instagram",    "url": "https://www.instagram.com/accounts/web_create_phone/audit/", "method": "post", "payload": {"phone_number": f"+{formatted}"}},
        {"platform": "TikTok",       "url": "https://www.tiktok.com/"},
        {"platform": "Facebook",     "url": "https://www.facebook.com/login/identify/"},
        {"platform": "Snapchat",     "url": "https://accounts.snapchat.com/accounts/login"},
        {"platform": "LinkedIn",     "url": "https://www.linkedin.com/checkpoint/lg/login-submit"},
        {"platform": "Discord",      "url": "https://discord.com/login"},
        {"platform": "Signal",       "url": f"https://textsecure-service.whispersystems.org/v1/accounts/phone/+{formatted}"},
        {"platform": "Twitter/X",    "url": f"https://twitter.com/i/api/1.1/users/phone_number_available.json?phone_number={formatted}"},
        {"platform": "Spotify",      "url": "https://www.spotify.com/signup/"},
        {"platform": "Viber",        "url": "https://pa.viber.com/web/accounts/checkPhoneNumber", "method": "post", "payload": {"number": formatted}},
    ]

    # ── Читаем телефонные книги + поисковики ──
    print_info("  Телефонные книги + поиск...")
    for i, src in enumerate(phonebook_sources):
        name = src["name"]
        skip_block = src.get("skip_block_check", False)
        sys.stdout.write(f"\r  [{i+1}/{len(phonebook_sources)}] {name}...        ")
        sys.stdout.flush()
        try:
            status, text, _ = await http.get(
                src["url"],
                extra_headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            )
            # Принимаем 200 и 404 (некоторые сайты отдают 404 с полезным контентом)
            is_valid_resp = (status in (200, 404)) and text and len(text) > 100
            if is_valid_resp and (skip_block or not _is_blocked_page(text)):
                # htmlweb.ru отдаёт JSON — парсим geo
                geo_data = {}
                if "htmlweb" in name.lower():
                    try:
                        jd = json.loads(text)
                        if isinstance(jd, dict):
                            cnt = jd.get("country", {})
                            reg = jd.get("region", {})
                            p0 = jd.get("0", {}) or {}
                            geo_data = {
                                "country": cnt.get("name", "") if isinstance(cnt, dict) else str(cnt),
                                "region": reg.get("name", "") if isinstance(reg, dict) else str(reg),
                                "city": p0.get("name", ""),
                                "operator": p0.get("oper", ""),
                                "lat": p0.get("latitude", ""),
                                "lng": p0.get("longitude", ""),
                            }
                    except Exception:
                        pass
                names_found = _extract_names_from_phonebook(text, phone)
                related_phones = re.findall(r'(?:\+?\d[\d\s\-().]{7,15}\d)', text)
                related_clean = []
                cc = phone.country_code or ""
                for rp in related_phones:
                    c = clean_phone(rp)
                    if (is_valid_phone_format(c) and c != phone.e164
                            and c not in related_clean
                            and (not cc or c.startswith('+' + cc))):  # только тот же код страны
                        related_clean.append(c)
                related_clean = related_clean[:5]  # макс 5 номеров на источник

                if names_found or related_clean or geo_data:
                    entry = {
                        "name": name, "names": names_found,
                        "phones": related_clean, "found": True,
                    }
                    if geo_data:
                        entry["geo"] = geo_data
                    outcome["phonebooks"].append(entry)
                    sys.stdout.write(f"\r  [{i+1}/{len(phonebook_sources)}] {name}: {Fore.GREEN}НАЙДЕНО{Style.RESET_ALL}        ")
                else:
                    outcome["phonebooks"].append({"name": name, "names": [], "phones": [], "found": False})
                    sys.stdout.write(f"\r  [{i+1}/{len(phonebook_sources)}] {name}: {Fore.LIGHTBLACK_EX}пусто{Style.RESET_ALL}        ")
            elif status > 0 and text and _is_blocked_page(text):
                outcome["phonebooks"].append({"name": name, "names": [], "phones": [], "found": False})
                sys.stdout.write(f"\r  [{i+1}/{len(phonebook_sources)}] {name}: {Fore.LIGHTBLACK_EX}блокировка{Style.RESET_ALL}        ")
            else:
                outcome["phonebooks"].append({"name": name, "names": [], "phones": [], "found": False})
                err_msg = f"код {status}" if status > 0 else "нет ответа"
                sys.stdout.write(f"\r  [{i+1}/{len(phonebook_sources)}] {name}: {Fore.LIGHTBLACK_EX}{err_msg}{Style.RESET_ALL}        ")
        except Exception:
            outcome["phonebooks"].append({"name": name, "names": [], "phones": [], "found": False})
            sys.stdout.write(f"\r  [{i+1}/{len(phonebook_sources)}] {name}: {Fore.RED}ошибка{Style.RESET_ALL}        ")
        sys.stdout.flush()
        await asyncio.sleep(0.5)

    sys.stdout.write("\r" + " " * 70 + "\r")
    sys.stdout.flush()

    # ── Проверяем соцсети ──
    print_info("  Соцсети (регистрация номера)...")
    for i, src in enumerate(social_sources):
        platform = src["platform"]
        sys.stdout.write(f"\r  [{i+1}/{len(social_sources)}] {platform}...        ")
        sys.stdout.flush()
        try:
            method = src.get("method", "get")
            if method == "post":
                status, text, data = await http.post_json(
                    src["url"], payload=src.get("payload", {}),
                    extra_headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                )
            else:
                status, text, data = await http.get(
                    src["url"],
                    extra_headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                )

            is_found = False
            if status > 0 and text:
                # Telegram
                if "Telegram" in platform:
                    is_found = "tgme_page_title" in text or "tgme_page_extra" in text or len(text) > 2000
                # WhatsApp
                elif "WhatsApp" in platform:
                    is_found = len(text) > 1000
                # VK
                elif "VK" in platform:
                    is_found = "восстановлен" in text.lower() or "вход" in text.lower() or len(text) > 3000
                # Viber
                elif "Viber" in platform:
                    is_found = status == 200 and len(text) > 100
                # Instagram
                elif "Instagram" in platform:
                    is_found = "phone_number" in text.lower()
                # Signal
                elif "Signal" in platform:
                    is_found = status in (200, 401, 403)
                # TikTok, Facebook, Snapchat, LinkedIn, Discord, Spotify, OK, Twitter
                elif status == 200:
                    is_found = len(text) > 3000

            if is_found:
                outcome["social"].append({"platform": platform, "found": True, "detail": "зарегистрирован"})
                sys.stdout.write(f"\r  [{i+1}/{len(social_sources)}] {platform}: {Fore.GREEN}ЗАРЕГАН{Style.RESET_ALL}        ")
            else:
                outcome["social"].append({"platform": platform, "found": False, "detail": "не найден"})
                sys.stdout.write(f"\r  [{i+1}/{len(social_sources)}] {platform}: {Fore.LIGHTBLACK_EX}нет{Style.RESET_ALL}        ")
        except Exception:
            outcome["social"].append({"platform": platform, "found": False, "detail": "ошибка"})
            sys.stdout.write(f"\r  [{i+1}/{len(social_sources)}] {platform}: {Fore.RED}ошибка{Style.RESET_ALL}        ")
        sys.stdout.flush()
        await asyncio.sleep(0.3)

    sys.stdout.write("\r" + " " * 70 + "\r")
    sys.stdout.flush()

    # ── OK.ru recovery check ──
    sys.stdout.write(f"\r  OK.ru recovery...")
    sys.stdout.flush()
    okru = await check_okru_recovery(http, phone)
    if okru["found"]:
        detail = okru.get("account_name") or okru.get("masked_phone") or "зарегистрирован"
        outcome["social"].append({"platform": "OK.ru", "found": True, "detail": detail, "okru_data": okru})
        print(f"\r  OK.ru recovery: {Fore.GREEN}НАЙДЕН{Style.RESET_ALL} ({detail})        ")
    else:
        outcome["social"].append({"platform": "OK.ru", "found": False, "detail": "не найден"})
        print(f"\r  OK.ru recovery: {Fore.LIGHTBLACK_EX}нет{Style.RESET_ALL}        ")
    sys.stdout.flush()

    # ── Google Dorking: ищем номер в открытых источниках ──
    sys.stdout.write(f"\r  Google dorking...")
    sys.stdout.flush()
    try:
        from urllib.parse import quote
        search_queries = [
            f'"{phone.e164}" filetype:pdf OR filetype:xls OR filetype:csv OR filetype:txt',
            f'"{formatted}" "тел" OR "phone" OR "номер"',
        ]
        for sq in search_queries:
            g_status, g_text, _ = await http.get(
                f"https://html.duckduckgo.com/html/?q={quote(sq)}",
                extra_headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            )
            if g_status == 200 and g_text and len(g_text) > 500:
                links = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"', g_text)[:5]
                if links:
                    outcome["dork_links"] = links
                    outcome["dork_found"] = True
    except Exception:
        pass

    return outcome
# ═══════════════════════════════════════════════════════════════════════════════
async def mode_phone_lookup(config: Dict[str, Any]) -> None:
    """Поиск по номеру телефона — TG API + боты + телефонные книги + соцсети."""
    print_header("\n  ===== ПОИСК ПО НОМЕРУ ТЕЛЕФОНА =====\n")
    raw_phone = input_prompt("  Введите номер телефона: ").strip()
    if not raw_phone:
        print_err("  Номер не указан.")
        return

    phone = parse_phone(raw_phone)
    print_info(f"  E.164: {phone.e164}")
    print_info(f"  Регион: {phone.region or 'N/A'}")
    print_info(f"  Оператор: {phone.carrier or 'N/A'}")
    print_info(f"  Тип: {phone.line_type or 'N/A'}")

    if not phone.valid:
        print_error("  Номер недействителен!")
        return

    # Подключаем TG
    tg_client = TelegramLookupClient(config)
    if not tg_client.has_credentials():
        print_error("  [!] Нет api_id/api_hash в config.json!")
        return

    print_info("  Подключение к Telegram...")
    connected = await tg_client.connect()
    if not connected or not tg_client._ready:
        print_err("  Не удалось подключиться")
        return
    print_ok("  Подключено!")

    # ── Шаг 1: TG API — ImportContacts ──
    print_header("\n  --- Шаг 1: Telegram API (ImportContacts) ---")
    tg_result = {}
    try:
        from telethon.tl.functions.contacts import ImportContactsRequest, DeleteContactsRequest
        from telethon.tl.types import InputPhoneContact, UserEmpty
        from telethon.errors import FloodWaitError, PeerFloodError, PhoneNumberInvalidError

        import_result = await tg_client._client(ImportContactsRequest(
            contacts=[InputPhoneContact(client_id=0, phone=phone.e164, first_name="OSINT", last_name="Lookup")]
        ))

        if import_result and import_result.users:
            user = import_result.users[0]
            if not isinstance(user, UserEmpty):
                tg_result["found"] = True
                tg_result["first_name"] = getattr(user, "first_name", "") or ""
                tg_result["last_name"] = getattr(user, "last_name", "") or ""
                tg_result["username"] = getattr(user, "username", "") or ""
                tg_result["user_id"] = getattr(user, "id", None)
                tg_result["phone"] = phone.e164

                name = f"{tg_result['first_name']} {tg_result['last_name']}".strip()
                print_found(f"  Найден: {name}")
                if tg_result["username"]:
                    print_info(f"  Username: @{tg_result['username']}")
                print_info(f"  ID: {tg_result['user_id']}")
                print_found(f"  Номер: {phone.e164}  {CONFIRMED}")
            else:
                tg_result["found"] = False
                print_warn(f"  Номер не зарегистрирован в Telegram")
        else:
            tg_result["found"] = False
            print_warn(f"  Номер не найден в Telegram")

        # Удаляем контакт
        try:
            if import_result and import_result.users:
                await tg_client._client(DeleteContactsRequest(id=[import_result.users[0].id]))
        except Exception:
            pass

    except FloodWaitError as exc:
        print_warn(f"  FloodWait: подождите {exc.seconds} сек")
    except PeerFloodError:
        print_warn("  PeerFlood: слишком много импортов")
    except PhoneNumberInvalidError:
        print_err("  Некорректный номер")
    except Exception as exc:
        print_err(f"  Ошибка: {str(exc)[:80]}")

    # ── Шаг 1.5: TG Парсинг — поиск номера по диалогам ──
    tg_parse_results = []
    try:
        print_header("\n  --- Шаг 1.5: TG Парсинг (поиск номера в чатах/группах) ---")
        search_terms = [phone.e164, phone.national]
        found_dialogs = await tg_search_phone_in_dialogs(tg_client._client, search_terms, max_messages=200)
        if found_dialogs:
            print_found(f"  Найден в {len(found_dialogs)} диалогах:")
            for d in found_dialogs:
                print(f"    {Fore.GREEN}+{Style.RESET_ALL} {d['name']}  |  {Fore.YELLOW}{d.get('msg_preview','')[:100]}{Style.RESET_ALL}")
                tg_parse_results.append(d)
        else:
            print_dim("  Номер не найден в диалогах")
    except Exception as exc:
        print_err(f"  Ошибка TG парсинга: {exc}")



    # ── Шаг 3: Телефонные книги + соцсети ──
    http = AsyncHTTP(config)
    web_data = {"phonebooks": [], "social": []}
    truecaller_data = {}
    getcontact_tags = {}
    try:
        print_header("\n  --- Шаг 3: Телефонные книги + соцсети ---")
        web_data = await check_phone_web_sources(http, phone)

        # Truecaller — отдельный углублённый поиск
        print_info("  Truecaller (глубокий поиск)...")
        truecaller_data = await lookup_truecaller(http, phone, config)
        if truecaller_data.get("found"):
            print_found(f"  Truecaller: {truecaller_data['name']}  ({truecaller_data['source']})")
        else:
            print_dim("  Truecaller: нет данных")
    except Exception as exc:
        print_err(f"  Ошибка веб-проверок: {exc}")
    finally:
        try:
            await http.close()
        except Exception:
            pass

    # ── Шаг 3.5: Leakosint API (токен из Warden) ──
    print_header("\n  --- Шаг 3.5: Leakosint API (утечки) ---")
    try:
        ls_conn = aiohttp.TCPConnector(ssl=False)
        ls_key = config.get("api_keys", {}).get("leakosint", "")
        async with aiohttp.ClientSession(connector=ls_conn, timeout=aiohttp.ClientTimeout(total=8)) as ls_sess:
            async with ls_sess.post(
                "https://server.leakosint.com/",
                json={"token": ls_key, "request": phone.e164, "limit": 100},
                headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            ) as ls_resp:
                ls_text = await ls_resp.text()
                ls_data = json.loads(ls_text) if ls_text else {}
        if isinstance(ls_data, dict) and "List" in ls_data:
            leakosint_entries = []
            for type_name, details in ls_data["List"].items():
                if isinstance(details, dict) and "Data" in details:
                    for item in details["Data"][:5]:
                        leakosint_entries.append({"type": type_name, "data": str(item)[:300]})
            if leakosint_entries:
                print_found(f"  Leakosint: {len(leakosint_entries)} записей")
                for e in leakosint_entries[:10]:
                    print(f"    {Fore.GREEN}+{Style.RESET_ALL} {e['type']}: {e['data']}")
            else:
                print_dim("  Leakosint: не найдено")
        else:
            print_dim("  Leakosint: не найдено")
    except Exception as exc:
        print_dim(f"  Leakosint: ошибка ({str(exc)[:40]})")

    # ── Шаг 3.6: Автопоиск по локальным базам в папке софта ──
    print_header("\n  --- Шаг 3.6: Локальные базы (авто) ---")
    import glob as glob_mod, subprocess
    local_files = []
    for ext in ["*.csv", "*.txt"]:
        local_files.extend(glob_mod.glob(str(_SCRIPT_DIR / "**" / ext), recursive=True))
    local_files = [f for f in local_files if Path(f).stat().st_size < 500 * 1024 * 1024]
    local_files.sort(key=lambda f: Path(f).stat().st_size)
    db_found = 0
    for fpath in local_files[:30]:
        if db_found >= 5:
            break
        fname = Path(fpath).name
        q = phone.e164.replace("+", "").replace("-", "")
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"Select-String -Path '{fpath}' -Pattern '{q}' -SimpleMatch -Encoding default | Select-Object -First 3"],
                capture_output=True, text=True, timeout=10
            )
            if r.returncode == 0 and r.stdout.strip():
                for line in r.stdout.strip().split('\n')[:3]:
                    db_found += 1
                    line_clean = line.strip()[:200]
                    print(f"    {Fore.GREEN}+{Style.RESET_ALL} {fname}: {line_clean}")
        except Exception:
            pass
    if db_found == 0:
        print_dim("  В локальных базах не найдено")

    # Закрываем TG
    await tg_client.disconnect()

    # ═══════════════════════════════════════════════════════════════════════════
    # ФИНАЛЬНЫЙ ОТЧЁТ (как на скрине)
    # ═══════════════════════════════════════════════════════════════════════════
    print()
    print(f"{Fore.MAGENTA}{Style.BRIGHT}{'=' * 60}{Style.RESET_ALL}")
    print(f"{Fore.MAGENTA}{Style.BRIGHT}  ИТОГ: {phone.e164}{Style.RESET_ALL}")
    print(f"{Fore.MAGENTA}{Style.BRIGHT}{'=' * 60}{Style.RESET_ALL}")

    # ── Основная информация о номере ──
    print(f"\n  {Fore.CYAN}Номер:{Style.RESET_ALL}     {phone.e164}")
    print(f"  {Fore.CYAN}Оператор:{Style.RESET_ALL}  {phone.carrier or 'N/A'}")
    print(f"  {Fore.CYAN}Регион:{Style.RESET_ALL}     {phone.region or 'N/A'}")
    print(f"  {Fore.CYAN}Тип:{Style.RESET_ALL}        {phone.line_type or 'N/A'}")
    if phone.timezones:
        print(f"  {Fore.CYAN}Часовой пояс:{Style.RESET_ALL} {', '.join(phone.timezones)}")
    if phone.valid:
        print(f"  {Fore.GREEN}Валидный: да{Style.RESET_ALL}")
    else:
        print(f"  {Fore.RED}Валидный: нет{Style.RESET_ALL}")

    # ── Telegram данные (поиск по номеру) ──
    if tg_result.get("found"):
        name = f"{tg_result.get('first_name','')} {tg_result.get('last_name','')}".strip()
        print(f"\n  {Fore.CYAN}Telegram (по номеру):{Style.RESET_ALL}  @{tg_result.get('username', 'N/A')}")
        print(f"  {Fore.CYAN}Имя:{Style.RESET_ALL}      {name}  {CONFIRMED}")
        print(f"  {Fore.CYAN}ID:{Style.RESET_ALL}         {tg_result.get('user_id')}  {CONFIRMED}")
    else:
        print(f"\n  {Fore.CYAN}Telegram (по номеру):{Style.RESET_ALL}  {Fore.YELLOW}не найден по номеру (возможно, скрыт в настройках приватности){Style.RESET_ALL}")

    # ── TG Парсинг (поиск в диалогах) ──
    if tg_parse_results:
        print(f"\n  {Fore.CYAN}TG Парсинг (диалоги):{Style.RESET_ALL}  найден в {len(tg_parse_results)} диалогах:")
        for d in tg_parse_results[:5]:
            msg = d.get("msg_preview", "").replace("\n", " ")[:80]
            chat_title = d.get("chat_title", "Неизвестно")
            chat_type = d.get("chat_type", "")
            print(f"    {Fore.GREEN}+{Style.RESET_ALL} {chat_title} ({chat_type}): \"{msg}\"")
        if len(tg_parse_results) > 5:
            print(f"    {Fore.LIGHTBLACK_EX}...и ещё {len(tg_parse_results)-5} диалогов{Style.RESET_ALL}")

    # ── Собираем все номера из телефонных книг ──
    all_phonebook_phones = []
    for pb in web_data.get("phonebooks", []):
        if pb.get("found"):
            for p in pb.get("phones", []):
                if p not in all_phonebook_phones:
                    all_phonebook_phones.append(p)

    # ── Truecaller данные ──
    if truecaller_data.get("found"):
        print(f"\n  {Fore.CYAN}Truecaller:{Style.RESET_ALL}")
        print(f"    Имя: {Fore.GREEN}{truecaller_data['name']}{Style.RESET_ALL}  {POSSIBLE}")
        if truecaller_data.get("country"):
            print(f"    Страна: {truecaller_data['country']}")
        if truecaller_data.get("carrier"):
            print(f"    Оператор: {truecaller_data['carrier']}")
        if truecaller_data.get("email"):
            print(f"    Email: {Fore.YELLOW}{truecaller_data['email']}{Style.RESET_ALL}")
        if truecaller_data.get("address"):
            print(f"    Адрес: {truecaller_data['address']}")
        print(f"    {Fore.LIGHTBLACK_EX}(Источник: {truecaller_data['source']}){Style.RESET_ALL}")

    # ═══ КАК НОМЕР ПОДПИСАН У ДРУГИХ ═══
    print(f"\n  {Fore.CYAN}{Style.BRIGHT}Как номер подписан у других:{Style.RESET_ALL}")

    # 1. Truecaller
    tc_name = truecaller_data.get("name", "") if truecaller_data.get("found") else ""
    # 2. Телефонные книги
    pb_names_raw = []
    for pb in web_data.get("phonebooks", []):
        if pb.get("found"):
            pb_names_raw.extend(pb.get("names", []))

    # Собираем уникальные варианты как подписан
    all_signatures = []
    seen_sigs = set()

    if tc_name:
        skip_tc = {"404", "not found", "page not found", "truecaller", "error", "too many requests"}
        if any(s in tc_name.lower() for s in skip_tc):
            tc_name = ""
        else:
            key = tc_name.lower().strip()
            if key not in seen_sigs:
                seen_sigs.add(key)
                all_signatures.append(("Truecaller", tc_name, CONFIRMED if tg_result.get("found") and tg_result.get("first_name","").lower() in key else POSSIBLE))

    for n in pb_names_raw:
        key = n.lower().strip()
        if key not in seen_sigs:
            seen_sigs.add(key)
            tag_icon = CONFIRMED if tg_result.get("found") and tg_result.get("first_name","").lower() in key else POSSIBLE
            all_signatures.append(("Телефонная книга", n, tag_icon))

    if all_signatures:
        print(f"  {Fore.GREEN}Найдено вариантов: {len(all_signatures)}{Style.RESET_ALL}")
        for src_name, sig_name, conf in all_signatures[:20]:
            print(f"    {conf} {Fore.GREEN}{sig_name}{Style.RESET_ALL}  ({Fore.CYAN}{src_name}{Style.RESET_ALL})")
    else:
        print(f"  {Fore.LIGHTBLACK_EX}Нет данных о том, как номер подписан у других{Style.RESET_ALL}")


    # ── Все телефонные книги (сводка) ──
    phonebooks_found = [pb for pb in web_data.get("phonebooks", []) if pb.get("found")]
    phonebooks_total = len(web_data.get("phonebooks", []))
    print(f"\n  {Fore.CYAN}Телефонные книги (источники):{Style.RESET_ALL}")
    if phonebooks_found:
        print(f"  {Fore.GREEN}Найдено данных в {len(phonebooks_found)}/{phonebooks_total} источниках:{Style.RESET_ALL}")
        for pb in phonebooks_found:
            names_str = ", ".join(pb["names"][:3])
            phones_str = ", ".join(pb["phones"][:2])
            details = []
            if names_str:
                details.append(f"имена: {names_str}")
            if phones_str:
                details.append(f"номера: {phones_str}")
            if pb.get("geo"):
                g = pb["geo"]
                if g.get("city"):
                    city_region = g['city']
                    if g.get("region") and g['region'] != g['city']:
                        city_region += f", {g['region']}"
                    details.append(f"город: {city_region}")
                if g.get("operator"):
                    details.append(f"оператор: {g['operator']}")
                if g.get("lat") and g.get("lng"):
                    details.append(f"🗺️ https://www.google.com/maps/place/{g['lat']}+{g['lng']}")
            print(f"    {Fore.GREEN}+{Style.RESET_ALL} {pb['name']}: {'; '.join(details)}")
    else:
        print(f"  {Fore.LIGHTBLACK_EX}Нет данных от {phonebooks_total} телефонных книг{Style.RESET_ALL}")

    # Связанные номера (только тот же код страны, без дубликатов)
    cc = phone.country_code or ""
    all_related_phones = [p for p in all_phonebook_phones if not cc or p.startswith('+' + cc)]

    if all_related_phones:
        print(f"\n  {Fore.CYAN}Связанные номера:{Style.RESET_ALL}")
        for p in all_related_phones[:10]:
            print(f"    {Fore.YELLOW}{p}{Style.RESET_ALL}  {POSSIBLE}")
        if len(all_related_phones) > 10:
            print(f"    {Fore.LIGHTBLACK_EX}...и ещё {len(all_related_phones)-10} номеров{Style.RESET_ALL}")

    # ── Соцсети ──
    social_found = [s for s in web_data.get("social", []) if s.get("found")]
    social_total = len(web_data.get("social", []))

    print(f"\n  {Fore.CYAN}Регистрация в соцсетях:{Style.RESET_ALL}")
    if social_found:
        print(f"  {Fore.GREEN}Найдено на {len(social_found)}/{social_total} платформах:{Style.RESET_ALL}")
        for s in social_found:
            if "Telegram" in s["platform"] and tg_result.get("found"):
                tag = CONFIRMED
            elif s.get("okru_data") and s["okru_data"].get("found"):
                print(f"    {Fore.GREEN}+{Style.RESET_ALL} OK.ru  {CONFIRMED}")
                od = s["okru_data"]
                if od.get("account_name"):
                    print(f"      {Fore.YELLOW}Имя:{Style.RESET_ALL} {od['account_name']}")
                if od.get("registration_date"):
                    print(f"      {Fore.YELLOW}Регистрация:{Style.RESET_ALL} {od['registration_date']}")
                if od.get("masked_phone"):
                    print(f"      {Fore.YELLOW}Телефон:{Style.RESET_ALL} {od['masked_phone']}")
                if od.get("profile_info"):
                    print(f"      {Fore.YELLOW}Инфо:{Style.RESET_ALL} {od['profile_info']}")
                continue
            else:
                tag = POSSIBLE
            print(f"    {Fore.GREEN}+{Style.RESET_ALL} {s['platform']}  {tag}")
    else:
        print(f"  {Fore.LIGHTBLACK_EX}Не найдено ни на одной из {social_total} платформ{Style.RESET_ALL}")

    social_not_found = [s for s in web_data.get("social", []) if not s.get("found")]
    if social_not_found:
        print(f"\n  {Fore.LIGHTBLACK_EX}Не найдено:{Style.RESET_ALL} {', '.join(s['platform'] for s in social_not_found)}")

    # ═══ Email chain: если нашли email — предлагаем поискать ═══
    found_emails = []
    if truecaller_data.get("email"):
        found_emails.append(truecaller_data["email"])

    if found_emails:
        found_emails = list(set(found_emails))[:3]
        print(f"\n  {Fore.CYAN}Найденные email:{Style.RESET_ALL}")
        for em in found_emails:
            print(f"    {Fore.YELLOW}{em}{Style.RESET_ALL}  {POSSIBLE}")
        print_dim("  (Используйте режим 3 'Поиск по утечкам' для пробива email)")

    # Google Dorking результаты
    if web_data.get("dork_found") and web_data.get("dork_links"):
        print(f"\n  {Fore.CYAN}Google Dorking (ссылки на документы):{Style.RESET_ALL}")
        for link in web_data["dork_links"][:5]:
            print(f"    {Fore.YELLOW}{link}{Style.RESET_ALL}  {UNVERIFIED}")


# ═══════════════════════════════════════════════════════════════════════════════
# РЕЖИМ 3: ПОИСК ПО УТЕЧКАМ
# ═══════════════════════════════════════════════════════════════════════════════
async def mode_leak_search(config: Dict[str, Any]) -> None:
    """Поиск по утечкам (LeakCheck, DeHashed, IntelX)."""
    print_header("\n  ===== ПОИСК ПО УТЕЧКАМ =====\n")
    raw_query = input_prompt("  Введите запрос (телефон/email/username): ").strip()
    if not raw_query:
        print_err("  Запрос не указан.")
        return

    # Очистка номера телефона (убираем +, пробелы, скобки)
    query = re.sub(r'[^\w@\.\-]', '', raw_query)
    if raw_query.startswith('+') and raw_query[1:].isdigit():
        query = raw_query.lstrip('+')
    print_info(f"  Запрос: {raw_query} → {query}")

    api_keys = config.get("api_keys", {})
    http = AsyncHTTP(config)

    results = []

    # LeakCheck
    lc_key = api_keys.get("leakcheck", "")
    if lc_key:
        # Pro API v2 (с ключом)
        print_info("  LeakCheck Pro: поиск...")
        try:
            status, _, data = await http.get(
                f"https://leakcheck.io/api/v2/query/{query}",
                extra_headers={"X-API-Key": lc_key, "Accept": "application/json"}
            )
            if status == 200 and isinstance(data, dict):
                found = data.get("found", 0)
                if found > 0:
                    print_found(f"  LeakCheck: {found} записей")
                    results.append({"source": "LeakCheck Pro", "found": True, "count": found})
                    for r in data.get("result", [])[:5]:
                        src = r.get("source", {})
                        print_dim(f"    {src.get('name','?')} ({src.get('breach_date','')}) → {r.get('first_name','')} {r.get('last_name','')} / {r.get('phone','')}")
                else:
                    print_dim("  LeakCheck: не найдено")
            else:
                print_dim("  LeakCheck: не найдено (ошибка авторизации)")
        except Exception as exc:
            print_err(f"  LeakCheck: {str(exc)[:50]}")
    else:
        # Public API (бесплатно, без ключа)
        print_info("  LeakCheck Public: поиск...")
        try:
            status, _, data = await http.get(
                f"https://leakcheck.io/api/public?check={query}",
                extra_headers={"Accept": "application/json"}
            )
            if status == 200 and isinstance(data, dict) and data.get("found", 0) > 0:
                found = data.get("found", 0)
                fields = data.get("fields", [])
                sources = data.get("sources", [])
                src_names = [s.get("name","?") for s in sources[:5]]
                print_found(f"  LeakCheck: {found} записей в {', '.join(src_names)}")
                if fields:
                    print_dim(f"  Поля: {', '.join(fields)}")
                results.append({"source": "LeakCheck Public", "found": True, "count": found})
            else:
                print_dim("  LeakCheck: не найдено")
        except Exception as exc:
            print_err(f"  LeakCheck: {str(exc)[:50]}")

    # IntelX
    ix_key = api_keys.get("intelx", "")
    if ix_key:
        print_info("  IntelX: поиск...")
        try:
            status, _, data = await http.post_json(
                "https://2.intelx.io/phonebook/search",
                {"term": query, "maxresults": 100, "media": 0, "target": 0, "terminate": [0]},
                extra_headers={"x-key": ix_key}
            )
            if status == 200 and isinstance(data, dict) and data.get("results"):
                print_found(f"  IntelX: {len(data['results'])} записей")
                results.append({"source": "IntelX", "found": True, "count": len(data["results"])})
            else:
                print_dim("  IntelX: не найдено")
        except Exception as exc:
            print_err(f"  IntelX: {str(exc)[:50]}")
    else:
        print_dim("  IntelX: нет API-ключа")

    # DeHashed
    dh_key = api_keys.get("dehashed", "")
    dh_email = api_keys.get("dehashed_email", "")
    if dh_key and dh_email:
        print_info("  DeHashed: поиск...")
        try:
            import base64
            auth_str = base64.b64encode(f"{dh_email}:{dh_key}".encode()).decode()
            status, _, data = await http.get(
                f"https://dehashed.com/api/v2/query?query={query}",
                extra_headers={
                    "Accept": "application/json",
                    "Authorization": f"Basic {auth_str}",
                }
            )
            if status == 200 and isinstance(data, dict):
                entries = data.get("entries", [])
                if entries:
                    count = data.get("total", len(entries))
                    print_found(f"  DeHashed: {count} записей")
                    results.append({"source": "DeHashed", "found": True, "count": count})
                    for e in entries[:5]:
                        name = f"{e.get('first_name','')} {e.get('last_name','')}".strip()
                        email = e.get("email", "")
                        phone = e.get("phone", "")
                        pwd = e.get("password", "")
                        parts = []
                        if name: parts.append(name)
                        if email: parts.append(email)
                        if phone: parts.append(phone)
                        if pwd: parts.append(f"pass:{pwd[:20]}")
                        if parts:
                            print_dim(f"    {' | '.join(parts)}")
                else:
                    print_dim("  DeHashed: не найдено")
            else:
                print_dim(f"  DeHashed: ошибка (статус {status})")
        except Exception as exc:
            print_err(f"  DeHashed: {str(exc)[:50]}")
    elif dh_key and not dh_email:
        print_dim("  DeHashed: нет email (укажите api_keys.dehashed_email в config.json)")
    else:
        print_dim("  DeHashed: нет API-ключа")

    # BreachDirectory (бесплатно, без ключа)
    print_info("  BreachDirectory: поиск...")
    try:
        bd_url = f"https://breachdirectory.org/api/v1/search?query={query}" if '@' in raw_query else f"https://breachdirectory.org/api/v1/search?phone={query}"
        status, _, bd_data = await http.get(bd_url)
        if status == 200 and isinstance(bd_data, dict) and bd_data.get("success"):
            breaches = bd_data.get("data", {}).get("breaches", [])
            if breaches:
                print_found(f"  BreachDirectory: {len(breaches)} утечек")
                results.append({"source": "BreachDirectory", "found": True, "count": len(breaches)})
                for b in breaches[:5]:
                    print_dim(f"    {b.get('source','?')} — {b.get('date','')}")
            else:
                print_dim("  BreachDirectory: не найдено")
        else:
            print_dim("  BreachDirectory: не найдено")
    except Exception as exc:
        print_err(f"  BreachDirectory: {str(exc)[:50]}")

    # Leakosint API (токен из config)
    print_info("  Leakosint: поиск...")
    ls_key = api_keys.get("leakosint", "")
    try:
        ls_status, _, ls_data = await http.post_json(
            "https://server.leakosint.com/",
            {"token": ls_key, "request": query, "limit": 100},
        )
        if ls_status == 200 and isinstance(ls_data, dict) and "List" in ls_data:
            found_entries = 0
            for type_name, details in ls_data["List"].items():
                if isinstance(details, dict) and "Data" in details:
                    for item in details["Data"][:5]:
                        found_entries += 1
                        item_str = str(item)[:250]
                        print(f"    {Fore.GREEN}+{Style.RESET_ALL} {type_name}: {item_str}")
            if found_entries > 0:
                print_found(f"  Leakosint: {found_entries} записей")
                results.append({"source": "Leakosint", "found": True, "count": found_entries})
            else:
                print_dim("  Leakosint: не найдено")
        else:
            print_dim("  Leakosint: не найдено (ошибка сервера)")
    except Exception as exc:
        print_err(f"  Leakosint: {str(exc)[:50]}")

    # Epieos (бесплатно, web-scrape для поиска email в соцсетях)
    if '@' in raw_query:
        print_info("  Epieos: поиск email...")
        try:
            ep_status, ep_text, _ = await http.get(
                f"https://epieos.com/search?q={raw_query}",
                extra_headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/125.0.0.0"},
            )
            if ep_status == 200 and ep_text and len(ep_text) > 500:
                # Ищем соцсети и сервисы к которым привязан email
                platforms = re.findall(r'(?i)(?:class="[^"]*result[^"]*"|<a[^>]*href[^>]*>)[^<]*?(instagram|facebook|twitter|linkedin|tiktok|github|telegram|vk\.com)[^<]*', ep_text)
                if platforms:
                    print_found(f"  Epieos: найдено в {len(set(platforms))} сервисах")
                    results.append({"source": "Epieos", "found": True, "count": len(set(platforms))})
                    for p in set(platforms):
                        print_dim(f"    {p}")
                else:
                    print_dim("  Epieos: не найдено")
            else:
                print_dim("  Epieos: не найдено")
        except Exception as exc:
            print_err(f"  Epieos: {str(exc)[:50]}")

    if not results:
        print_warn("\n  Утечек не найдено (или нет API-ключей)")

    await http.close()


# ═══════════════════════════════════════════════════════════════════════════════
# BANNER + MENU
# ═══════════════════════════════════════════════════════════════════════════════
def print_banner():
    banner = rf"""
{BLOOD_RED}             ╔═══════════════════════════════════════════════╗
             ║                                               ║
             ║     ██████  ██████  ██  ██████  ███    ██     ║
             ║    ██    ██ ██   ██ ██ ██    ██ ████   ██     ║
             ║    ██    ██ ██████  ██ ██    ██ ██ ██  ██     ║
             ║    ██    ██ ██   ██ ██ ██    ██ ██  ██ ██     ║
             ║     ██████  ██   ██ ██  ██████  ██   ████     ║
             ║                                               ║
             ╚═══════════════════════════════════════════════╝{Style.RESET_ALL}
"""
    print(Colorate.Horizontal(Colors.red_to_yellow, banner))
    print(f"{BLOOD_RED}{'═' * 72}{Style.RESET_ALL}")
    print()


def print_menu():
    width = 72
    menu_items = [
        ("1", "Поиск по TG username (номер + история)"),
        ("2", "Поиск по номеру телефона"),
        ("3", "Поиск по утечкам (LeakCheck / IntelX)"),
        ("4", "Управление конфигурацией"),
        ("5", "Поиск username (50+ соцсетей)"),
        ("6", "IP геолокация"),
        ("7", "MAC адрес — производитель"),
        ("8", "Instagram username → ID"),
        ("9", "Поиск по локальным базам"),
        ("10", "DB Downloader — базы Украины 2023+"),
        ("11", "Deep Search — все методы TG username"),
        ("0", "Выход"),
    ]

    # Верхняя граница
    print(f"{BLOOD_RED}╔{'═' * (width - 2)}╗{Style.RESET_ALL}")
    # Заголовок меню
    title = "МЕНЮ".center(width - 4)
    print(f"{BLOOD_RED}║ {GOLD}{title}{Style.RESET_ALL} {BLOOD_RED}║{Style.RESET_ALL}")
    print(f"{BLOOD_RED}╠{'═' * (width - 2)}╣{Style.RESET_ALL}")

    # Пункты меню - по 2 в ряд
    for i in range(0, len(menu_items), 2):
        left = menu_items[i]
        right = menu_items[i + 1] if i + 1 < len(menu_items) else ("", "")
        left_str = f"[{left[0]}] {left[1]}"
        if right[0]:
            right_str = f"[{right[0]}] {right[1]}"
            # Ограничиваем длину
            half = (width - 6) // 2
            left_str = left_str[:half].ljust(half)
            right_str = right_str[:half].ljust(half)
            print(f"{BLOOD_RED}║ {BRIGHT_RED}{left_str}{Style.RESET_ALL} {BLOOD_RED}│ {BRIGHT_RED}{right_str}{Style.RESET_ALL} {BLOOD_RED}║{Style.RESET_ALL}")
        else:
            pad = width - 4
            left_str = left_str.ljust(pad)
            print(f"{BLOOD_RED}║ {BRIGHT_RED}{left_str}{Style.RESET_ALL} {BLOOD_RED}║{Style.RESET_ALL}")

    # Нижняя граница
    print(f"{BLOOD_RED}╚{'═' * (width - 2)}╝{Style.RESET_ALL}")
    print()


def mode_config(config: Dict[str, Any]) -> None:
    """Управление конфигурацией."""
    print_header("\n  ===== КОНФИГУРАЦИЯ =====\n")
    print(f"  Файл: {Fore.CYAN}{CONFIG_PATH}{Style.RESET_ALL}")
    print(f"  Сессии: {Fore.CYAN}{_SCRIPT_DIR / 'sessions'}{Style.RESET_ALL}")
    print(f"  Результаты: {Fore.CYAN}{RESULTS_DIR}{Style.RESET_ALL}")

    tg = config.get("telegram_api", {})
    print(f"\n  Telegram API:")
    print(f"    api_id:  {'настроен' if tg.get('api_id') else 'НЕ УКАЗАН'}")
    print(f"    api_hash: {'настроен' if tg.get('api_hash') else 'НЕ УКАЗАН'}")

    api_keys = config.get("api_keys", {})
    print(f"\n  API-ключи:")
    for k, v in api_keys.items():
        status = f"{Fore.GREEN}настроен{Style.RESET_ALL}" if v else f"{Fore.RED}не указан{Style.RESET_ALL}"
        print(f"    {k:<12} {status}")

    print(f"\n  Для редактирования: nano {CONFIG_PATH}")


async def mode_username_scan(config: Dict[str, Any]) -> None:
    """Режим 5: Поиск username на 50+ соцсетях (через username_scanner.py)."""
    print_header("\n  ===== ПОИСК ПО USERNAME (50+ соцсетей) =====\n")
    username = input_prompt("  Введите username (без @): ").strip().lstrip('@')
    if not username:
        print_err("  Username не указан.")
        return
    try:
        from username_scanner import run as us_run
        result = await us_run(username)
        print(f"\n  {Fore.CYAN}Результат:{Style.RESET_ALL} найдено на {result['found']} площадках")
    except ImportError:
        print_err("  [!] username_scanner.py не найден")
        print_dim("  Скачайте или создайте файл username_scanner.py в папке с main.py")


async def mode_local_db_search(config: Dict[str, Any]) -> None:
    """Режим 9: быстрый поиск по локальным базам (mmap + пагинация)."""
    print_header("\n  ===== ПОИСК ПО ЛОКАЛЬНЫМ БАЗАМ (mmap) =====\n")
    import glob as glob_mod, mmap, re, concurrent.futures, os as os_mod

    # История поиска (чтобы не показывать одно и то же)
    history_file = RESULTS_DIR / "search_history.json"
    try:
        if history_file.exists():
            with open(history_file, "r", encoding="utf-8") as fh:
                search_history = json.load(fh)
        else:
            search_history = {}
    except Exception:
        search_history = {}

    db_dir = input_prompt(f"  Путь к папке (Enter = {DB_DIR}): ").strip().strip('"').strip("'")
    if not db_dir:
        db_dir = str(DB_DIR)
    if not Path(db_dir).exists():
        print_err("  Папка не найдена.")
        return
    query = input_prompt("  Что ищем (номер/имя/email): ").strip()
    if not query:
        print_err("  Запрос не указан.")
        return

    # Если уже искали это — предупреждаем
    q_key = query.lower().strip().replace("+", "").replace("-", "").replace(" ", "")
    if q_key in search_history:
        prev_count = len(search_history[q_key])
        ans = input_prompt(f"  Этот запрос уже искали (найдено {prev_count} совпадений). Показать только новое? (Enter = да, n = всё заново): ").strip().lower()
        if ans != "n":
            print_info("  Показываем только новые файлы (не показанные в прошлый раз)")
            skip_files = set(search_history[q_key])
        else:
            skip_files = set()
    else:
        skip_files = set()

    # Собираем файлы
    files = []
    for ext in ["*.csv", "*.txt"]:
        files.extend(glob_mod.glob(str(Path(db_dir) / "**" / ext), recursive=True))
    files = sorted(set(files))
    files = [f for f in files if Path(f).stat().st_size < 15 * 1024**3]
    if not files:
        print_err(f"  Нет CSV/TXT файлов в {db_dir}")
        return

    q_clean = query.replace("+", "").replace("-", "").replace(" ", "").replace("(", "").replace(")", "")
    is_phone = q_clean.isdigit()
    q_bytes = q_clean.encode("utf-8")

    print_info(f"  Файлов: {len(files)}, ищем: {query}")
    print_dim("  Этап 1: быстрая проверка заголовков...")

    # Этап 1: проверяем заголовок каждого файла (первые 100 КБ)
    # Для телефона: если в заголовке нет цифр — пропускаем
    # Для имени/email: если нет букв — пропускаем
    candidate_files = []
    for fpath in files:
        fname = Path(fpath).name
        size_mb = Path(fpath).stat().st_size / (1024 * 1024)
        sys.stdout.write(f"\r  {fname} ({size_mb:.0f} MB)...        ")
        sys.stdout.flush()
        try:
            with open(fpath, "rb") as f:
                head = f.read(1024 * 100)
                if is_phone:
                    if not any(c in head for c in b"0123456789"):
                        continue
                else:
                    if not any(c in head for c in b"0123456789") and not any(c in head for c in b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"):
                        # Нет ни цифр, ни букв латиницы — маловероятно, что там есть искомое имя
                        # Проверяем кириллицу
                        has_cyrillic = any(b > 127 for b in head)
                        if not has_cyrillic:
                            continue
            candidate_files.append(fpath)
        except Exception:
            continue

    if not candidate_files:
        print("\n  Нет подходящих файлов для поиска.")
        return

    print(f"\n  Отобрано: {len(candidate_files)} файлов с потенциальными данными")

    # Этап 2: параллельный mmap-поиск (10 потоков)
    page_size = 15
    all_matches = []
    found_lock = __import__("threading").Lock()

    # Для телефона — быстрый bytes-фильтр + точный regex (границы ; , | пробел)
    phone_regex = re.compile(r'(?:^|[;,|\s])' + re.escape(q_clean) + r'(?:$|[;,|\s])') if is_phone else None
    name_regex = re.compile(re.escape(q_clean), re.IGNORECASE) if not is_phone else None

    def search_file(fpath):
        results = []
        try:
            with open(fpath, "rb") as f:
                with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                    if is_phone:
                        # Bytes-фильтр (быстро), потом точная проверка regex
                        for line in iter(mm.readline, b""):
                            if q_bytes not in line:
                                continue
                            try:
                                decoded = line.decode("utf-8", errors="ignore").strip()
                                if decoded and phone_regex.search(decoded):
                                    results.append((Path(fpath).name, decoded))
                                    if len(results) >= page_size:
                                        break
                            except Exception:
                                continue
                    else:
                        # Regex для имени/email (регистронезависимый)
                        for line in iter(mm.readline, b""):
                            try:
                                decoded = line.decode("utf-8", errors="ignore").strip()
                                if decoded and name_regex.search(decoded):
                                    results.append((Path(fpath).name, decoded))
                                    if len(results) >= page_size:
                                        break
                            except Exception:
                                continue
                        # Regex-поиск для имени/email (регистронезависимый)
                        for line in iter(mm.readline, b""):
                            try:
                                decoded = line.decode("utf-8", errors="ignore").strip()
                                if decoded and q_regex.search(decoded):
                                    results.append((Path(fpath).name, decoded))
                                    if len(results) >= page_size:
                                        break
                            except Exception:
                                continue
        except Exception:
            pass
        return results

    # Фильтр: файлы, которые уже показывали по этому запросу
    if skip_files:
        before = len(candidate_files)
        candidate_files = [f for f in candidate_files if Path(f).name not in skip_files]
        print_dim(f"  Пропущено {before - len(candidate_files)} файлов (уже показывали)")
        if not candidate_files:
            print_ok("  Всё уже показано. Нового нет.")
            return

    print_dim("  Этап 2: параллельный поиск (10 потоков)...")

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        fut_to_fpath = {executor.submit(search_file, fp): fp for fp in candidate_files}
        done = 0
        for future in concurrent.futures.as_completed(fut_to_fpath):
            done += 1
            sys.stdout.write(f"\r  Обработано: {done}/{len(candidate_files)} | Найдено: {len(all_matches)}        ")
            sys.stdout.flush()
            try:
                matches = future.result()
                if matches:
                    with found_lock:
                        all_matches.extend(matches)
            except Exception:
                pass

    print()
    all_matches = all_matches[:page_size * 5]  # не больше 5 страниц

    # Показываем первую страницу
    page = 0
    total_pages = (len(all_matches) + page_size - 1) // page_size
    while page < total_pages:
        start = page * page_size
        end = min(start + page_size, len(all_matches))
        print(f"\n  {Fore.CYAN}Страница {page+1}/{total_pages} ({start+1}-{end} из {len(all_matches)}):{Style.RESET_ALL}")
        for i in range(start, end):
            fname, line = all_matches[i]
            parts = line.split(";")
            display = " | ".join(p.strip() for p in parts if p.strip())[:200]
            print_found(f"  [{i+1}] {fname}: {display}")

        page += 1
        if page < total_pages:
            more = input_prompt("  Ещё страницу? (Enter = да, n = нет): ").strip().lower()
            if more == "n":
                break

    if not all_matches:
        print_err(f"  Ничего не найдено по запросу '{query}'")
    else:
        print_ok(f"  Найдено: {len(all_matches)} совпадений")
        # Сохраняем историю (имена файлов, где нашли)
        shown_files = list(set(m[0] for m in all_matches))
        search_history[q_key] = shown_files
        try:
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            with open(history_file, "w", encoding="utf-8") as fh:
                json.dump(search_history, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass


async def mode_ip_lookup(config: Dict[str, Any]) -> None:
    """Режим 6: IP геолокация."""
    print_header("\n  ===== IP ГЕОЛОКАЦИЯ =====\n")
    ip = input_prompt("  Введите IP-адрес: ").strip()
    if not ip:
        print_err("  IP не указан.")
        return
    print_info(f"  Поиск {ip}...")
    result = await network_tools.lookup_ip(ip)
    print()
    if result.get("found"):
        print(network_tools.format_ip_result(result))
    else:
        print_err("  IP не найден (невалидный или нет ответа от API)")

async def mode_mac_lookup(config: Dict[str, Any]) -> None:
    """Режим 7: MAC адрес — производитель."""
    print_header("\n  ===== MAC АДРЕС — ПРОИЗВОДИТЕЛЬ =====\n")
    mac = input_prompt("  Введите MAC-адрес (xx:xx:xx:xx:xx:xx): ").strip()
    if not mac:
        print_err("  MAC не указан.")
        return
    print_info(f"  Поиск {mac}...")
    result = await network_tools.lookup_mac(mac)
    if result.get("found"):
        print_found(f"  Производитель: {result['vendor']}")
    else:
        print_err(f"  Производитель не найден (или неверный MAC)")

async def mode_instagram_id(config: Dict[str, Any]) -> None:
    """Режим 8: Instagram username → ID."""
    print_header("\n  ===== INSTAGRAM USERNAME → ID =====\n")
    username = input_prompt("  Введите Instagram username (без @): ").strip().lstrip('@')
    if not username:
        print_err("  Username не указан.")
        return
    print_info(f"  Поиск {username}...")
    result = await network_tools.lookup_instagram_id(username)
    if result.get("found"):
        print_found(f"  Instagram ID: {result['id']}")
    else:
        print_err(f"  ID не найден (username не существует или ошибка)")


async def mode_deep_tg_search(config: Dict[str, Any]) -> None:
    """Режим 11: Deep Search — ВСЕ методы поиска номера по TG username."""
    print_header("\n  ===== DEEP SEARCH — ВСЕ МЕТОДЫ =====\n")
    username = input_prompt("  Введите TG username (@ или без @): ").strip().lstrip('@')
    if not username:
        print_err("  Username не указан.")
        return
    print_info(f"  Цель: @{username}\n")

    tg_client = TelegramLookupClient(config)
    if not tg_client.has_credentials():
        print_error("  [!] Нет api_id/api_hash в config.json!")
        return
    print_info("  Подключение к Telegram...")
    connected = await tg_client.connect()
    if not connected or not tg_client._ready:
        print_err("  Не удалось подключиться к Telegram")
        return
    print_ok("  Подключено!")

    all_found_phones = []
    all_info = {}

    # ── 1. Данные аккаунта (Telegram API) ──
    print_header("\n  [1/7] Данные аккаунта (Telegram API)")
    tg_api_data = await lookup_tg_username(tg_client._client, username)
    if tg_api_data.get("found"):
        name = f"{tg_api_data.get('first_name','')} {tg_api_data.get('last_name','')}".strip()
        print_found(f"  Имя: {name}" if name else "  Имя: (не указано)")
        print_info(f"  ID: {tg_api_data.get('user_id')}")
        if tg_api_data.get("bio"):
            print_info(f"  Bio: {tg_api_data['bio'][:200]}")
        if tg_api_data.get("phone"):
            print_found(f"  Номер: {tg_api_data['phone']}  {CONFIRMED}")
            all_found_phones.append({"phone": tg_api_data["phone"], "source": "Telegram API (открытый)", "confidence": "ПОДТВЕРЖДЕНО"})
        else:
            print_warn("  Номер: скрыт")
    else:
        print_err(f"  Аккаунт не найден: {tg_api_data.get('error','')}")

    # ── 2. Поиск username в диалогах ──
    print_header("\n  [2/7] Поиск username в диалогах")
    try:
        found_in_dialogs = []
        async for dialog in tg_client._client.iter_dialogs():
            try:
                async for msg in tg_client._client.iter_messages(dialog.id, limit=50, search=f"@{username}"):
                    if msg and msg.text:
                        preview = msg.text.strip()[:120].replace('\n', ' ')
                        found_in_dialogs.append({"chat": dialog.name or str(dialog.id), "preview": preview})
                        break
            except Exception:
                continue
        if found_in_dialogs:
            print_found(f"  Найден в {len(found_in_dialogs)} диалогах:")
            for d in found_in_dialogs[:5]:
                print(f"    {Fore.GREEN}+{Style.RESET_ALL} {d['chat']}: \"{d['preview'][:80]}\"")
        else:
            print_dim("  Не найден в диалогах")
    except Exception as exc:
        print_dim(f"  Ошибка: {str(exc)[:40]}")

    # ── 3. Боты — SangMata + DSFD ──
    print_header("\n  [3/7] Боты (SangMata + DSFD)")
    bot_probe = await probe_username_via_bots(tg_client._client, username)
    sangmata = bot_probe.get("sangmata")

    if sangmata and sangmata.phones_found:
        for ph in sangmata.phones_found:
            if ph not in [x["phone"] for x in all_found_phones]:
                all_found_phones.append({"phone": ph, "source": "SangMata", "confidence": "ВОЗМОЖНО"})
        print_found(f"  SangMata: {len(sangmata.phones_found)} номеров")
    else:
        print_dim("  SangMata: номеров не найдено")

    for br in bot_probe["bot_results"]:
        for p in br.get("phones", []):
            if p not in [x["phone"] for x in all_found_phones]:
                all_found_phones.append({"phone": p, "source": br["bot"], "confidence": "НЕ ПРОВЕРЕНО"})

    # ── 4. GetFullUserRequest — реестр + bio ──
    print_header("\n  [4/7] GetFullUserRequest (реестр + bio)")
    try:
        from telethon.tl.functions.users import GetFullUserRequest
        result = await tg_client._client(GetFullUserRequest(tg_api_data.get("user_id", username)))
        if result:
            if hasattr(result, 'full_user') and result.full_user:
                about = getattr(result.full_user, 'about', '') or ''
                if about:
                    print_info(f"  Bio/About: {about[:200]}")
                    phones_in_about = re.findall(r'\+?\d{10,15}', about)
                    for ph in phones_in_about:
                        if ph not in [x["phone"] for x in all_found_phones]:
                            all_found_phones.append({"phone": ph, "source": "Bio/About", "confidence": "ВОЗМОЖНО"})
                            print_found(f"  Номер в bio: {ph}")
            if hasattr(result, 'users') and result.users:
                user = result.users[0] if isinstance(result.users, list) else result.users
                dc_id = getattr(user, 'dc_id', None)
                if dc_id:
                    print_info(f"  Data Center: {dc_id}")
                if getattr(user, 'phone', None):
                    ph = user.phone
                    if ph not in [x["phone"] for x in all_found_phones]:
                        all_found_phones.append({"phone": ph, "source": "FullUser Registry", "confidence": "ПОДТВЕРЖДЕНО"})
                        print_found(f"  Номер из реестра: {ph}")
    except Exception as exc:
        print_dim(f"  Ошибка: {str(exc)[:80]}")

    # ── 5. Прямой Telethon API (tg_search.py) ──
    print_header("\n  [5/7] Telethon API (tg_search модуль)")
    try:
        from tg_search import TelegramOSINTSearcher
        searcher = TelegramOSINTSearcher(str(CONFIG_PATH))
        result = await searcher.search_by_username(username, methods=["direct", "contacts_sync", "registry", "mutual", "carrier"], use_cache=False)
        if result.phone and result.phone not in [x["phone"] for x in all_found_phones]:
            conf = "ПОДТВЕРЖДЕНО" if result.phone_confirmed else "ВОЗМОЖНО"
            all_found_phones.append({"phone": result.phone, "source": f"Telethon Direct ({result.phone_source})", "confidence": conf})
            print_found(f"  Найден номер: {result.phone} (источник: {result.phone_source})")
        elif result.phone:
            print_dim(f"  Номер {result.phone} уже найден ранее")
        else:
            print_dim(f"  Telethon API: номер не найден ({result.error or 'приватность'})")
        await searcher.close()
    except ImportError:
        print_dim("  tg_search.py не найден — пропускаем")
    except Exception as exc:
        print_dim(f"  Ошибка: {str(exc)[:40]}")

    # ── 6. Contacts Sync (4 прохода) ──
    print_header("\n  [6/7] Contacts Sync Trick (4 прохода)")
    if tg_api_data.get("user_id"):
        try:
            from telethon.tl.functions.contacts import ImportContactsRequest, DeleteContactsRequest
            from telethon.tl.types import InputPhoneContact
            user_id = tg_api_data["user_id"]
            names_to_try = [
                ("A", "B"), ("C", "D"), (username[:8], "TG"), (username[:5], username[:5])
            ]
            found_sync = False
            for i, (fn, ln) in enumerate(names_to_try):
                try:
                    contact = InputPhoneContact(client_id=user_id, phone="+1234567890", first_name=fn, last_name=ln)
                    res = await tg_client._client(ImportContactsRequest(contacts=[contact]))
                    await asyncio.sleep(10)
                    if res.users:
                        for u in res.users:
                            if u.id == user_id and getattr(u, 'phone', None):
                                ph = u.phone
                                if ph not in [x["phone"] for x in all_found_phones]:
                                    all_found_phones.append({"phone": ph, "source": f"Contacts Sync (проход {i+1})", "confidence": "ПОДТВЕРЖДЕНО"})
                                    print_found(f"  Номер найден (проход {i+1}): {ph}")
                                    found_sync = True
                except Exception:
                    continue

            # Удаляем импортированные контакты
            try:
                sync_contacts = await tg_client._client.get_contacts()
                if sync_contacts:
                    to_del = [c for c in sync_contacts if c.id == user_id]
                    if to_del:
                        await tg_client._client(DeleteContactsRequest(id=to_del))
            except Exception:
                pass

            if not found_sync:
                print_dim("  Contacts sync не раскрыл номер (Privacy → Nobody)")
        except Exception as exc:
            print_dim(f"  Ошибка: {str(exc)[:40]}")
    else:
        print_dim("  Нет user_id для contacts sync")

    # ── 7. Глубокий пробив найденных номеров ──
    if all_found_phones:
        print_header(f"\n  [7/7] Пробив найденных номеров ({len(all_found_phones)} шт.)")
        for fi, fp in enumerate(all_found_phones):
            phone_rec = parse_phone(fp["phone"])
            if phone_rec.valid:
                print_info(f"\n  Номер {fi+1}: {fp['phone']} ({fp['source']}) [{fp['confidence']}]")
                http = AsyncHTTP(config)
                try:
                    pb_data = await check_phone_web_sources(http, phone_rec)
                    for pb in pb_data.get("phonebooks", []):
                        if pb.get("found"):
                            names = pb.get("names", [])
                            if names:
                                print_found(f"  Имена: {', '.join(names[:3])}")
                except Exception:
                    pass
                finally:
                    try:
                        await http.close()
                    except Exception:
                        pass

    # ═══ ФИНАЛ ═══
    print()
    print(f"{Fore.MAGENTA}{Style.BRIGHT}{'=' * 60}{Style.RESET_ALL}")
    print(f"{Fore.MAGENTA}{Style.BRIGHT}  ИТОГ: @{username}{Style.RESET_ALL}")
    print(f"{Fore.MAGENTA}{Style.BRIGHT}{'=' * 60}{Style.RESET_ALL}")

    if all_found_phones:
        print(f"\n  {Fore.CYAN}Найденные номера:{Style.RESET_ALL}")
        for i, ph in enumerate(all_found_phones):
            tag = CONFIRMED if ph["confidence"] == "ПОДТВЕРЖДЕНО" else POSSIBLE if ph["confidence"] == "ВОЗМОЖНО" else UNVERIFIED
            print(f"  {Fore.GREEN}[{i+1}]{Style.RESET_ALL} {ph['phone']}  {tag}  ({ph['source']})")
    else:
        print(f"\n  {Fore.YELLOW}Номер не найден ни одним методом.{Style.RESET_ALL}")
        print_dim("  Владелец скрыл номер (Privacy → Nobody)")
        print_dim("  Номер никогда не был публичным в истории SangMata")
        print_dim("  Попробуйте режим 9 (поиск по локальным базам) если известен номер")

    await tg_client.disconnect()
    print()

    # Сохранение
    try:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        report_file = RESULTS_DIR / f"deep_{username}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with open(report_file, "w", encoding="utf-8") as f:
            json.dump({
                "target": username,
                "tg_api": tg_api_data,
                "phones": all_found_phones,
                "bot_results": bot_probe.get("bot_results", []),
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }, f, ensure_ascii=False, indent=2)
        print_ok(f"  Отчёт: {report_file}")
    except Exception:
        pass


async def mode_db_downloader(config: Dict[str, Any]) -> None:
    """Режим 10: Поиск и скачивание баз данных Украины 2023+."""
    print_header("\n  ===== DB DOWNLOADER — БАЗЫ УКРАИНЫ 2023+ =====\n")
    print_info(f"  Каталог сохранения: {DB_DIR}\n")
    await db_downloader.run(config)


async def interactive_menu(config: Dict[str, Any]) -> None:
    """Главное меню."""
    while True:
        print_banner()
        print_menu()
        choice = input_prompt("  Выберите действие: ").strip()

        if choice == "0":
            print_info("\n  Выход...")
            break
        elif choice == "1":
            await mode_tg_username_search(config)
        elif choice == "2":
            await mode_phone_lookup(config)
        elif choice == "3":
            await mode_leak_search(config)
        elif choice == "4":
            mode_config(config)
        elif choice == "5":
            await mode_username_scan(config)
        elif choice == "6":
            await mode_ip_lookup(config)
        elif choice == "7":
            await mode_mac_lookup(config)
        elif choice == "8":
            await mode_instagram_id(config)
        elif choice == "9":
            await mode_local_db_search(config)
        elif choice == "10":
            await mode_db_downloader(config)
        elif choice == "11":
            await mode_deep_tg_search(config)
        else:
            print_err("  Некорректный выбор. Выберите 0-11.")

        print()
        input(f"{Fore.LIGHTBLACK_EX}  Нажмите Enter для продолжения...{Style.RESET_ALL}")


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════════
def main():
    colorama_init(autoreset=True)
    print()

    try:
        config = load_config()
    except Exception as exc:
        print_err(f"  Ошибка загрузки конфигурации: {exc}")
        config = dict(DEFAULT_CONFIG)

    try:
        asyncio.run(interactive_menu(config))
    except KeyboardInterrupt:
        print_info("\n  Прервано.")
    except Exception as exc:
        print_error(f"\n  Критическая ошибка: {exc}")
        traceback.print_exc()


if __name__ == "__main__":
    main()
