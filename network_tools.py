#!/usr/bin/env python3
"""Network OSINT tools: IP, MAC, WHOIS, Instagram ID lookups."""
import re, json, asyncio, urllib.parse
from typing import Dict, List, Optional
try:
    import aiohttp
except ImportError:
    aiohttp = None


async def lookup_ip(ip: str) -> dict:
    """IP geolocation via ipinfo.io + ipwho.is + ip-api.com."""
    result = {
        "ip": ip, "found": False,
        "city": "", "region": "", "country": "", "loc": "",
        "org": "", "postal": "", "timezone": "", "hostname": "",
        "asn": "", "calling_code": "", "continent": "",
        "isp": "", "source": "",
    }
    if not aiohttp:
        return result

    timeout = aiohttp.ClientTimeout(total=8)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    conn = aiohttp.TCPConnector(ssl=False)

    async with aiohttp.ClientSession(timeout=timeout, connector=conn, headers=headers) as sess:
        # 1. ipinfo.io
        try:
            async with sess.get(f"https://ipinfo.io/{ip}/json") as resp:
                if resp.status == 200:
                    d = await resp.json()
                    if isinstance(d, dict) and d.get("ip"):
                        result["found"] = True
                        result["city"] = d.get("city", "")
                        result["region"] = d.get("region", "")
                        result["country"] = d.get("country", "")
                        result["loc"] = d.get("loc", "")
                        result["org"] = d.get("org", "")
                        result["postal"] = d.get("postal", "")
                        result["timezone"] = d.get("timezone", "")
                        result["hostname"] = d.get("hostname", "")
                        result["source"] = "ipinfo.io"
        except Exception:
            pass

        # 2. ipwho.is – более детально
        try:
            async with sess.get(f"https://ipwho.is/{ip}") as resp:
                if resp.status == 200:
                    d = await resp.json()
                    if isinstance(d, dict) and d.get("success"):
                        result["found"] = True
                        result["city"] = result["city"] or d.get("city", "")
                        result["region"] = result["region"] or d.get("region", "")
                        result["country"] = result["country"] or d.get("country", "")
                        result["loc"] = result["loc"] or f"{d.get('latitude','')},{d.get('longitude','')}"
                        result["postal"] = result["postal"] or d.get("postal", "")
                        result["timezone"] = result["timezone"] or d.get("timezone", "")
                        result["continent"] = d.get("continent", "")
                        result["calling_code"] = d.get("calling_code", "")
                        result["isp"] = d.get("isp", "")
                        result["org"] = result["org"] or d.get("org", "")
                        result["asn"] = d.get("asn", "")
                        if not result["source"]:
                            result["source"] = "ipwho.is"
        except Exception:
            pass

        # 3. ip-api.com – fallback
        if not result["found"]:
            try:
                async with sess.get(f"http://ip-api.com/json/{ip}") as resp:
                    if resp.status == 200:
                        d = await resp.json()
                        if isinstance(d, dict) and d.get("status") == "success":
                            result["found"] = True
                            result["city"] = d.get("city", "")
                            result["region"] = d.get("regionName", "")
                            result["country"] = d.get("country", "")
                            result["loc"] = f"{d.get('lat','')},{d.get('lon','')}"
                            result["postal"] = d.get("zip", "")
                            result["timezone"] = d.get("timezone", "")
                            result["org"] = d.get("isp", "")
                            result["isp"] = d.get("isp", "")
                            result["asn"] = d.get("as", "")
                            result["source"] = "ip-api.com"
            except Exception:
                pass

    return result


async def lookup_mac(mac: str) -> dict:
    """MAC address vendor lookup via macvendors.com."""
    result = {"mac": mac, "vendor": "", "found": False}
    if not aiohttp:
        return result
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as sess:
            async with sess.get(f"https://api.macvendors.com/{mac}",
                                headers={"User-Agent": "Mozilla/5.0"}) as resp:
                if resp.status == 200:
                    text = (await resp.text()).strip()
                    if text and len(text) > 1 and "Not Found" not in text:
                        result["vendor"] = text
                        result["found"] = True
    except Exception:
        pass
    return result


async def lookup_instagram_id(username: str) -> dict:
    """Instagram username → numeric ID (через commentpicker.com)."""
    result = {"username": username, "id": "", "found": False}
    if not aiohttp:
        return result
    try:
        url = f"https://commentpicker.com/instagram-user-id.php?username={username}"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as sess:
            async with sess.get(url, headers={"User-Agent": "Mozilla/5.0"}) as resp:
                if resp.status == 200:
                    text = await resp.text()
                    # Ищем ID в ответе
                    m = re.search(r'id["\']?\s*[=:]\s*["\']?(\d{5,15})["\']?', text)
                    if m:
                        result["id"] = m.group(1)
                        result["found"] = True
                    else:
                        # Fallback: ищем цифры в тексте страницы
                        ids = re.findall(r'(\d{8,15})', text)
                        if ids:
                            result["id"] = ids[0]
                            result["found"] = True
    except Exception:
        pass
    return result


