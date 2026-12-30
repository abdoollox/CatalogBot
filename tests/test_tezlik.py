"""Tezlashtirish (2026-12-31): javoblar o'zgarmagani va xotiradagi keshlar vaqtida yangilanishi.

    python tests/run_all.py
"""
import asyncio
import gzip
import json
import os
import sys
import tempfile
import threading
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="hp-tez-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")

import hpbot, hpcup, hppochta   # noqa: E402,E401

ok = fail = 0


def check(nom, shart):
    global ok, fail
    if shart:
        ok += 1
    else:
        fail += 1
        print("XATO:", nom)


class Dec:
    """aiogram o'rniga: istalgan bezakni o'tkazib yuboradi."""
    def __getattr__(self, n): return Dec()

    def __call__(self, *a, **k):
        return a[0] if len(a) == 1 and isinstance(a[0], types.FunctionType) else Dec()


class Req:
    def __init__(self, uid, q=None, b=None, h=None):
        self.method, self.query, self.b = "POST" if b is not None else "GET", q or {}, b
        self.headers, self.transport = dict({"X-Telegram-Init-Data": str(uid)}, **(h or {})), object()

    async def json(self): return self.b


YOL = {}
app = types.SimpleNamespace(router=types.SimpleNamespace(
    add_route=lambda m, p, f: YOL.__setitem__(p, f), add_get=lambda p, f: YOL.__setitem__(p, f)))
cfg = {"cors": lambda r: r, "admin_ids": {4}, "channel_id": 0, "bot": None, "webapp_url": "", "dash_ok": lambda r: True,
       "verify_init_data": lambda s: {"id": int(s), "first_name": "Odam%s" % s} if s else None}


async def sora(yol, uid, q=None, b=None, h=None):
    return json.loads((await YOL[yol](Req(uid, q, b, h))).body)


def bitta(sql, *a):
    conn = hpcup._connect()
    try:
        r = conn.execute(sql, a).fetchone()
        conn.commit()
        return r[0] if r else None
    finally:
        conn.close()


async def chat():
    await hpcup.post_chat_message("global", 1, "salom")
    await sora("/api/chat", 2, {"counts": "1"})
    for i in range(3):
        await hpcup.post_chat_message("dm:1:2", 1, "x%d" % i)
    await hpcup.post_chat_message("dm:2:3", 3, "y")
    await hpcup.post_chat_message("global", 1, "yana")
    hpcup._chat_wall.clear()
    d = await sora("/api/chat", 2, {"counts": "1"})
    check("hisoblagich: xona, shaxsiy xatlar yig'indisi va admin belgisi",
          d == {"ok": True, "counts": {"global": 1, "house": 0, "dm": 4}, "admin": False})
    check("shaxsiy xatlar soni ro'yxatdagidek", sum(x["unread"] for x in await hpcup.chat_dm_list(2)) == 4)
    check("adminga belgi", (await sora("/api/chat", 4, {"counts": "1"}))["admin"] is True)
    await sora("/api/chat", 2, b={"action": "get", "counts": 1})
    check("sonni so'rash - chatni ochish emas", hpcup.chat_seen_count(60) == 0)

    for q in ({"room": "global"}, {"room": "dm:1", "unread": 1}, {"room": "dm:77"}, {"room": "global", "since": 0},
              {"room": "global", "before": 2}, {"room": "global", "after": 1}, {"dms": 1}, {"members": "global"}, {"counts": 1}):
        a = await sora("/api/chat", 2, {k: str(v) for k, v in q.items()})
        b = await sora("/api/chat", 2, b=dict(q, action="get"))
        check("POST get = GET: %s" % q, a == b and ("error" in a) == (q["room"] == "dm:77" if "room" in q else False))
    check("chat ochilsa sanaladi", hpcup.chat_seen_count(60) == 1)

    # O'qilgan joy: faqat oldinga, o'zgarmasa yozilmaydi
    await hpcup.mark_chat_read("dm:1:2", 2, 10 ** 9)
    joy = (await hpcup.chat_read_state("dm:1:2", 2))
    await hpcup.mark_chat_read("dm:1:2", 2, 1)
    check("o'qilgan joy orqaga qaytmaydi", joy[1] == 0 and await hpcup.chat_read_state("dm:1:2", 2) == joy)

    # Kutish: «yozmoqda» bazani qayta so'ramaydi, xabar esa darhol yetib boradi
    rev = (await sora("/api/chat", 2, {"room": "global"}))["rev"]
    asl, n = hpcup.get_chat_messages, []

    async def sanoq(*a, **k):
        n.append(1)
        return await asl(*a, **k)
    hpcup.get_chat_messages = sanoq
    try:
        kut = {"room": "global", "since": str(rev), "wait": "1"}
        t = asyncio.create_task(sora("/api/chat", 2, kut))
        await asyncio.sleep(0.2)
        await sora("/api/chat", 1, b={"action": "typing", "room": "global"})
        d = await asyncio.wait_for(t, 3)
        check("«yozmoqda»: bitta so'rov, bo'sh javob, kim yozayotgani bor",
              len(n) == 1 and d["messages"] == [] and d["rev"] == rev and [x["uid"] for x in d["typing"]] == [1])
        del n[:]
        t = asyncio.create_task(sora("/api/chat", 2, kut))
        await asyncio.sleep(0.2)
        await sora("/api/chat", 1, b={"room": "global", "text": "yangi", "v": 1})
        d = await asyncio.wait_for(t, 3)
        check("xabar kutib turganga darhol boradi", [m["message"] if "message" in m else m.get("text") for m in d["messages"]] == ["yangi"])
        kut["since"] = str(d["rev"])
        r = Req(2, kut)
        t = asyncio.create_task(YOL["/api/chat"](r))
        await asyncio.sleep(0.2)
        del n[:]
        r.transport = None
        hpbot._cfg["chat_wake"]("global")
        await asyncio.wait_for(t, 3)
        check("uzilgan ulanish uchun baza so'ralmaydi", not n)
    finally:
        hpcup.get_chat_messages = asl


