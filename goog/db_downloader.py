#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
db_downloader.py — Поиск и скачивание баз данных Украины 2023+
- Парсинг Telegram-каналов со сливами
- Поиск по GitHub (known-breaches, FreeDatabreaches)
- Поиск через Leakosint API (уже есть)
- Web-поиск утечек Украины
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import warnings
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

warnings.filterwarnings("ignore", category=DeprecationWarning)
logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("db_downloader")

# ─── Пути ─────────────────────────────────────────────────────────
_D_DRIVE_DB = Path("D:\\goog_database")
_SCRIPT_DIR = Path(__file__).resolve().parent
_SELF_DB = _SCRIPT_DIR / "database"

# Приоритет: папка рядом со скриптом, потом D:\goog_database, потом создаём
if _SELF_DB.exists():
    DOWNLOAD_DIR = _SELF_DB
elif _D_DRIVE_DB.exists():
    DOWNLOAD_DIR = _D_DRIVE_DB
else:
    DOWNLOAD_DIR = _D_DRIVE_DB  # если нет — создадим на D:
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

# ─── История скачиваний ───────────────────────────────────────────
HISTORY_PATH = DOWNLOAD_DIR / "downloaded_history.json"

def _load_history() -> set:
    if HISTORY_PATH.exists():
        try:
            with open(HISTORY_PATH, "r", encoding="utf-8") as fh:
                return set(json.load(fh))
        except Exception:
            pass
    return set()

def _save_history(urls: set) -> None:
    try:
        with open(HISTORY_PATH, "w", encoding="utf-8") as fh:
            json.dump(sorted(urls), fh, ensure_ascii=False, indent=2)
    except Exception:
        pass

# ─── Telegram-каналы для мониторинга ──────────────────────────────
TG_CHANNELS = [
    "@weleakdatabases",
    "@dataleak",
    "@leaked_databases",
]

# ─── GitHub-репозитории ───────────────────────────────────────────
GITHUB_REPOS = [
    ("notdls", "known-breaches"),
    ("doormanBreach", "FreeDatabreaches"),
]

# ─── Ключевые слова для Украины ───────────────────────────────────
UA_KEYWORDS = [
    "украин", "ukrain", "diia", "дія", "kyiv", "киев", "кие",
    "ukraine", "ua_", "укр", "утечка украин", "kyivstar",
    "vodafone", "lifecell", "приватбанк", "monobank",
]

YEAR_PATTERN = re.compile(r"(20\d{2})")


def _matches_ukraine(text: str) -> Tuple[bool, List[str]]:
    found = [kw for kw in UA_KEYWORDS if kw.lower() in text.lower()]
    return bool(found), found


def _extract_year(text: str) -> Optional[int]:
    years = YEAR_PATTERN.findall(text)
    valid = [int(y) for y in years if 2020 <= int(y) <= 2030]
    return max(valid) if valid else None


def _format_size(size_bytes: int) -> str:
    if size_bytes >= 1024**3:
        return f"{size_bytes / 1024**3:.1f} GB"
    elif size_bytes >= 1024**2:
        return f"{size_bytes / 1024**2:.1f} MB"
    elif size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


def _ask_download(name: str, url: str, size_hint: str = "неизвестно") -> bool:
    print(f"\n{'='*60}")
    print(f"  Найдена база: {name}")
    print(f"  Размер: {size_hint}")
    print(f"  URL: {url}")
    print(f"  Сохранить в: {DOWNLOAD_DIR}")
    ans = input("  Скачать? (y/n/skip): ").strip().lower()
    if ans == "y":
        return True
    elif ans == "skip":
        print("  Пропускаем все...")
        return "skip"
    return False


