#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
setup_check.py - Проверка зависимостей и конфигурации

Запустите этот скрипт чтобы проверить что всё готово к работе.
"""

import sys
import json
from pathlib import Path

def check_python_version():
    """Проверка версии Python."""
    print("\n[1] Проверка версии Python...")
    version = sys.version_info
    min_version = (3, 7)

    if version >= min_version:
        print(f"    ✓ Python {version.major}.{version.minor}.{version.micro}")
        return True
    else:
        print(f"    ✗ Требуется Python {min_version[0]}.{min_version[1]}+, используется {version.major}.{version.minor}")
        return False

def check_telethon():
    """Проверка Telethon."""
    print("\n[2] Проверка Telethon...")
    try:
        import telethon
        print(f"    ✓ Telethon установлен (версия {telethon.__version__})")
        return True
    except ImportError:
        print("    ✗ Telethon не установлен")
        print("    → Установите: pip install Telethon>=1.34.0")
        return False

def check_config():
    """Проверка конфигурации."""
    print("\n[3] Проверка config.json...")
    config_path = Path("config.json")

    if not config_path.exists():
        print("    ✗ config.json не найден")
        print("    → Создайте config.json с вашими API ключами")
        return False

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        # Проверяем основные поля
        api_id = config.get("telegram_api", {}).get("api_id")
        api_hash = config.get("telegram_api", {}).get("api_hash")

        if not api_id or not api_hash:
            print("    ✗ config.json найден, но отсутствуют api_id и/или api_hash")
            print("    → Получите их на https://my.telegram.org (API development tools)")
            print("    → Добавьте в config.json:")
            print('       "telegram_api": {"api_id": "YOUR_ID", "api_hash": "YOUR_HASH"}')
            return False

        print(f"    ✓ config.json OK")
        print(f"      - API ID: {api_id}")
        print(f"      - API Hash: {api_hash[:10]}...")
        print(f"      - Session name: {config.get('telegram_api', {}).get('session_name', 'person_osint')}")
        return True

    except json.JSONDecodeError as e:
        print(f"    ✗ config.json содержит ошибку JSON: {e}")
        return False
    except Exception as e:
        print(f"    ✗ Ошибка чтения config.json: {e}")
        return False

def check_files():
    """Проверка наличия основных файлов."""
    print("\n[4] Проверка файлов проекта...")

    required_files = {
        "tg_search.py": "Основной модуль",
        "example_tg_integration.py": "Примеры интеграции",
        "TG_SEARCH_DOCUMENTATION.md": "Документация",
        "README_TG_SEARCH.md": "Quick start",
        "QUICK_REFERENCE.md": "Шпаргалка",
    }

    all_ok = True
    for filename, description in required_files.items():
        path = Path(filename)
        if path.exists():
            size_kb = path.stat().st_size / 1024
            print(f"    ✓ {filename} ({size_kb:.1f} KB) - {description}")
        else:
            print(f"    ✗ {filename} не найден - {description}")
            all_ok = False

    return all_ok

def check_directories():
    """Проверка директорий."""
    print("\n[5] Проверка директорий...")

    directories = {
        "sessions": "для сохранения Telegram сессий",
        "results": "для сохранения результатов поиска",
    }

    for dirname, description in directories.items():
        path = Path(dirname)
        if path.exists():
            print(f"    ✓ {dirname}/ - {description}")
        else:
            print(f"    ! {dirname}/ - {description} (будет создана автоматически)")

def test_import():
    """Попытка импортировать tg_search."""
    print("\n[6] Тестирование импорта модуля...")
    try:
        import tg_search
        print("    ✓ tg_search успешно импортирован")

        # Проверяем основные классы
        from tg_search import (
            TelegramSearchClient,
            TelegramOSINTSearcher,
            SearchResult,
            TelegramUserInfo,
            search_phone_by_username,
            batch_search_phone,
        )
        print("    ✓ Все основные классы и функции доступны")
        return True

    except ImportError as e:
        print(f"    ✗ Ошибка импорта: {e}")
        return False
    except Exception as e:
        print(f"    ✗ Ошибка: {e}")
        return False

def main():
    """Главная функция проверки."""
    print("\n" + "=" * 70)
    print("ПРОВЕРКА КОНФИГУРАЦИИ TG_SEARCH")
    print("=" * 70)

    results = {
        "Python": check_python_version(),
        "Telethon": check_telethon(),
        "Config": check_config(),
        "Files": check_files(),
        "Directories": check_directories(),
        "Import": test_import(),
    }

    # Итоги
    print("\n" + "=" * 70)
    print("ИТОГОВАЯ ПРОВЕРКА:")
    print("=" * 70)

    for name, status in results.items():
        status_str = "✓ OK" if status else "✗ ОШИБКА"
        print(f"  {status_str}: {name}")

    all_ok = all(results.values())

    print("\n" + "=" * 70)

    if all_ok:
        print("✓ ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ! Система готова к работе.\n")
        print("НАЧНИТЕ РАБОТУ:")
        print("  1. Прочитайте README_TG_SEARCH.md (quick start)")
        print("  2. Запустите: python tg_search.py testusername")
        print("  3. Или примеры: python example_tg_integration.py")
        print("\nДЛЯ ПОМОЩИ:")
        print("  - QUICK_REFERENCE.md - шпаргалка")
        print("  - TG_SEARCH_DOCUMENTATION.md - полная документация")
        print("  - ADVANCED_TG_CONFIG.md - расширенная конфигурация")
        return 0
    else:
        print("✗ НАЙДЕНЫ ПРОБЛЕМЫ. Исправьте их перед использованием.\n")
        failed = [name for name, status in results.items() if not status]
        print(f"Ошибки в: {', '.join(failed)}")
        return 1

if __name__ == "__main__":
    sys.exit(main())
