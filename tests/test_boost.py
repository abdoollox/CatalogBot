# -*- coding: utf-8 -*-
"""Kanalga boost (hpboost): faqat Premium, boostni aniqlash, bir martalik rahmat, nishon.

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="hp-boost-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["HP_QUESTIONS_DIR"] = os.path.join(ROOT, "questions")
os.environ["HP_BOOST_PATH"] = os.path.join(TMP, "boost.json")
os.environ["BOT_TOKEN"] = "123456:TEST-token"

sheets = types.ModuleType("sheets")
async def _none(*a, **k): return None
sheets.append_click = _none
sheets.read_csv = _none
sys.modules["sheets"] = sheets

import hpcup, hpnishon, hpboost as B   # noqa: E402

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)


NS = types.SimpleNamespace
boostlar, chaqiruv, log = {}, [], []
class Bot:
    async def get_user_chat_boosts(self, chat_id, user_id, **k):
        chaqiruv.append(user_id)
        if boostlar.get(user_id) == "xato":
            raise RuntimeError("tarmoq")
        return NS(boosts=[1] * boostlar.get(user_id, 0))
class Yul:
    def __init__(self): self.f = []
    def register(self, f, *a): self.f.append(f)
class Req:
    method = "POST"
    def __init__(self, u): self.headers = {"X-Telegram-Init-Data": json.dumps(u) if u else ""}
    async def json(self): return {}
async def _log(u, p): log.append((u["id"], p))


async def ask(uid, premium=True, nom=None):
    r = await B.api_boost(Req({"id": uid, "is_premium": premium, "username": nom} if uid else None))
    return json.loads(r.text)


async def main():
    await hpcup.init()
    hpnishon._init()
    conn = hpcup._connect()
    for uid, t in ((1, "2026-01-01T00:00:00Z"), (2, "2026-01-01T00:00:00Z"), (3, "2099-01-01T00:00:00Z"), (4, "2026-01-01T00:00:00Z")):
        conn.execute("INSERT INTO users (user_id, first_name, created_at) VALUES (?,?,?)", (uid, "U%d" % uid, t))
    conn.commit(); conn.close()
    dp = NS(chat_boost=Yul(), removed_chat_boost=Yul())
    app = NS(router=NS(add_route=lambda *a: None))
    B.register(dp, app, {"bot": Bot(), "kanal": -100, "cors": lambda r: r, "log": _log, "admin_ids": [1],
                         "verify_init_data": lambda s: json.loads(s) if s else None})
    B.HAMMAGA = False
    check("imzosiz so'rov rad", (await ask(None))["ok"] is False)
    check("yopiq payt oddiy odamga karta yo'q", await ask(2) == {"ok": True, "on": False})
    check("adminga karta bor", await ask(1) == {"ok": True, "on": True, "done": False, "yangi": False, "soni": 0, "kerak": 4})
    check("Premiumsiz adminga ham ko'rinadi", (await ask(1, False))["on"] is True)
    with open(B.PATH, "w") as f:
        json.dump({"sinov": ["@Sinov_Nomi", 3]}, f)
    check("sinovchi: nomi yoki id bilan, Premium bilan", (await ask(2, True, "sinov_nomi"))["on"] is True and (await ask(3))["on"] is True)
    check("sinovchi emas yoki Premiumsiz - yo'q", (await ask(2, True, "boshqa"))["on"] is False and (await ask(2))["on"] is False
          and (await ask(3, False))["on"] is False)
    os.remove(B.PATH)
    B.HAMMAGA = True
    del chaqiruv[:]
    H = lambda soni=0, done=False, yangi=False: {"ok": True, "on": True, "done": done, "yangi": yangi, "soni": soni, "kerak": 4}
    nish = lambda uid: "boost" in [x["code"] for x in hpnishon._boshqa(uid)["list"]]
    check("Premiumsizga karta yo'q, Telegram so'ralmaydi", await ask(2, False) == {"ok": True, "on": False} and not chaqiruv)
    check("yangi odamga hali yo'q", (await ask(3))["on"] is False)
    check("Premium egasiga bor", await ask(2) == H())
    check("nishon hali yo'q va ro'yxatda ko'rinmaydi", "boost" not in [x["code"] for x in hpnishon._royxat(2)["list"]])
    boostlar[2] = 1
    check("bitta boost - karta turadi, nishon va rahmat yo'q", await ask(2) == H(1) and not nish(2) and not log)
    boostlar[2] = 3
    check("uchta boost ham yetmaydi, har safar qayta sanaladi", await ask(2) == H(3) and not nish(2))
    boostlar[2] = 4
    check("to'rttasi berilgach - rahmat", await ask(2) == H(4, True, True) and log == [(2, "boost")])
    n = len(chaqiruv)
    check("ikkinchi marta rahmat yo'q, Telegram qayta so'ralmaydi", await ask(2) == H(4, True) and len(chaqiruv) == n)
    r = hpnishon._royxat(2)
    check("nishon bor, alohida tabrik chiqmaydi", [x["got"] for x in r["list"] if x["code"] == "boost"] == [True] and "boost" not in r["new"])
    check("boshqalar ham ko'radi", nish(2))

    # Kanaldagi post orqali bergan: hodisa keladi, rahmat ilovani ochganda
    boostlar[4] = 2
    hod = lambda uid, chat=-100: NS(chat=NS(id=chat), boost=NS(source=NS(user=NS(id=uid))), source=NS(user=NS(id=uid)))
    await B.on_boost(hod(4, -999))
    check("boshqa kanal hodisasi hisobga olinmaydi", B._ol(4) is None)
    await B.on_boost(hod(4))
    check("hodisa yozildi, 2 ta - nishonsiz", B._ol(4)["soni"] == 2 and not nish(4))
    boostlar[4] = 4
    await B.on_boost(hod(4))
    check("hodisa bilan 4 taga yetdi - nishon, ilovada rahmat", nish(4) and await ask(4) == H(4, True, True))
    await B.on_boost(NS(chat=NS(id=-100), boost=NS(source=NS(user=None))))
    boostlar[4] = 0
    await B.on_boost_ketdi(hod(4))
    check("boost tugasa karta qaytadi, nishon qoladi", await ask(4) == H() and nish(4))
    boostlar[4] = 4
    check("qayta bersa rahmat takrorlanmaydi", await ask(4) == H(4, True))
    boostlar[1] = "xato"
    check("Telegram javob bermasa karta chiqmaydi", (await ask(1))["on"] is False)


asyncio.run(main())
print("O'tdi: %d, xato: %d" % (ok, fail))
sys.exit(1 if fail else 0)