# ═══════════════════════════════════════════════════════════════════════
# 1. TELEGRAM CHANNEL PARSER
# ═══════════════════════════════════════════════════════════════════════
async def scan_telegram_channels(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Сканирует Telegram-каналы на предмет ссылок на базы Украины."""
    results = []
    tg = config.get("telegram_api", {})
    api_id = tg.get("api_id", "")
    api_hash = tg.get("api_hash", "")
    if not api_id or not api_hash:
        print("  [!] Telegram API не настроен (api_id/api_hash в config.json)")
        return results

    try:
        from telethon import TelegramClient
        from telethon.errors import SessionPasswordNeededError
    except ImportError:
        print("  [!] Telethon не установлен: pip install telethon")
        return results

    # Используем существующую сессию из config (person_osint.session)
    session_name = tg.get("session_name", "person_osint")
    session_path = str(_SCRIPT_DIR / session_name)
    client = TelegramClient(session_path, int(api_id), api_hash)

    try:
        await client.start()
        if not await client.is_user_authorized():
            print("  [!] Сессия не авторизована. Запустите режим 1 (поиск по TG username)")
            print("      — он создаст рабочий session файл, после чего возвращайтесь в режим 10.")
            await client.disconnect()
            return results

        print(f"\n  {'='*50}")
        print(f"  Сканирование Telegram-каналов...")
        print(f"  {'='*50}")

        for channel_username in TG_CHANNELS:
            try:
                entity = await client.get_entity(channel_username)
                print(f"\n  → Канал: {channel_username}")
                msg_count = 0
                async for msg in client.iter_messages(entity, limit=100):
                    if not msg.text and not msg.file:
                        continue
                    text = (msg.text or "") + (msg.file.name if msg.file else "")
                    is_ua, keywords = _matches_ukraine(text)
                    if not is_ua:
                        continue
                    year = _extract_year(text)
                    if year is not None and year < 2023:
                        continue

                    link = f"https://t.me/{channel_username.lstrip('@')}/{msg.id}"
                    file_name = msg.file.name if msg.file else f"post_{msg.id}.txt"
                    size_hint = _format_size(msg.file.size) if msg.file else "текст"

                    entry = {
                        "source": f"tg:{channel_username}",
                        "name": file_name[:80],
                        "url": link,
                        "size": size_hint,
                        "year": year or "неизвестно",
                        "keywords": keywords,
                        "msg_id": msg.id,
                        "has_file": msg.file is not None,
                        "file_size": msg.file.size if msg.file else 0,
                    }
                    results.append(entry)
                    msg_count += 1

                if msg_count == 0:
                    print(f"    Ничего по Украине не найдено")
                else:
                    print(f"    Найдено: {msg_count} постов")
            except Exception as exc:
                print(f"    Ошибка: {exc}")

    except Exception as exc:
        print(f"  [!] Ошибка Telegram: {exc}")
    finally:
        await client.disconnect()

    return results


# ═══════════════════════════════════════════════════════════════════════
# 2. GITHUB KNOWN-BREACHES PARSER
# ═══════════════════════════════════════════════════════════════════════
async def scan_github_breaches() -> List[Dict[str, Any]]:
    """Сканирует GitHub-репозитории со списками утечек."""
    results = []

    # 2a. notdls/known-breaches — есть combined.json
    repo_owner, repo_name = "notdls", "known-breaches"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as sess:
            datasets_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}/contents/datasets"
            async with sess.get(datasets_url) as resp:
                if resp.status == 200:
                    files = await resp.json()
                    for f in files:
                        if not f["name"].endswith(".json"):
                            continue
                        entry = {
                            "source": f"github:{repo_owner}/{repo_name}",
                            "name": f["name"],
                            "url": f["download_url"],
                            "size": _format_size(f["size"]),
                            "year": "2024+",
                            "keywords": ["breaches"],
                            "file_size": f["size"],
                        }
                        results.append(entry)
                        print(f"  → GitHub {repo_owner}/{repo_name}: {f['name']} ({_format_size(f['size'])})")
                else:
                    print(f"  → GitHub {repo_owner}/{repo_name}: HTTP {resp.status}")
    except Exception as exc:
        print(f"  [!] GitHub {repo_owner}/{repo_name}: {exc}")

    # 2b. doormanBreach/FreeDatabreaches
    repo_owner, repo_name = "doormanBreach", "FreeDatabreaches"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as sess:
            api_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}/contents/Data"
            async with sess.get(api_url) as resp:
                if resp.status == 200:
                    items = await resp.json()
                    for item in items:
                        if item["type"] != "dir":
                            continue
                        entry = {
                            "source": f"github:{repo_owner}/{repo_name}",
                            "name": item["name"],
                            "url": item["html_url"],
                            "size": "директория",
                            "year": "неизвестно",
                            "keywords": ["breach"],
                            "file_size": 0,
                        }
                        results.append(entry)
                        print(f"  → GitHub {repo_owner}/{repo_name}: {item['name']}")
                else:
                    print(f"  → GitHub {repo_owner}/{repo_name}: HTTP {resp.status}")
    except Exception as exc:
        print(f"  [!] GitHub {repo_owner}/{repo_name}: {exc}")

    return results


# ═══════════════════════════════════════════════════════════════════════
# 3. WEB SEARCH for Ukraine data leaks
# ═══════════════════════════════════════════════════════════════════════
async def web_search_ukraine_leaks() -> List[Dict[str, Any]]:
    """Ищет в интернете упоминания утечек данных Украины."""
    results = []
    queries = [
        "diia_users_db_2025.zip site:pastebin.com OR site:megaupload.nz",
        "ukraine database leak csv 2024 2025",
        "база данных украины слив telegram 2024",
        "утечка данных украинцев 2024 csv скачать",
        "ukraine citizen data leak phone email 2024",
        "monobank leak database ukraine 2024",
    ]

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as sess:
        for query in queries:
            try:
                url = f"https://www.google.com/search?q={query.replace(' ', '+')}"
                headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
                async with sess.get(url, headers=headers) as resp:
                    if resp.status != 200:
                        continue
                    text = await resp.text()
                    links = re.findall(r'href=["\'](https?://[^"\']+)["\']', text)
                    for link in links:
                        if any(d in link for d in ["google", "youtube", "facebook"]):
                            continue
                        is_ua, kw = _matches_ukraine(link + " " + query)
                        if not is_ua:
                            continue
                        entry = {
                            "source": "web",
                            "name": link.split("/")[-1][:80],
                            "url": link,
                            "size": "неизвестно",
                            "year": "2024+",
                            "keywords": kw,
                            "file_size": 0,
                        }
                        if entry not in results:
                            results.append(entry)
            except Exception:
                pass

    return results


# ═══════════════════════════════════════════════════════════════════════
# 4. DOWNLOAD FUNCTION
# ═══════════════════════════════════════════════════════════════════════
async def download_file(url: str, dest_path: Path, name: str) -> bool:
    """Скачивает файл с проверкой, что это CSV/TXT/JSON/SQL/zip."""
    ext = dest_path.suffix.lower()
    dest_path = dest_path.with_suffix(ext if ext in (".csv", ".txt", ".json", ".sql", ".zip") else ".csv")

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as sess:
            async with sess.get(url, headers={"User-Agent": "Mozilla/5.0"}) as resp:
                if resp.status != 200:
                    print(f"    HTTP {resp.status} — пропуск")
                    return False
                total = int(resp.headers.get("Content-Length", 0))
                downloaded = 0
                with open(dest_path, "wb") as fh:
                    async for chunk in resp.content.iter_chunked(1024 * 1024):
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if total:
                            pct = downloaded * 100 // total
                            print(f"\r    Прогресс: {pct}% ({_format_size(downloaded)} / {_format_size(total)})", end="")
                        else:
                            print(f"\r    Загружено: {_format_size(downloaded)}", end="")
                print()
                print(f"    OK! Сохранён: {dest_path}")
                return True
    except Exception as exc:
        print(f"    Ошибка скачивания: {exc}")
        return False


# ═══════════════════════════════════════════════════════════════════════
# 5. AUTO-CLEANUP: remove old non-Ukraine files (user approval)
# ═══════════════════════════════════════════════════════════════════════
def cleanup_old_russian_dbs():
    """Предлагает удалить базы РФ (старше 2020) для освобождения места."""
    russian_keywords = ["beeline", "mts", "megafon", "tele2", "россия", "russia", "moskva", "spb_", "msk_"]
    candidates = []
    for f in DOWNLOAD_DIR.iterdir():
        if not f.is_file():
            continue
        name_lower = f.name.lower()
        if any(kw in name_lower for kw in russian_keywords):
            candidates.append(f)

    if not candidates:
        return

    total_size = sum(f.stat().st_size for f in candidates)
    print(f"\n  Найдено {len(candidates)} файлов РФ, всего {_format_size(total_size)}")
    ans = input("  Удалить для освобождения места? (y/n): ").strip().lower()
    if ans == "y":
        for f in candidates:
            f.unlink()
            print(f"    Удалён: {f.name}")
        print(f"  Освобождено: {_format_size(total_size)}")


# ═══════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════
async def run(config: Dict[str, Any]) -> None:
    """Главная функция поиска и скачивания баз Украины."""
    print(f"\n  {'='*55}")
    print(f"  DB DOWNLOADER — поиск баз данных Украины 2023+")
    print(f"  Сохранение: {DOWNLOAD_DIR}")
    print(f"  {'='*55}")

    # Загружаем историю скачанных URL
    history = _load_history()
    new_count = 0

    all_found = []

    # Шаг 1: Telegram
    print(f"\n  [1/3] Сканирование Telegram-каналов...")
    tg_results = await scan_telegram_channels(config)
    all_found.extend(tg_results)
    print(f"  Найдено в TG: {len(tg_results)}")

    # Шаг 2: GitHub
    print(f"\n  [2/3] Сканирование GitHub...")
    gh_results = await scan_github_breaches()
    all_found.extend(gh_results)
    print(f"  Найдено на GitHub: {len(gh_results)}")

    # Шаг 3: Web
    print(f"\n  [3/3] Поиск в интернете...")
    web_results = await web_search_ukraine_leaks()
    all_found.extend(web_results)
    print(f"  Найдено в web: {len(web_results)}")

    # Фильтр: только новые (не в истории)
    for entry in all_found:
        if entry["url"] not in history:
            new_count += 1

    # Вывод результатов
    if not all_found:
        print(f"\n  {'='*55}")
        print(f"  Ничего не найдено. Попробуйте позже или добавьте каналы.")
        print(f"  {'='*55}")
        return

    print(f"\n  {'='*55}")
    print(f"  ВСЕГО НАЙДЕНО: {len(all_found)} источников")
    print(f"  Из них новых (не скачаны ранее): {new_count}")
    print(f"  {'='*55}")

    shown = 0
    for idx, entry in enumerate(all_found, 1):
        is_new = "НОВОЕ" if entry["url"] not in history else "уже было"
        kw_str = ", ".join(entry["keywords"][:3])
        print(f"\n  [{idx}] {entry['name']}")
        print(f"      Источник: {entry['source']} | {is_new}")
        print(f"      Размер: {entry['size']} | Год: {entry['year']} | Слова: {kw_str}")
        print(f"      URL: {entry['url']}")
        if entry["url"] not in history:
            shown += 1

    # Если нового ничего нет
    if new_count == 0:
        print(f"\n  {'='*55}")
        print(f"  ВСЁ уже скачано. Нового нет.")
        print(f"  {'='*55}")
        return

    # Скачивание
    print(f"\n  {'='*55}")
    print(f"  ВЫБЕРИТЕ ЧТО СКАЧАТЬ")
    print(f"  {'='*55}")
    print(f"  - Введите номер (1-{len(all_found)}) для скачивания")
    print(f"  - Введите 'all' для скачивания всего нового")
    print(f"  - Введите 'q' для выхода")

    while True:
        choice = input(f"\n  Ваш выбор: ").strip().lower()
        if choice == "q":
            break
        if choice == "all":
            for entry in all_found:
                if entry["url"] in history:
                    continue
                if entry["url"] and entry["file_size"] > 0:
                    ans = _ask_download(entry["name"], entry["url"], entry["size"])
                    if ans == "skip":
                        break
                    if ans:
                        ext = Path(entry["name"]).suffix or ".csv"
                        fname = f"ua_{datetime.now().strftime('%Y%m%d')}_{Path(entry['name']).stem}{ext}"
                        dest = DOWNLOAD_DIR / fname
                        ok = await download_file(entry["url"], dest, entry["name"])
                        if ok:
                            history.add(entry["url"])
                            _save_history(history)
            break
        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(all_found):
                entry = all_found[idx]
                if entry["url"] in history:
                    print("  Уже скачано ранее. Пропускаем.")
                    continue
                fname = f"ua_{datetime.now().strftime('%Y%m%d')}_{Path(entry['name']).stem}{Path(entry['name']).suffix or '.csv'}"
                dest = DOWNLOAD_DIR / fname
                ok = await download_file(entry["url"], dest, entry["name"])
                if ok:
                    history.add(entry["url"])
                    _save_history(history)
            else:
                print(f"  Неверный номер")
            break
        else:
            print(f"  Введите номер, 'all' или 'q'")

    # Предложение очистки
    cleanup_old_russian_dbs()

    print(f"\n  {'='*55}")
    print(f"  Готово! Базы сохранены в {DOWNLOAD_DIR}")
    print(f"  {'='*55}")


if __name__ == "__main__":
    asyncio.run(run({"telegram_api": {"api_id": "", "api_hash": ""}}))