async def lookup_whois(domain: str) -> dict:
    """WHOIS lookup via whois.ru (free, scrapped)."""
    result = {"domain": domain, "found": False, "data": {}}
    if not aiohttp:
        return result
    try:
        url = f"https://whois.ru/{domain}"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as sess:
            async with sess.get(url, headers={"User-Agent": "Mozilla/5.0"}) as resp:
                if resp.status == 200:
                    text = await resp.text()
                    if text and len(text) > 500:
                        lines = [l.strip() for l in text.split('\n') if l.strip()]
                        result["found"] = True
                        result["data"]["lines"] = lines[:50]
                        for line in lines[:30]:
                            low = line.lower()
                            if any(k in low for k in ["registrar:", "creation date:", "expiry date:", "name server:", "admin", "tech", "owner:", "e-mail:"]):
                                result["data"][line.split(":")[0].strip()] = line.split(":", 1)[-1].strip()
    except Exception:
        pass
    return result


def format_ip_result(data: dict) -> str:
    """Форматирует результат IP поиска в строку."""
    if not data.get("found"):
        return "  IP не найден"
    lines = [f"  IP: {data['ip']}"]
    if data.get("hostname"):
        lines.append(f"  Хост: {data['hostname']}")
    if data.get("country"):
        cont = f" ({data['continent']})" if data.get("continent") else ""
        lines.append(f"  Страна: {data['country']}{cont}")
    if data.get("region"):
        lines.append(f"  Регион: {data['region']}")
    if data.get("city"):
        lines.append(f"  Город: {data['city']}")
    if data.get("postal"):
        lines.append(f"  Индекс: {data['postal']}")
    if data.get("loc"):
        lines.append(f"  Координаты: {data['loc']}")
        try:
            lat, lng = data['loc'].split(",")
            lines.append(f"  Карта: https://www.google.com/maps/place/{lat}+{lng}")
        except Exception:
            pass
    if data.get("org"):
        lines.append(f"  Организация: {data['org']}")
    if data.get("isp"):
        lines.append(f"  ISP: {data['isp']}")
    if data.get("asn"):
        lines.append(f"  ASN: {data['asn']}")
    if data.get("calling_code"):
        lines.append(f"  Телефонный код: +{data['calling_code']}")
    if data.get("timezone"):
        lines.append(f"  Часовой пояс: {data['timezone']}")
    lines.append(f"  Источник: {data.get('source', 'N/A')}")

    # Ссылки на IoT-поисковики
    ip = data['ip']
    iot_links = [
        f"  Shodan: https://www.shodan.io/host/{ip}",
        f"  Censys: https://search.censys.io/ipv4/{ip}",
        f"  ZoomEye: https://www.zoomeye.org/searchResult?q={ip}",
        f"  VirusTotal: https://www.virustotal.com/gui/ip-address/{ip}",
        f"  CriminalIP: https://www.criminalip.io/asset/report/{ip}",
    ]
    lines.append("")
    lines.append("  Проверить на:")
    for link in iot_links:
        lines.append(link)

    return "\n".join(lines)


async def duckduckgo_dork(phone: str) -> List[Dict[str, str]]:
    """Поиск документов (pdf, csv, xls) с номером через DuckDuckGo (без ключа)."""
    if not aiohttp:
        return []
    variants = {
        phone,
        re.sub(r'\D', '', phone),
        re.sub(r'(\+\d{1,3})?', '', phone).lstrip('0'),
    }
    queries = [f'"{v}" (filetype:pdf OR filetype:csv OR filetype:xls)' for v in variants]
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    results: List[Dict[str, str]] = []
    async with aiohttp.ClientSession(headers=headers) as session:
        for q in queries:
            url = f"https://duckduckgo.com/html/?q={urllib.parse.quote_plus(q)}"
            try:
                async with session.get(url, timeout=15) as resp:
                    html = await resp.text(errors="ignore")
                    for m in re.finditer(
                        r'class="result__url"[^>]*>([^<]+)</a>.*?class="result__snippet"[^>]*>([^<]+)</a>',
                        html, re.S | re.I,
                    ):
                        title = re.sub(r'<[^>]+>', '', m.group(2)).strip()
                        link = re.sub(r'<[^>]+>', '', m.group(1)).strip()
                        if any(ext in link.lower() for ext in ('.pdf', '.csv', '.xls')):
                            results.append({"title": title, "url": link})
            except Exception:
                continue
    return results[:20]


async def sbp_lookup_mock(phone: str) -> Optional[str]:
    """Тестовый поиск по СБП — маскированное имя получателя."""
    await asyncio.sleep(0.5)
    try:
        mock = {"status": "ok", "account": {"holder": "Иван Иванович Сидоров"}}
        if mock.get("status") != "ok":
            return None
        holder = mock["account"]["holder"]
        parts = holder.split()
        if len(parts) >= 3:
            masked = f"{parts[0]} {parts[1][0]}. {parts[2][0]}."
        elif len(parts) == 2:
            masked = f"{parts[0]} {parts[1][0]}."
        else:
            masked = parts[0] if parts else ""
        return masked.strip()
    except Exception:
        return None
