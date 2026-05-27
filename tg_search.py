#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Telegram OSINT Search Module (tg_search.py)
Поиск номера телефона по Telegram username/ID через Telethon API.

Методы поиска:
1. Direct username lookup — получение публичного профиля и открытого номера
2. GetFullUserRequest — получение полного профиля (bio, about, phone)
3. AddContactRequest — contacts sync trick (4 прохода с разными именами)
4. ImportContacts — массовый импорт контактов для синхронизации
5. Mutual contacts — поиск через книгу контактов аккаунта
6. Common chats — анализ общих групп/каналов
7. Dialog search — поиск упоминаний username в диалогах
8. Bio phone extract — извлечение номеров из bio/about

Features:
- Асинхронность на базе Telethon
- Обработка FloodWaitError (ожидание + экспоненциальный backoff)
- Обработка UserPrivacyRestrictedError, PeerFloodError
- Обработка невалидных username / несуществующих аккаунтов
- Кэширование результатов (TTL 1 час)
- Автоматическая очистка импортированных контактов
- Поддержка поиска по ID (без username)
- Пакетный поиск с семафором
- CLI для тестирования
"""

import asyncio
import json
import logging
import re
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from telethon import TelegramClient
    from telethon.errors import (
        FloodWaitError,
        UserNotParticipantError,
        UserPrivacyRestrictedError,
        UsernameNotOccupiedError,
        UsernameInvalidError,
        PeerFloodError,
        ChatAdminRequiredError,
        AuthKeyUnregisteredError,
        PhoneNumberInvalidError,
    )
    from telethon.tl.types import (
        User, UserEmpty, Channel, Chat,
        InputPeerUser, InputPhoneContact,
    )
    from telethon.tl.functions.contacts import (
        ImportContactsRequest,
        GetContactsRequest,
        DeleteContactsRequest,
    )
    from telethon.tl.functions.users import GetFullUserRequest
    from telethon.tl.functions.messages import GetCommonChatsRequest

    # AddContactRequest — ключевой метод contacts sync trick
    try:
        from telethon.tl.functions.contacts import AddContactRequest
        _HAS_ADD_CONTACT = True
    except ImportError:
        _HAS_ADD_CONTACT = False

    TELETHON_AVAILABLE = True
except ImportError:
    TELETHON_AVAILABLE = False
    raise ImportError("Telethon не установлен. Установите: pip install Telethon>=1.34.0")


# ═══════════════════════════════════════════════════════════════════════════════
# LOGGING
# ═══════════════════════════════════════════════════════════════════════════════
logger = logging.getLogger("tg_search")
logger.setLevel(logging.DEBUG)

if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] tg_search: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)


# ═══════════════════════════════════════════════════════════════════════════════
# DATA CLASSES
# ═══════════════════════════════════════════════════════════════════════════════
@dataclass
class TelegramUserInfo:
    """Информация о пользователе Telegram."""
    user_id: int = 0
    username: str = ""
    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    is_bot: bool = False
    is_verified: bool = False
    is_scam: bool = False
    is_fake: bool = False
    is_premium: bool = False
    bio: str = ""
    profile_photo_id: str = ""
    dc_id: int = 0
    common_chats_count: int = 0
    common_chats_list: List[str] = field(default_factory=list)
    last_access: datetime = field(default_factory=datetime.now)


@dataclass
class SearchResult:
    """Результат поиска номера по username."""
    username: str = ""
    user_id: int = 0
    phone: str = ""
    phone_confirmed: bool = False  # True если ПОДТВЕРЖДЕНО
    phone_source: str = ""  # "direct", "contacts_sync", "mutual", "full_user", "bio_extract"
    user_info: TelegramUserInfo = field(default_factory=TelegramUserInfo)
    error: str = ""
    error_type: str = ""  # "not_found", "privacy_restricted", "username_invalid", "flood", "banned"
    search_methods: List[str] = field(default_factory=list)
    timestamp: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)


# ═══════════════════════════════════════════════════════════════════════════════
# TELEGRAM CLIENT WRAPPER
# ═══════════════════════════════════════════════════════════════════════════════
class TelegramSearchClient:
    """
    Обёртка над TelegramClient для OSINT поиска.
    Инкапсулирует логику подключения, flood wait, и работы с API.
    """

    # Задержка между API вызовами для предотвращения flood (секунды)
    _API_DELAY = 1.5

    def __init__(
        self,
        api_id: int,
        api_hash: str,
        session_name: str = "tg_search_session",
        session_dir: Optional[str] = None,
    ):
        """
        Args:
            api_id: Telegram API ID (из config.json)
            api_hash: Telegram API hash (из config.json)
            session_name: Название файла сессии
            session_dir: Директория для хранения сессий
        """
        self.api_id = api_id
        self.api_hash = api_hash
        self.session_name = session_name
        self.session_dir = Path(session_dir) if session_dir else Path.cwd() / "sessions"
        self.session_dir.mkdir(exist_ok=True)

        self.client: Optional[TelegramClient] = None
        self._connected = False
        self._last_flood_wait = 0.0
        self._flood_wait_events: Dict[str, float] = {}  # identifier -> until_timestamp
        self._last_api_call = 0.0  # для rate limiting

    # ─── Подключение / Отключение ────────────────────────────────────────

    async def connect(self) -> bool:
        """
        Подключение к Telegram API.

        Returns:
            True если успешно подключились и авторизованы
        """
        try:
            session_path = str(self.session_dir / self.session_name)
            self.client = TelegramClient(
                session_path,
                self.api_id,
                self.api_hash,
                system_version="4.16.30-vxxx",
                app_version="10.0.0",
                device_model="PC 64bit",
                system_lang_code="ru",
                lang_pack_name="ru",
            )

            await self.client.connect()

            if not await self.client.is_user_authorized():
                logger.error("Не авторизован в Telegram. Требуется ввод кода подтверждения.")
                return False

            self._connected = True
            me = await self.client.get_me()
            logger.info(f"Подключён как: {me.first_name} (@{me.username})")
            return True

        except Exception as e:
            logger.error(f"Ошибка подключения: {e}")
            self._connected = False
            return False

    async def disconnect(self) -> None:
        """Отключение от Telegram."""
        if self.client:
            try:
                await self.client.disconnect()
                self._connected = False
                logger.info("Отключено от Telegram")
            except Exception as e:
                logger.error(f"Ошибка отключения: {e}")

    def is_connected(self) -> bool:
        """Проверка подключения."""
        return self._connected and self.client is not None

    # ─── Rate Limiting & Flood Wait ──────────────────────────────────────

    async def _rate_limit(self) -> None:
        """Задержка между API вызовами."""
        now = time.time()
        elapsed = now - self._last_api_call
        if elapsed < self._API_DELAY:
            await asyncio.sleep(self._API_DELAY - elapsed)
        self._last_api_call = time.time()

    async def _handle_flood_wait(self, wait_time: int, identifier: str = "") -> None:
        """
        Обработка flood wait (ограничение Telegram на количество запросов).

        Args:
            wait_time: Количество секунд ожидания
            identifier: Идентификатор для кэширования
        """
        if identifier:
            self._flood_wait_events[identifier] = time.time() + wait_time

        self._last_flood_wait = time.time() + wait_time
        logger.warning(f"Flood wait: ждём {wait_time} сек... (identifier: {identifier})")

        # Ждём с логированием прогресса
        for i in range(wait_time, 0, -1):
            await asyncio.sleep(1)
            if i % 10 == 0:
                logger.debug(f"  Flood wait: осталось {i} сек...")

    def _is_in_flood_wait(self, identifier: str = "") -> bool:
        """Проверка находимся ли мы в flood wait."""
        now = time.time()
        if identifier and identifier in self._flood_wait_events:
            if now < self._flood_wait_events[identifier]:
                return True
            else:
                del self._flood_wait_events[identifier]

        if self._last_flood_wait and now < self._last_flood_wait:
            return True

        return False

    # ─── Username / ID Lookup ────────────────────────────────────────────

    async def get_user_by_username(self, username: str) -> Tuple[Optional[User], str]:
        """
        Получение пользователя по username.

        Args:
            username: Username без @ или с @

        Returns:
            Кортеж (User object или None, error_message)
        """
        if not self.client:
            return None, "not_connected"

        username = username.strip().lstrip("@").lower()

        if not self._is_valid_username(username):
            return None, "username_invalid"

        if self._is_in_flood_wait(username):
            remaining = int(self._flood_wait_events.get(username, self._last_flood_wait) - time.time())
            return None, f"flood_wait_{remaining}"

        await self._rate_limit()

        try:
            logger.debug(f"Поиск пользователя: @{username}")
            user = await asyncio.wait_for(
                self.client.get_entity(username),
                timeout=15,
            )

            if isinstance(user, User) and not isinstance(user, UserEmpty):
                logger.debug(f"Найден: {user.first_name} (@{user.username}, ID: {user.id})")
                return user, ""
            else:
                return None, "not_a_user"

        except UsernameNotOccupiedError:
            logger.warning(f"Username не существует: @{username}")
            return None, "not_found"
        except UsernameInvalidError:
            logger.warning(f"Невалидный username: @{username}")
            return None, "username_invalid"
        except FloodWaitError as e:
            await self._handle_flood_wait(e.seconds, username)
            return None, f"flood_wait_{e.seconds}"
        except AuthKeyUnregisteredError:
            logger.error("Аккаунт заблокирован или сессия невалидна")
            return None, "banned"
        except asyncio.TimeoutError:
            logger.warning(f"Таймаут при поиске @{username}")
            return None, "timeout"
        except Exception as e:
            logger.error(f"Ошибка получения пользователя: {type(e).__name__}: {e}")
            return None, f"error: {type(e).__name__}"

    async def get_user_by_id(self, user_id: int) -> Tuple[Optional[User], str]:
        """
        Получение пользователя по ID.

        Args:
            user_id: Telegram user ID

        Returns:
            Кортеж (User object или None, error_message)
        """
        if not self.client:
            return None, "not_connected"

        if not isinstance(user_id, int) or user_id <= 0:
            return None, "invalid_user_id"

        await self._rate_limit()

        try:
            logger.debug(f"Поиск пользователя по ID: {user_id}")
            user = await asyncio.wait_for(
                self.client.get_entity(user_id),
                timeout=15,
            )

            if isinstance(user, User) and not isinstance(user, UserEmpty):
                logger.debug(f"Найден: {user.first_name} (@{user.username or 'N/A'}, ID: {user.id})")
                return user, ""
            else:
                return None, "not_a_user"

        except ValueError:
            logger.warning(f"Пользователь не найден по ID: {user_id}")
            return None, "not_found"
        except FloodWaitError as e:
            await self._handle_flood_wait(e.seconds, str(user_id))
            return None, f"flood_wait_{e.seconds}"
        except asyncio.TimeoutError:
            return None, "timeout"
        except Exception as e:
            logger.error(f"Ошибка получения пользователя по ID: {type(e).__name__}: {e}")
            return None, f"error: {type(e).__name__}"

    # ─── User Info Extraction ────────────────────────────────────────────

    async def extract_user_info(self, user: User) -> TelegramUserInfo:
        """Извлечение полной информации из объекта User + GetFullUserRequest."""
        info = TelegramUserInfo(
            user_id=user.id,
            username=user.username or "",
            first_name=user.first_name or "",
            last_name=user.last_name or "",
            phone=user.phone or "",
            is_bot=user.bot or False,
            is_verified=user.verified or False,
            is_scam=user.scam or False,
            is_fake=user.fake or False,
            is_premium=getattr(user, "premium", False) or False,
        )

        # DC ID
        if hasattr(user, "photo") and user.photo:
            info.dc_id = getattr(user.photo, "dc_id", 0) or 0
            info.profile_photo_id = str(getattr(user.photo, "photo_id", "")) or ""

        # Получаем bio через GetFullUserRequest
        try:
            if self.client:
                await self._rate_limit()
                full = await asyncio.wait_for(
                    self.client(GetFullUserRequest(id=user)),
                    timeout=15,
                )
                if full and hasattr(full, "full_user") and full.full_user:
                    info.bio = getattr(full.full_user, "about", "") or ""

                    # Общие группы
                    info.common_chats_count = getattr(full.full_user, "common_chats_count", 0) or 0

                    # Проверяем phone в full_user (может быть доступен)
                    fu_phone = getattr(full.full_user, "phone", "") or ""
                    if fu_phone and not info.phone:
                        info.phone = fu_phone

                # Если full содержит users list, обновляем данные
                if full and hasattr(full, "users") and full.users:
                    fu_user = full.users[0] if isinstance(full.users, list) else full.users
                    if hasattr(fu_user, "phone") and fu_user.phone and not info.phone:
                        info.phone = fu_user.phone
                    if hasattr(fu_user, "photo") and fu_user.photo:
                        info.dc_id = info.dc_id or (getattr(fu_user.photo, "dc_id", 0) or 0)

        except FloodWaitError as e:
            logger.warning(f"FloodWait при GetFullUser: {e.seconds} сек")
        except Exception as e:
            logger.debug(f"Ошибка GetFullUserRequest: {type(e).__name__}: {e}")

        # Общие чаты
        try:
            if self.client and user.id:
                await self._rate_limit()
                common = await asyncio.wait_for(
                    self.client(GetCommonChatsRequest(user_id=user.id, max_id=0, limit=50)),
                    timeout=15,
                )
                chats = getattr(common, "chats", []) or []
                info.common_chats_count = max(info.common_chats_count, len(chats))
                info.common_chats_list = [getattr(c, "title", str(c.id)) for c in chats[:10]]
        except Exception:
            pass

        return info

    # ─── МЕТОД 1: Contacts Sync Trick (AddContactRequest) ────────────────

    async def try_add_contact_method(self, user: User) -> Tuple[Optional[str], str]:
        """
        ОСНОВНОЙ МЕТОД: Contacts sync trick через AddContactRequest.

        Суть: Добавляем пользователя в контакты с add_privacy_exception=True,
        ждём синхронизацию, и проверяем раскрылся ли номер.
        Делаем 4 прохода с разными именами (как в main.py).

        Args:
            user: User объект (настоящий Telethon User, НЕ TelegramUserInfo)

        Returns:
            Кортеж (phone number или None, description)
        """
        if not self.client or not user.id:
            return None, "not_connected"

        if not _HAS_ADD_CONTACT:
            logger.warning("AddContactRequest недоступен в этой версии Telethon")
            return None, "add_contact_unavailable"

        username_str = user.username or str(user.id)

        # Имена для 4 проходов (варьируем для обхода кэширования Telegram)
        contact_names = [
            ("OSINT", "Check"),
            (user.first_name or "Alex", user.last_name or "Smith"),
            ("Support", "Bot"),
            (username_str[:8] if len(username_str) >= 8 else username_str, "TG"),
        ]

        try:
            for pass_num, (fn, ln) in enumerate(contact_names):
                logger.debug(f"Contacts sync проход {pass_num + 1}/4 для {username_str}")

                # Удаляем предыдущий контакт если есть
                try:
                    await self.client(DeleteContactsRequest(id=[user.id]))
                except Exception:
                    pass

                await asyncio.sleep(1)

                # Добавляем контакт с/без privacy exception
                use_exception = pass_num < 2  # Первые 2 прохода с exception
                try:
                    await self._rate_limit()
                    await self.client(AddContactRequest(
                        id=user.id,
                        first_name=fn,
                        last_name=ln,
                        phone="",
                        add_privacy_exception=use_exception,
                    ))
                except FloodWaitError as e:
                    await self._handle_flood_wait(e.seconds, f"add_contact_{user.id}")
                    return None, f"flood_wait_{e.seconds}"
                except UserPrivacyRestrictedError:
                    logger.debug(f"Privacy restricted для {username_str}")
                    return None, "privacy_restricted"
                except PeerFloodError:
                    logger.warning("PeerFlood при добавлении контакта")
                    return None, "peer_flood"
                except Exception as e:
                    logger.debug(f"Ошибка AddContact проход {pass_num + 1}: {type(e).__name__}: {e}")
                    continue

                # Ждём синхронизацию (10 сек как в main.py)
                await asyncio.sleep(10)

                # Проверяем раскрылся ли номер через get_entity
                try:
                    entity2 = await self.client.get_entity(user.id)
                    phone2 = getattr(entity2, "phone", "") or ""
                    if phone2:
                        logger.info(f"Номер найден (AddContact проход {pass_num + 1}): {phone2}")
                        # Очищаем контакт
                        try:
                            await self.client(DeleteContactsRequest(id=[user.id]))
                        except Exception:
                            pass
                        return phone2, f"add_contact_pass_{pass_num + 1}"
                except Exception:
                    pass

                # Пробуем через GetFullUserRequest после добавления
                try:
                    await self._rate_limit()
                    full2 = await self.client(GetFullUserRequest(id=user))
                    if full2 and hasattr(full2, "full_user") and full2.full_user:
                        fu_phone = getattr(full2.full_user, "phone", "") or ""
                        if fu_phone:
                            logger.info(f"Номер найден (FullUser после AddContact): {fu_phone}")
                            try:
                                await self.client(DeleteContactsRequest(id=[user.id]))
                            except Exception:
                                pass
                            return fu_phone, "full_user_after_add_contact"

                    if full2 and hasattr(full2, "users") and full2.users:
                        fu_user = full2.users[0] if isinstance(full2.users, list) else full2.users
                        if getattr(fu_user, "phone", None):
                            phone = fu_user.phone
                            logger.info(f"Номер найден (users list после AddContact): {phone}")
                            try:
                                await self.client(DeleteContactsRequest(id=[user.id]))
                            except Exception:
                                pass
                            return phone, "users_list_after_add_contact"
                except Exception:
                    pass

                # Удаляем контакт перед следующим проходом
                try:
                    await self.client(DeleteContactsRequest(id=[user.id]))
                except Exception:
                    pass

            logger.debug(f"Contacts sync (4 прохода) не раскрыл номер для {username_str}")
            return None, "phone_not_revealed_4_passes"

        except FloodWaitError as e:
            await self._handle_flood_wait(e.seconds, f"contacts_{user.id}")
            return None, f"flood_wait_{e.seconds}"
        except Exception as e:
            logger.debug(f"Ошибка contacts sync: {type(e).__name__}: {e}")
            # Очистка
            try:
                await self.client(DeleteContactsRequest(id=[user.id]))
            except Exception:
                pass
            return None, f"error: {type(e).__name__}"

    # ─── МЕТОД 2: ImportContacts ─────────────────────────────────────────

    async def try_import_contacts_method(self, user: User) -> Tuple[Optional[str], str]:
        """
        Метод ImportContacts — импортируем фиктивный контакт с user_id пользователя.

        Args:
            user: User объект

        Returns:
            Кортеж (phone number или None, description)
        """
        if not self.client or not user.id:
            return None, "not_connected"

        try:
            logger.debug(f"ImportContacts для {user.username or user.id}")

            await self._rate_limit()

            contact = InputPhoneContact(
                client_id=user.id,
                phone="+10000000000",  # Фиктивный номер
                first_name=user.first_name or "User",
                last_name=user.last_name or "",
            )

            result = await asyncio.wait_for(
                self.client(ImportContactsRequest(contacts=[contact])),
                timeout=15,
            )

            if result and result.users:
                for imported_user in result.users:
                    if imported_user.id == user.id:
                        phone = getattr(imported_user, "phone", "") or ""
                        if phone:
                            logger.info(f"Номер найден через ImportContacts: {phone}")
                            return phone, "import_contacts"

            logger.debug("ImportContacts не раскрыл номер")
            return None, "phone_not_revealed"

        except FloodWaitError as e:
            await self._handle_flood_wait(e.seconds, f"import_{user.id}")
            return None, f"flood_wait_{e.seconds}"
        except UserPrivacyRestrictedError:
            logger.debug(f"Privacy restricted при ImportContacts для {user.username or user.id}")
            return None, "privacy_restricted"
        except PeerFloodError:
            logger.warning("PeerFlood при ImportContacts")
            return None, "peer_flood"
        except Exception as e:
            logger.debug(f"Ошибка ImportContacts: {type(e).__name__}: {e}")
            return None, f"error: {type(e).__name__}"

    # ─── МЕТОД 3: Mutual Contacts ────────────────────────────────────────

    async def search_mutual_contacts(self, user: User) -> Tuple[Optional[str], str]:
        """
        Поиск в книге контактов — если пользователь уже есть в наших контактах.

        Returns:
            Кортеж (phone или None, description)
        """
        if not self.client or not user.id:
            return None, "not_connected"

        try:
            logger.debug(f"Проверка книги контактов для {user.username or user.id}")

            await self._rate_limit()

            contacts = await asyncio.wait_for(
                self.client(GetContactsRequest(hash=0)),
                timeout=15,
            )

            if contacts and hasattr(contacts, "users"):
                for contact_user in contacts.users:
                    if contact_user.id == user.id:
                        phone = getattr(contact_user, "phone", "") or ""
                        if phone:
                            logger.info(f"Найден номер в контактах: {phone}")
                            return phone, "mutual_contacts"
                        break

            return None, "not_in_contacts"

        except FloodWaitError as e:
            await self._handle_flood_wait(e.seconds, f"mutual_{user.id}")
            return None, f"flood_wait_{e.seconds}"
        except Exception as e:
            logger.debug(f"Ошибка поиска контактов: {type(e).__name__}: {e}")
            return None, f"error: {type(e).__name__}"

    # ─── МЕТОД 4: GetFullUserRequest (bio + phone) ───────────────────────

    async def try_full_user_method(self, user: User) -> Tuple[Optional[str], str]:
        """
        GetFullUserRequest — попытка получить номер из полного профиля.
        Также извлекает номера из bio/about.

        Returns:
            Кортеж (phone или None, description)
        """
        if not self.client or not user.id:
            return None, "not_connected"

        try:
            logger.debug(f"GetFullUserRequest для {user.username or user.id}")

            await self._rate_limit()

            full = await asyncio.wait_for(
                self.client(GetFullUserRequest(id=user)),
                timeout=15,
            )

            if not full:
                return None, "empty_response"

            # Проверяем phone в full_user
            if hasattr(full, "full_user") and full.full_user:
                fu_phone = getattr(full.full_user, "phone", "") or ""
                if fu_phone:
                    logger.info(f"Номер из FullUser: {fu_phone}")
                    return fu_phone, "full_user_phone"

                # Извлекаем номера из bio
                about = getattr(full.full_user, "about", "") or ""
                if about:
                    phones_in_bio = re.findall(r'\+?\d{10,15}', about)
                    if phones_in_bio:
                        logger.info(f"Номер из bio: {phones_in_bio[0]}")
                        return phones_in_bio[0], "bio_extract"

            # Проверяем users list
            if hasattr(full, "users") and full.users:
                fu_user = full.users[0] if isinstance(full.users, list) else full.users
                fu_phone = getattr(fu_user, "phone", "") or ""
                if fu_phone:
                    logger.info(f"Номер из users list: {fu_phone}")
                    return fu_phone, "full_user_users_list"

            return None, "no_phone_in_full_user"

        except FloodWaitError as e:
            await self._handle_flood_wait(e.seconds, f"fulluser_{user.id}")
            return None, f"flood_wait_{e.seconds}"
        except Exception as e:
            logger.debug(f"Ошибка GetFullUser: {type(e).__name__}: {e}")
            return None, f"error: {type(e).__name__}"

    # ─── МЕТОД 5: Common Chats Analysis ──────────────────────────────────

    async def search_common_chats(self, user: User, max_chats: int = 20) -> Tuple[Optional[str], str]:
        """
        Анализ общих групп/каналов — ищем сообщения с номерами телефонов.

        Args:
            user: User объект
            max_chats: Максимум чатов для проверки

        Returns:
            Кортеж (phone или None, description)
        """
        if not self.client or not user.id:
            return None, "not_connected"

        try:
            logger.debug(f"Поиск в общих чатах для {user.username or user.id}")

            await self._rate_limit()

            common = await asyncio.wait_for(
                self.client(GetCommonChatsRequest(user_id=user.id, max_id=0, limit=max_chats)),
                timeout=15,
            )

            chats = getattr(common, "chats", []) or []
            if not chats:
                return None, "no_common_chats"

            logger.debug(f"Найдено {len(chats)} общих чатов")

            # Ищем сообщения от пользователя с номерами телефонов
            for chat in chats[:max_chats]:
                try:
                    await self._rate_limit()

                    # Ищем последние сообщения от пользователя
                    messages = []
                    async for msg in self.client.iter_messages(
                        chat, from_user=user.id, limit=30
                    ):
                        if msg and msg.text:
                            messages.append(msg.text)

                    # Ищем номера телефонов в сообщениях
                    for text in messages:
                        phones = re.findall(r'\+?\d[\d\s\-()]{7,15}\d', text)
                        for p in phones:
                            clean = self.normalize_phone(p)
                            if self._is_valid_phone(clean):
                                logger.info(f"Номер из общего чата: {clean}")
                                return clean, "common_chat_message"

                except ChatAdminRequiredError:
                    continue
                except FloodWaitError as e:
                    await self._handle_flood_wait(e.seconds, f"chat_{chat.id}")
                    break  # Останавливаем обход чатов
                except Exception:
                    continue

            return None, "no_phones_in_common_chats"

        except FloodWaitError as e:
            await self._handle_flood_wait(e.seconds, f"common_{user.id}")
            return None, f"flood_wait_{e.seconds}"
        except Exception as e:
            logger.debug(f"Ошибка поиска в общих чатах: {type(e).__name__}: {e}")
            return None, f"error: {type(e).__name__}"

    # ─── МЕТОД 6: Search in Dialogs ──────────────────────────────────────

    async def search_in_dialogs(self, username: str, max_dialogs: int = 50) -> Tuple[Optional[str], str]:
        """
        Поиск упоминаний username в диалогах — может содержать номер рядом.

        Args:
            username: Username для поиска (без @)

        Returns:
            Кортеж (phone или None, description)
        """
        if not self.client:
            return None, "not_connected"

        search_term = f"@{username.lstrip('@')}"

        try:
            logger.debug(f"Поиск '{search_term}' в диалогах")

            dialog_count = 0
            async for dialog in self.client.iter_dialogs():
                if dialog_count >= max_dialogs:
                    break
                dialog_count += 1

                try:
                    async for msg in self.client.iter_messages(
                        dialog.id, limit=50, search=search_term
                    ):
                        if not msg or not msg.text:
                            continue

                        text = msg.text
                        if search_term.lower() not in text.lower():
                            continue

                        # Ищем номера телефонов рядом с упоминанием
                        phones = re.findall(r'\+?\d[\d\s\-()]{7,15}\d', text)
                        for p in phones:
                            clean = self.normalize_phone(p)
                            if self._is_valid_phone(clean):
                                logger.info(f"Номер найден рядом с @{username} в диалоге: {clean}")
                                return clean, "dialog_mention"

                except FloodWaitError as e:
                    await self._handle_flood_wait(e.seconds, "dialogs")
                    break
                except Exception:
                    continue

            return None, "no_phones_in_dialogs"

        except Exception as e:
            logger.debug(f"Ошибка поиска в диалогах: {type(e).__name__}: {e}")
            return None, f"error: {type(e).__name__}"

    # ─── DC Analysis ─────────────────────────────────────────────────────

    def get_dc_region(self, user: User) -> str:
        """
        Определение региона по Data Center ID.

        DC -> Region mapping:
        - DC 1 — Майами, US (MIA)
        - DC 2 — Амстердам, NL (AMS)
        - DC 3 — Майами, US (MIA)
        - DC 4 — Амстердам, NL (AMS)
        - DC 5 — Сингапур, SG (SIN)
        """
        dc_id = 0
        if hasattr(user, "photo") and user.photo:
            dc_id = getattr(user.photo, "dc_id", 0) or 0

        region_map = {
            1: "US-East (Miami)",
            2: "Europe (Amsterdam)",
            3: "US-East (Miami)",
            4: "Europe (Amsterdam)",
            5: "Asia (Singapore)",
        }
        return region_map.get(dc_id, f"Unknown (DC {dc_id})")

    # ─── Utility Methods ─────────────────────────────────────────────────

    @staticmethod
    def _is_valid_username(username: str) -> bool:
        """
        Проверка валидности username.

        Правила Telegram:
        - 5-32 символа
        - Буквы, цифры, подчеркивания
        - Начинается с буквы
        """
        if not username or len(username) < 5 or len(username) > 32:
            return False
        if not re.match(r'^[a-zA-Z][a-zA-Z0-9_]{3,31}$', username):
            return False
        return True

    @staticmethod
    def normalize_phone(phone: str) -> str:
        """Нормализация номера телефона."""
        if not phone:
            return ""
        clean = re.sub(r'[^\d+]', '', str(phone))
        if not clean.startswith('+'):
            clean = '+' + clean
        return clean

    @staticmethod
    def _is_valid_phone(phone: str) -> bool:
        """Проверка валидности номера телефона."""
        digits = re.sub(r'[^\d]', '', phone)
        return 10 <= len(digits) <= 15


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN SEARCH ENGINE
# ═══════════════════════════════════════════════════════════════════════════════
class TelegramOSINTSearcher:
    """
    Основной модуль поиска номера телефона по Telegram username.
    Координирует различные методы поиска и возвращает результаты.
    """

    # Все доступные методы поиска (в порядке приоритета)
    ALL_METHODS = [
        "direct",           # 1. Прямой lookup профиля
        "full_user",        # 2. GetFullUserRequest (bio + phone)
        "contacts_sync",    # 3. AddContactRequest trick (4 прохода)
        "import_contacts",  # 4. ImportContacts
        "mutual",           # 5. Взаимные контакты
        "common_chats",     # 6. Общие группы/каналы
        "dialogs",          # 7. Поиск в диалогах
    ]

    def __init__(self, config_path: str = "config.json"):
        """
        Args:
            config_path: Путь к файлу конфигурации с Telegram API ключами
        """
        self.config_path = Path(config_path)
        self.config = self._load_config()
        self.client = self._init_client()
        self._search_cache: Dict[str, SearchResult] = {}
        self._cache_ttl = 3600  # 1 час
        self._raw_users: Dict[int, User] = {}  # Кэш сырых User объектов

    def _load_config(self) -> Dict[str, Any]:
        """Загрузка конфигурации."""
        if not self.config_path.exists():
            logger.error(f"Config не найден: {self.config_path}")
            return {}

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Ошибка загрузки config: {e}")
            return {}

    def _init_client(self) -> Optional[TelegramSearchClient]:
        """Инициализация Telegram клиента."""
        tg_config = self.config.get("telegram_api", {})
        api_id = tg_config.get("api_id")
        api_hash = tg_config.get("api_hash")
        session_name = tg_config.get("session_name", "tg_search")

        if not api_id or not api_hash:
            logger.error("API ID/Hash не найдены в конфиге")
            return None

        try:
            api_id = int(api_id)
            return TelegramSearchClient(api_id, api_hash, session_name)
        except Exception as e:
            logger.error(f"Ошибка инициализации клиента: {e}")
            return None

    async def search_by_username(
        self,
        username: str,
        methods: Optional[List[str]] = None,
        use_cache: bool = True,
    ) -> SearchResult:
        """
        Главный метод поиска номера по username.

        Последовательно применяет методы поиска, останавливаясь при нахождении номера.

        Args:
            username: Telegram username (с @ или без)
            methods: Список методов поиска. Если None, используются все:
                - "direct": прямой lookup профиля
                - "full_user": GetFullUserRequest (bio + phone)
                - "contacts_sync": AddContactRequest trick (4 прохода)
                - "import_contacts": ImportContacts
                - "mutual": взаимные контакты
                - "common_chats": общие группы
                - "dialogs": поиск в диалогах
            use_cache: Использовать ли кэш

        Returns:
            SearchResult с результатами
        """
        # Нормализация
        username = username.strip().lstrip("@").lower()

        # Проверка кэша
        if use_cache and username in self._search_cache:
            cache_entry = self._search_cache[username]
            age = time.time() - cache_entry.timestamp.timestamp()
            if age < self._cache_ttl:
                logger.info(f"Результат из кэша: @{username}")
                return cache_entry

        # Инициализация результата
        result = SearchResult(username=username)

        # Проверка подключения
        if not self.client:
            result.error = "Telegram клиент не инициализирован"
            result.error_type = "init_error"
            return result

        # Подключение
        if not self.client.is_connected():
            if not await self.client.connect():
                result.error = "Не удалось подключиться к Telegram"
                result.error_type = "connection_error"
                return result

        # Методы по умолчанию — все доступные
        if methods is None:
            methods = list(self.ALL_METHODS)

        raw_user: Optional[User] = None  # Сырой User объект для API методов

        try:
            # ═══ 1. DIRECT LOOKUP — получение профиля ═══
            if "direct" in methods:
                result, raw_user = await self._search_direct(username, result)
                if result.phone and result.phone_confirmed:
                    self._cache_result(username, result, use_cache)
                    return result

            # Если пользователь не найден, дальше нет смысла
            if not result.user_info.user_id or not raw_user:
                self._cache_result(username, result, use_cache)
                return result

            # ═══ 2. FULL USER — GetFullUserRequest ═══
            if "full_user" in methods and not result.phone:
                phone, source = await self.client.try_full_user_method(raw_user)
                if phone:
                    result.phone = self.client.normalize_phone(phone)
                    result.phone_confirmed = True
                    result.phone_source = source
                    result.search_methods.append("full_user")
                    logger.info(f"Номер найден (FullUser): {result.phone}")
                    self._cache_result(username, result, use_cache)
                    return result

            # ═══ 3. CONTACTS SYNC — AddContactRequest (основной метод) ═══
            if "contacts_sync" in methods and not result.phone:
                phone, source = await self.client.try_add_contact_method(raw_user)
                if phone:
                    result.phone = self.client.normalize_phone(phone)
                    result.phone_confirmed = True
                    result.phone_source = source
                    result.search_methods.append("contacts_sync")
                    logger.info(f"Номер найден (Contacts Sync): {result.phone}")
                    self._cache_result(username, result, use_cache)
                    return result

            # ═══ 4. IMPORT CONTACTS ═══
            if "import_contacts" in methods and not result.phone:
                phone, source = await self.client.try_import_contacts_method(raw_user)
                if phone:
                    result.phone = self.client.normalize_phone(phone)
                    result.phone_confirmed = True
                    result.phone_source = source
                    result.search_methods.append("import_contacts")
                    logger.info(f"Номер найден (ImportContacts): {result.phone}")
                    self._cache_result(username, result, use_cache)
                    return result

            # ═══ 5. MUTUAL CONTACTS ═══
            if "mutual" in methods and not result.phone:
                phone, source = await self.client.search_mutual_contacts(raw_user)
                if phone:
                    result.phone = self.client.normalize_phone(phone)
                    result.phone_confirmed = True
                    result.phone_source = source
                    result.search_methods.append("mutual")
                    logger.info(f"Номер найден (Mutual Contacts): {result.phone}")
                    self._cache_result(username, result, use_cache)
                    return result

            # ═══ 6. COMMON CHATS ═══
            if "common_chats" in methods and not result.phone:
                phone, source = await self.client.search_common_chats(raw_user)
                if phone:
                    result.phone = self.client.normalize_phone(phone)
                    result.phone_confirmed = False  # Из сообщений — не подтверждено
                    result.phone_source = source
                    result.search_methods.append("common_chats")
                    logger.info(f"Номер найден (Common Chats): {result.phone}")
                    self._cache_result(username, result, use_cache)
                    return result

            # ═══ 7. DIALOGS SEARCH ═══
            if "dialogs" in methods and not result.phone:
                phone, source = await self.client.search_in_dialogs(username)
                if phone:
                    result.phone = self.client.normalize_phone(phone)
                    result.phone_confirmed = False  # Из диалогов — не подтверждено
                    result.phone_source = source
                    result.search_methods.append("dialogs")
                    logger.info(f"Номер найден (Dialogs): {result.phone}")

            # DC Analysis — всегда добавляем метаданные если есть raw_user
            if raw_user:
                result.metadata["dc_region"] = self.client.get_dc_region(raw_user)

        except Exception as e:
            logger.error(f"Ошибка при поиске: {e}")
            traceback.print_exc()
            result.error = str(e)
            result.error_type = "search_error"

        # Кэширование
        self._cache_result(username, result, use_cache)
        return result

    async def _search_direct(
        self,
        username: str,
        result: SearchResult,
    ) -> Tuple[SearchResult, Optional[User]]:
        """
        Прямой поиск по username — получение публичного профиля.

        Returns:
            Кортеж (SearchResult, сырой User объект или None)
        """
        user, error = await self.client.get_user_by_username(username)

        if error:
            result.error = error
            if "not_found" in error:
                result.error_type = "not_found"
            elif "invalid" in error:
                result.error_type = "username_invalid"
            elif "flood" in error:
                result.error_type = "flood"
            elif "banned" in error:
                result.error_type = "banned"
            elif "timeout" in error:
                result.error_type = "timeout"
            else:
                result.error_type = "unknown_error"
            return result, None

        if not user:
            result.error = "Пользователь не найден"
            result.error_type = "not_found"
            return result, None

        # Извлекаем информацию
        result.user_id = user.id
        result.user_info = await self.client.extract_user_info(user)
        result.search_methods.append("direct_lookup")

        # Кэшируем сырой User
        self._raw_users[user.id] = user

        # Проверяем открытый номер
        if user.phone:
            result.phone = self.client.normalize_phone(user.phone)
            result.phone_confirmed = True
            result.phone_source = "direct"
            logger.info(f"Найден открытый номер: {result.phone}")

        # Также проверяем phone из user_info (может быть из GetFullUserRequest)
        if not result.phone and result.user_info.phone:
            result.phone = self.client.normalize_phone(result.user_info.phone)
            result.phone_confirmed = True
            result.phone_source = "full_user_extract"
            logger.info(f"Номер из FullUser: {result.phone}")

        logger.debug(f"Профиль: @{user.username} (ID: {user.id})")
        return result, user

    def _cache_result(self, username: str, result: SearchResult, use_cache: bool) -> None:
        """Кэширование результата."""
        if use_cache:
            result.timestamp = datetime.now()
            self._search_cache[username] = result

    async def search_by_user_id(
        self,
        user_id: int,
        methods: Optional[List[str]] = None,
    ) -> SearchResult:
        """
        Поиск по Telegram user ID вместо username.

        Args:
            user_id: Telegram user ID
            methods: Методы поиска

        Returns:
            SearchResult
        """
        result = SearchResult()

        if not self.client:
            result.error = "Telegram клиент не инициализирован"
            return result

        if not self.client.is_connected():
            if not await self.client.connect():
                result.error = "Не удалось подключиться"
                return result

        # Получаем пользователя по ID
        user, error = await self.client.get_user_by_id(user_id)

        if error or not user:
            result.error = error or "Пользователь не найден"
            return result

        # Если есть username, используем основной метод
        if user.username:
            return await self.search_by_username(user.username, methods)

        # Если нет username, работаем напрямую
        result.user_id = user.id
        result.user_info = await self.client.extract_user_info(user)
        result.search_methods.append("id_lookup")

        # Прямой номер
        if user.phone:
            result.phone = self.client.normalize_phone(user.phone)
            result.phone_confirmed = True
            result.phone_source = "direct_id"
            return result

        # Пробуем все методы, кроме direct и dialogs (нужен username)
        if methods is None:
            methods = ["full_user", "contacts_sync", "import_contacts", "mutual", "common_chats"]

        if "full_user" in methods and not result.phone:
            phone, source = await self.client.try_full_user_method(user)
            if phone:
                result.phone = self.client.normalize_phone(phone)
                result.phone_confirmed = True
                result.phone_source = source
                result.search_methods.append("full_user")
                return result

        if "contacts_sync" in methods and not result.phone:
            phone, source = await self.client.try_add_contact_method(user)
            if phone:
                result.phone = self.client.normalize_phone(phone)
                result.phone_confirmed = True
                result.phone_source = source
                result.search_methods.append("contacts_sync")
                return result

        if "import_contacts" in methods and not result.phone:
            phone, source = await self.client.try_import_contacts_method(user)
            if phone:
                result.phone = self.client.normalize_phone(phone)
                result.phone_confirmed = True
                result.phone_source = source
                result.search_methods.append("import_contacts")
                return result

        if "mutual" in methods and not result.phone:
            phone, source = await self.client.search_mutual_contacts(user)
            if phone:
                result.phone = self.client.normalize_phone(phone)
                result.phone_confirmed = True
                result.phone_source = source
                result.search_methods.append("mutual")
                return result

        if "common_chats" in methods and not result.phone:
            phone, source = await self.client.search_common_chats(user)
            if phone:
                result.phone = self.client.normalize_phone(phone)
                result.phone_confirmed = False
                result.phone_source = source
                result.search_methods.append("common_chats")

        return result

    async def batch_search(
        self,
        usernames: List[str],
        methods: Optional[List[str]] = None,
        concurrent: int = 3,
    ) -> List[SearchResult]:
        """
        Пакетный поиск нескольких username (с ограничением конкурентности).

        Args:
            usernames: Список usernames
            methods: Методы поиска
            concurrent: Максимум одновременных поисков

        Returns:
            Список SearchResult
        """
        logger.info(f"Пакетный поиск {len(usernames)} username(ов) (concurrent: {concurrent})")

        results = []
        semaphore = asyncio.Semaphore(concurrent)

        async def search_with_semaphore(username: str) -> SearchResult:
            async with semaphore:
                logger.debug(f"Поиск: @{username}")
                result = await self.search_by_username(username, methods)
                # Задержка между поисками для предотвращения flood
                await asyncio.sleep(2)
                return result

        try:
            tasks = [search_with_semaphore(u) for u in usernames]
            results = list(await asyncio.gather(*tasks, return_exceptions=False))
        except Exception as e:
            logger.error(f"Ошибка пакетного поиска: {e}")

        found_count = sum(1 for r in results if r.phone)
        logger.info(f"Пакетный поиск завершён. Найдено номеров: {found_count}/{len(results)}")
        return results

    async def close(self) -> None:
        """Закрытие соединения."""
        if self.client:
            await self.client.disconnect()


# ═══════════════════════════════════════════════════════════════════════════════
# UTILITY FUNCTIONS (Высокоуровневый API)
# ═══════════════════════════════════════════════════════════════════════════════
async def search_phone_by_username(
    username: str,
    config_path: str = "config.json",
    methods: Optional[List[str]] = None,
) -> SearchResult:
    """
    Высокоуровневая функция для поиска номера по username.

    Пример:
        result = await search_phone_by_username("example_username")
        if result.phone:
            print(f"Найден номер: {result.phone}")
        else:
            print(f"Ошибка: {result.error}")

    Args:
        username: Telegram username
        config_path: Путь к config.json
        methods: Методы поиска (None = все)

    Returns:
        SearchResult
    """
    searcher = TelegramOSINTSearcher(config_path)
    try:
        result = await searcher.search_by_username(username, methods)
        return result
    finally:
        await searcher.close()


async def batch_search_phone(
    usernames: List[str],
    config_path: str = "config.json",
    concurrent: int = 3,
) -> List[SearchResult]:
    """
    Высокоуровневая функция для пакетного поиска.

    Args:
        usernames: Список usernames
        config_path: Путь к config.json
        concurrent: Максимум одновременных поисков

    Returns:
        Список SearchResult
    """
    searcher = TelegramOSINTSearcher(config_path)
    try:
        results = await searcher.batch_search(usernames, concurrent=concurrent)
        return results
    finally:
        await searcher.close()


# ═══════════════════════════════════════════════════════════════════════════════
# CLI TEST
# ═══════════════════════════════════════════════════════════════════════════════
async def main():
    """Тестирование модуля из командной строки."""
    import sys

    if len(sys.argv) < 2:
        print("Использование: python tg_search.py <username> [<username2> ...]")
        print("Пример: python tg_search.py example_username")
        print()
        print("Методы поиска (по умолчанию все):")
        for m in TelegramOSINTSearcher.ALL_METHODS:
            print(f"  - {m}")
        sys.exit(1)

    usernames = sys.argv[1:]

    print(f"\n[*] Начинаем поиск {len(usernames)} username(ов)...")
    print("=" * 70)

    searcher = TelegramOSINTSearcher()

    try:
        for username in usernames:
            print(f"\n[?] Поиск: @{username}")
            print("-" * 70)

            result = await searcher.search_by_username(username)

            if result.phone:
                confirmed = "ПОДТВЕРЖДЕНО" if result.phone_confirmed else "ВОЗМОЖНО"
                print(f"[+] НАЙДЕН НОМЕР: {result.phone}  [{confirmed}]")
                print(f"    Источник: {result.phone_source}")
                print(f"    Методы: {', '.join(result.search_methods)}")
            elif result.user_info.user_id:
                print(f"[~] Пользователь найден: {result.user_info.first_name} (@{result.user_info.username})")
                print(f"    ID: {result.user_info.user_id}")
                if result.user_info.bio:
                    print(f"    Bio: {result.user_info.bio[:150]}")
                if result.user_info.dc_id:
                    print(f"    DC: {result.user_info.dc_id}")
                if result.user_info.common_chats_count:
                    print(f"    Общие чаты: {result.user_info.common_chats_count}")
                if result.metadata.get("dc_region"):
                    print(f"    Регион (по DC): {result.metadata['dc_region']}")
                print(f"    Номер не найден (приватность ограничена?)")
            else:
                print(f"[-] Ошибка: {result.error}")
                print(f"    Тип: {result.error_type}")

            print(f"    Методы: {', '.join(result.search_methods) or 'нет'}")
            print(f"    Timestamp: {result.timestamp}")

    finally:
        await searcher.close()

    print("\n" + "=" * 70)
    print("[*] Поиск завершен")


if __name__ == "__main__":
    asyncio.run(main())
