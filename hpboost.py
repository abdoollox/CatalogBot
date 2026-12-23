# -*- coding: utf-8 -*-
"""Kanalga boost (egasi, 2026-12-23): kanal bezagi uchun daraja oshirish.

- Boostni faqat Telegram Premium egalari bera oladi, shuning uchun ilovadagi karta FAQAT ularga
  (initData dagi is_premium) va botga kirganiga bir kun bo'lganlarga chiqadi. Ommaviy xabar yo'q.
- Kim boost berganini bot biladi (kanalda admin): `chat_boost` hodisasi va `getUserChatBoosts`.
- Har Premiumda 4 ta boost bor. TO'RTTASINI ham berganga (TOLIQ) «Chaqmoq» nishoni va rahmat (hpnishon «boost», olinmaguncha ro'yxatda ko'rinmaydi: Premiumi yo'q
  odam uni ololmaydi). Galleon va ball BERILMAYDI. Boost tugasa nishon qoladi.
- HAMMAGA = True (egasi, 2026-12-23). False bo'lsa karta faqat adminga (Premiumi bo'lmasa ham, ko'rinishini bilish uchun) va sinovchilarga:
  /data/boost.json {"sinov": ["username" yoki id]} - egasining Premiumli akkaunti; fayl o'zgarsa bot qayta yonmaydi.
POST /api/boost {} -> {ok, on, done, yangi, soni, kerak}: done - to'rttasi ham berilgan; yangi - bu birinchi marta ko'rildi, ilova rahmat
oynasini chiqaradi; soni 1-3 bo'lsa karta nechta qolganini aytadi.
"""
import asyncio
import json
import logging
import os
import time

from aiogram import types
from aiohttp import web

import hpanketa
import hpcup

HAMMAGA = True
TOLIQ = 4
PATH = os.getenv("HP_BOOST_PATH", "/data/boost.json")
QAYTA = 86400          # hamma boostini bergan odam Telegram'dan shuncha soniyada bir marta qayta tekshiriladi

_cfg = {}


def _init():
    conn = hpcup._connect()
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS boost (user_id INTEGER PRIMARY KEY, soni INTEGER NOT NULL, vaqt TEXT NOT NULL,"
                     " tekshirildi INTEGER NOT NULL, korildi INTEGER NOT NULL DEFAULT 0)")
        conn.commit()
    finally:
        conn.close()


def sinovchi(user):
    try:
        with open(PATH, encoding="utf-8") as f:
            r = {str(x).lstrip("@").lower() for x in (json.load(f) or {}).get("sinov") or ()}
    except Exception:
        return False
    return str(user.get("id")) in r or str(user.get("username") or "").lower() in r - {""}


def _hozir():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _yoz(uid, soni):
    """Odamning hozirgi boostlari soni. Hech qachon bermagan odam (soni 0) yozilmaydi."""
    conn = hpcup._connect()
    try:
        if soni > 0:
            conn.execute("INSERT INTO boost (user_id, soni, vaqt, tekshirildi) VALUES (?,?,?,?)"
                         " ON CONFLICT(user_id) DO UPDATE SET soni=excluded.soni, tekshirildi=excluded.tekshirildi",
                         (uid, soni, _hozir(), int(time.time())))
            # Nishon tabrigi alohida chiqmasin - uning o'rniga ilovada rahmat oynasi bor
            if soni >= TOLIQ:
                conn.execute("INSERT OR IGNORE INTO nishon (user_id, code, vaqt, korildi) VALUES (?,'boost',?,1)", (uid, _hozir()))
        else:
            conn.execute("UPDATE boost SET soni=0, tekshirildi=? WHERE user_id=?", (int(time.time()), uid))
        conn.commit()
    finally:
        conn.close()


def _ol(uid):
    conn = hpcup._connect()
    try:
        r = conn.execute("SELECT soni, tekshirildi, korildi FROM boost WHERE user_id=?", (uid,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def _korildi(uid):
    """Rahmat oynasi bir marta: birinchi chaqiruvda True."""
    conn = hpcup._connect()
    try:
        n = conn.execute("UPDATE boost SET korildi=1 WHERE user_id=? AND korildi=0 AND soni>=?", (uid, TOLIQ)).rowcount
        conn.commit()
        return n > 0
    finally:
        conn.close()


async def _sana(uid):
    """Telegram'dagi boostlar soni; javob bo'lmasa None."""
    try:
        r = await _cfg["bot"].get_user_chat_boosts(chat_id=_cfg["kanal"], user_id=uid, request_timeout=8)
        return len(r.boosts)
    except Exception as e:
        logging.warning("Boost tekshirilmadi (%s): %s", uid, e)
        return None


async def on_boost(event: types.ChatBoostUpdated):
    if str(event.chat.id) != str(_cfg["kanal"]):
        return
    u = getattr(event.boost.source, "user", None)
    if u:
        n = await _sana(u.id)
        await asyncio.to_thread(_yoz, u.id, n if n else 1)


async def on_boost_ketdi(event: types.ChatBoostRemoved):
    if str(event.chat.id) != str(_cfg["kanal"]):
        return
    u = getattr(event.source, "user", None)
    if u:
        n = await _sana(u.id)
        if n is not None:
            await asyncio.to_thread(_yoz, u.id, n)


async def api_boost(request):
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))
    try:
        body = await request.json()
    except Exception:
        body = {}
    user = _cfg["verify_init_data"](request.headers.get("X-Telegram-Init-Data", "") or str((body or {}).get("initData", "")))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))
    uid = int(user["id"])
    admin = uid in _cfg.get("admin_ids", ())
    sinov = admin or sinovchi(user)
    if uid <= 0 or not (user.get("is_premium") or admin) or not (HAMMAGA or sinov) or \
            (not sinov and await asyncio.to_thread(hpanketa.yangi_odam, uid)):
        return cors(web.json_response({"ok": True, "on": False}))
    bor = await asyncio.to_thread(_ol, uid)
    if not (bor and bor["soni"] >= TOLIQ and time.time() - bor["tekshirildi"] < QAYTA):
        n = await _sana(uid)
        if n is not None:
            await asyncio.to_thread(_yoz, uid, n)
            bor = await asyncio.to_thread(_ol, uid)
        elif not bor:
            return cors(web.json_response({"ok": True, "on": False}))      # Telegram javob bermadi - bezovta qilmaymiz
    soni = bor["soni"] if bor else 0
    done = soni >= TOLIQ
    yangi = done and await asyncio.to_thread(_korildi, uid)
    if yangi and _cfg.get("log"):
        try:
            await _cfg["log"](user, "boost")
        except Exception:
            pass
    return cors(web.json_response({"ok": True, "on": True, "done": done, "yangi": yangi, "soni": soni, "kerak": TOLIQ}))


def register(dp, app, cfg):
    """cfg: bot, kanal, verify_init_data, cors, log, admin_ids."""
    _cfg.update(cfg)
    _init()
    dp.chat_boost.register(on_boost)
    dp.removed_chat_boost.register(on_boost_ketdi)
    app.router.add_route("*", "/api/boost", api_boost)
    logging.info("Boost moduli ulandi (%s)", "hammaga" if HAMMAGA else "faqat admin")