async def kubok():
    for u, p in ((1, 10), (2, 5)):
        hpcup._award(u, "dars", "s:%d" % u, p)
    a, b = await sora("/api/leaderboard", 1), await sora("/api/leaderboard", 1, {"zal": "0"})
    zal = a.pop("hall")
    check("?zal=0: a'zolar yo'q, qolgani bir xil", a == b)
    check("a'zolardan faqat bali borlar, jami son to'liq", [m["uid"] for m in zal["members"]] == [1, 2] and zal["total"] == 3
          and zal["active"] == 2)
    check("fakultet sahifasida hamma a'zo", len((await sora("/api/cup/house", 1, {"house": "gryffindor"}))["members"]) == 3)
    t1 = (await sora("/api/cup/history", 1))["seasons"][0]["top"]
    hpcup._award(2, "dars", "s:katta", 50)
    t2 = (await sora("/api/cup/history", 1))["seasons"][0]["top"]
    check("ball yozilsa kubok tarixi darhol yangilanadi", t1[0]["uid"] == 1 and t2[0] == dict(t2[0], uid=2, points=55))


async def odam():
    check("saralanmagan eslanmaydi", await hpcup.get_house(9) is None and 9 not in hpcup._uy_kesh)
    await hpcup.touch_user(9, "Yangi")
    await hpcup.set_house(9, "ravenclaw")
    check("saralangan zahoti fakulteti ko'rinadi", await hpcup.get_house(9) == "ravenclaw")
    hpcup.direktor_qil(9)
    check("fakultet almashsa kesh yangilanadi", await hpcup.get_house(9) == hpcup.DIREKTOR)
    await hpcup.touch_user(9, "Boshqa", "@nom")
    check("direktor ismi qoladi, username yoziladi", bitta("SELECT first_name || username FROM users WHERE user_id=9") == hpcup.DIREKTOR_ISM + "nom")
    await hpcup.touch_user(1, "Garri", "g1")
    await hpcup.touch_user(1, "Garri", None)
    check("ism o'zgarsa yoziladi, username yo'q bo'lsa eskisi qoladi", bitta("SELECT first_name || username FROM users WHERE user_id=1") == "Garrig1")
    check("yangi odamning hamyoni", (await hpcup.wallet(12345))["galleons"] == 0 and bitta("SELECT 1 FROM users WHERE user_id=12345") is None)

    # Ikki xarid bir vaqtda: pul bir marta yechiladi
    await hpcup.open_vault(1)
    n = bitta("SELECT galleons FROM users WHERE user_id=1")
    oqimlar = [threading.Thread(target=lambda: asyncio.run(hpcup.buy(1, "wand"))) for _ in range(6)]
    [t.start() for t in oqimlar]
    [t.join() for t in oqimlar]
    check("bir vaqtda olti xarid - pul bir marta yechiladi", bitta("SELECT galleons FROM users WHERE user_id=1") == n - hpcup.WAND_PRICE)


async def korinish():
    asl, hpcup.SEEN_SAVE_EVERY = hpcup.SEEN_SAVE_EVERY, 0.2
    try:
        for u in (1, 2, -5):
            hpcup.presence_mark(u, "gryffindor")
        hpcup.presence_leave(2)
        check("hali yozilmagan, lekin xotirada bor", bitta("SELECT last_seen_at FROM users WHERE user_id=1") is None and hpcup.presence_seen(1))
        await asyncio.sleep(0.6)
        check("birga yozildi", all(bitta("SELECT last_seen_at FROM users WHERE user_id=?", u) for u in (1, 2)) and not hpcup._seen_kir)
        hpcup.SEEN_SAVE_EVERY = 60
        hpcup.presence_mark(3)
        await hpcup.seen_yozib_bol()
        check("to'xtashdan oldin qolgani yoziladi", bitta("SELECT last_seen_at FROM users WHERE user_id=3") is not None)
    finally:
        hpcup.SEEN_SAVE_EVERY = asl


async def pochta():
    hppochta._yarat(1, "wand", 1)
    r = await YOL["/api/pochtapanel"](Req(1, h={"Accept-Encoding": "gzip, br"}))
    r2 = await YOL["/api/pochtapanel"](Req(1))
    check("panel javobi siqilgan, mazmuni o'sha", r.headers["Content-Encoding"] == "gzip" and "Content-Encoding" not in r2.headers
          and gzip.decompress(r.body) == r2.body and len(json.loads(r2.body)["xatlar"]) == 1)
    conn = hppochta._ulan()
    reja = " ".join(x[3] for x in conn.execute("EXPLAIN QUERY PLAN SELECT bot_holat, COUNT(*) FROM pochta WHERE tarqatma_id=5 GROUP BY bot_holat"))
    conn.close()
    check("tarqatma sanog'i indeksdan", "pochta_tarqatma" in reja)


async def main():
    await hpcup.init(os.path.join(TMP, "yoq.json"))
    hpbot.register(Dec(), None, app, cfg)
    hppochta.register(Dec(), app, dict(cfg))
    for u in (1, 2, 3):
        await hpcup.touch_user(u, "Odam%d" % u)
        await hpcup.set_house(u, "gryffindor")
    await korinish()
    await chat()
    await kubok()
    await odam()
    await pochta()

asyncio.run(main())
print("Tezlik: %d ta tekshiruv o'tdi, %d ta xato" % (ok, fail))
sys.exit(1 if fail else 0)
