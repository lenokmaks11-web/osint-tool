#!/usr/bin/env python3
"""Username scanner — проверяет существование профиля на 50+ площадках."""

import asyncio
import sys
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

import aiohttp
from colorama import Fore, Style, init as colorama_init

PLATFORMS = [
    ("Instagram",     f"https://www.instagram.com/{{u}}/"),
    ("Twitter/X",     f"https://twitter.com/{{u}}"),
    ("TikTok",        f"https://www.tiktok.com/@{{u}}"),
    ("YouTube",       f"https://www.youtube.com/@{{u}}"),
    ("Twitch",        f"https://www.twitch.tv/{{u}}"),
    ("Reddit",        f"https://www.reddit.com/user/{{u}}"),
    ("Telegram",      f"https://t.me/{{u}}"),
    ("GitHub",        f"https://github.com/{{u}}"),
    ("Steam",         f"https://steamcommunity.com/id/{{u}}"),
    ("Pinterest",     f"https://www.pinterest.com/{{u}}/"),
    ("VK",            f"https://vk.com/{{u}}"),
    ("Facebook",      f"https://www.facebook.com/{{u}}"),
    ("LinkedIn",      f"https://www.linkedin.com/in/{{u}}"),
    ("Snapchat",      f"https://www.snapchat.com/add/{{u}}"),
    ("Discord",       f"https://discord.com/users/{{u}}"),
    ("Spotify",       f"https://open.spotify.com/user/{{u}}"),
    ("Medium",        f"https://medium.com/@{{u}}"),
    ("Dev.to",        f"https://dev.to/{{u}}"),
    ("Behance",       f"https://www.behance.net/{{u}}"),
    ("Dribbble",      f"https://dribbble.com/{{u}}"),
    ("Flickr",        f"https://www.flickr.com/people/{{u}}"),
    ("Keybase",       f"https://keybase.io/{{u}}"),
    ("Patreon",       f"https://www.patreon.com/{{u}}"),
    ("SoundCloud",    f"https://soundcloud.com/{{u}}"),
    ("Vimeo",         f"https://vimeo.com/{{u}}"),
    ("Wattpad",       f"https://www.wattpad.com/user/{{u}}"),
    ("Wikipedia",     f"https://en.wikipedia.org/wiki/User:{{u}}"),
    ("About.me",      f"https://about.me/{{u}}"),
    ("Imgur",         f"https://imgur.com/user/{{u}}"),
    ("SlideShare",    f"https://www.slideshare.net/{{u}}"),
    ("Scribd",        f"https://www.scribd.com/{{u}}"),
    ("Tumblr",        f"https://{{u}}.tumblr.com/"),
    ("LiveJournal",   f"https://{{u}}.livejournal.com/"),
    ("Replit",        f"https://replit.com/@{{u}}"),
    ("CodePen",       f"https://codepen.io/{{u}}"),
    ("GitLab",        f"https://gitlab.com/{{u}}"),
    ("BitBucket",     f"https://bitbucket.org/{{u}}"),
    ("HackerNews",    f"https://news.ycombinator.com/user?id={{u}}"),
    ("ProductHunt",   f"https://www.producthunt.com/@{{u}}"),
    ("AngelList",     f"https://angel.co/u/{{u}}"),
    ("Fiverr",        f"https://www.fiverr.com/{{u}}"),
    ("Freelancer",    f"https://www.freelancer.com/u/{{u}}"),
    ("Goodreads",     f"https://www.goodreads.com/{{u}}"),
    ("MySpace",       f"https://myspace.com/{{u}}"),
    ("Badoo",         f"https://badoo.com/en/{{u}}"),
    ("OK.ru",         f"https://ok.ru/{{u}}"),
    ("Weibo",         f"https://weibo.com/{{u}}"),
    ("Xing",          f"https://www.xing.com/profile/{{u}}"),
    ("AskFM",         f"https://ask.fm/{{u}}"),
    ("Gravatar",      f"https://en.gravatar.com/{{u}}"),
    ("Rumble",        f"https://rumble.com/user/{{u}}"),
    ("Odysee",        f"https://odysee.com/@{{u}}"),
    ("Mastodon.social", f"https://mastodon.social/@{{u}}"),
]

async def check_platform(session: aiohttp.ClientSession, name: str, url: str, timeout: int = 10) -> dict:
    try:
        full_url = url
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        async with session.get(full_url, headers=headers, timeout=timeout, allow_redirects=True) as resp:
            text = await resp.text()
            if resp.status == 200 and text and len(text) > 300:
                is_blocked = any(s in text.lower() for s in ["captcha", "cf-browser-", "just a moment", "page not found", "not found", "this page doesn't exist", "sorry, that page doesn't exist"])
                if not is_blocked:
                    return {"name": name, "found": True, "url": full_url, "status": resp.status}
    except:
        pass
    return {"name": name, "found": False}

async def scan_username(username: str, max_workers: int = 20) -> list:
    connector = aiohttp.TCPConnector(limit=max_workers, limit_per_host=5)
    timeout_obj = aiohttp.ClientTimeout(total=12)
    found = []
    async with aiohttp.ClientSession(connector=connector, timeout=timeout_obj) as session:
        tasks = []
        for name, url_template in PLATFORMS:
            url = url_template.format(u=username)
            tasks.append(check_platform(session, name, url))
        total = len(tasks)
        for i, task in enumerate(asyncio.as_completed(tasks), 1):
            result = await task
            if result["found"]:
                found.append(result)
            sys.stdout.write(f"\r  [{i}/{total}] {result['name']}: {'+' if result['found'] else '-'}       ")
            sys.stdout.flush()
    sys.stdout.write("\r" + " " * 70 + "\r")
    sys.stdout.flush()
    return found

async def run(username: str) -> dict:
    print(f"\n  {Fore.CYAN}Сканирую username '{username}' на {len(PLATFORMS)} площадках...{Style.RESET_ALL}\n")
    found = await scan_username(username)
    print(f"\n  {Fore.GREEN}Найдено на {len(found)}/{len(PLATFORMS)} площадках:{Style.RESET_ALL}\n")
    for r in found:
        print(f"    {Fore.GREEN}+{Style.RESET_ALL} {r['name']:<16} {Fore.LIGHTBLACK_EX}{r['url']}{Style.RESET_ALL}")
    if not found:
        print(f"    {Fore.LIGHTBLACK_EX}Ничего не найдено{Style.RESET_ALL}")
    return {"username": username, "found": len(found), "results": found}

if __name__ == "__main__":
    colorama_init(autoreset=True)
    u = input("Username: ").strip()
    if u:
        asyncio.run(run(u))
