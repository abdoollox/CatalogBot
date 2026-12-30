"""Kunlik sandiq: topshiriqlar, bosqichli ball, ochish, ketma-ketlik, katta sandiq.

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import types
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="hp-sandiq-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["HP_QUESTIONS_DIR"] = os.path.join(ROOT, "questions")
os.environ["BOT_TOKEN"] = "123456:TEST-token"
os.environ["ADMIN_IDS"] = "42"

sheets = types.ModuleType("sheets")
async def _none(*a, **k): return None
sheets.append_click = _none
sheets.read_csv = _none
sys.modules["sheets"] = sheets

import hpcup, hpsandiq   # noqa: E402

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)


class Req:
    def __init__(self, body=None, init="", method="POST"):
        self._b, self.method = body or {}, method
        self.headers = {"X-Telegram-Init-Data": init}
        self.query = {}
    async def json(self):
        return self._b


def sql(q, a=()):
    c = sqlite3.connect(os.environ["HP_DB_PATH"])
    try:
        r = c.execute(q, a).fetchall()
        c.commit()
        return r
    finally:
        c.close()


async def ask(kim, **body):
    r = await hpsandiq.api_sandiq(Req(body, init=str(kim)))
    return json.loads(r.body)


def ball(uid):
    return sql("SELECT COALESCE(SUM(points),0) FROM points WHERE user_id=? AND source_type='sandiq'", (uid,))[0][0]


async def amain():
    await hpcup.init(os.path.join(TMP, "yoq.json"))
    app = types.SimpleNamespace(router=types.SimpleNamespace(add_route=lambda *a, **k: None))
    hpsandiq.register(app, {"cors": lambda r: r,
                            "verify_init_data": lambda s: {"id": int(s)} if s.lstrip("-").isdigit() else None})

    hpsandiq.YANGI_DAN = "2999-01-01"            # avval ESKI ro'yxat mexanikasi (quti, ketma-ketlik, kartochka) tekshiriladi
    check("imzosiz rad etiladi", (await hpsandiq.api_sandiq(Req({}, init=""))).status == 403)
    t = hpsandiq.kun_topshiriqlari("2026-10-05")
    check("kuniga 6 ta topshiriq, kunlik savol doim bor, takrorsiz",
          len(t) == 6 and t[0] == "daily" and len(set(t)) == 6 and t == hpsandiq.kun_topshiriqlari("2026-10-05"))
    check("kunlar bir-biridan farq qiladi",
          len({tuple(hpsandiq.kun_topshiriqlari("2026-10-%02d" % d)) for d in range(1, 15)}) > 3)

    await hpcup.touch_user(1, "Garri")
    check("saralanmaganga sandiq yo'q", (await ask(1)).get("error") == "no_house")
    await hpcup.set_house(1, "gryffindor")
    sql("UPDATE users SET sorted_at='2026-10-01T00:00:00Z' WHERE user_id=?", (1,))
    d = await ask(1)
    kun = d["kun"]
    kodlar = [x["code"] for x in d["tasks"]]
    check("bugungi kartochka ochilmaguncha sir", d["card"] is None)
    check("boshida 0 / 6, ochib bo'lmaydi", d["ok"] and d["n"] == 0 and d["total"] == 6 and not d["can_open"] and d["streak"] == 0)

    boshqa = [k for k in kodlar if k != "daily"]
    yoq = [k for k in hpsandiq.HAVZA if k not in kodlar]
    d = await ask(1, task=yoq[0])
    check("bugungi ro'yxatda yo'q topshiriq sanalmaydi", d["n"] == 0)
    d = await ask(1, task="daily")
    check("kunlik savolni ilova aytgani bilan sanalmaydi (server tekshiradi)", d["n"] == 0)

    d = await ask(1, task=boshqa[0])
    check("1 ta - hali mukofot yo'q", d["n"] == 1 and not d["reward"] and ball(1) == 0)
    d = await ask(1, task=boshqa[0])
    check("takror sanalmaydi", d["n"] == 1)
    d = await ask(1, task=boshqa[1])
    check("2 ta - oraliq mukofot yo'q", d["n"] == 2 and not d["reward"] and ball(1) == 0)
    d = await ask(1, task=boshqa[2])
    d = await ask(1, task=boshqa[3])
    check("4 ta - hali ham ball yo'q", d["n"] == 4 and not d["reward"] and ball(1) == 0)
    d = await ask(1, task=boshqa[4])
    check("5 ta - ochib bo'lmaydi", d["n"] == 5 and not d["can_open"])
    d = await ask(1, open=True)
    check("5 ta bilan ochilmaydi", not d["opened"] and ball(1) == 0)

    # Kunlik savolga javob: server o'zi ko'radi
    q = sql("SELECT id FROM questions WHERE kind='daily' LIMIT 1")[0][0]
    season = await hpcup.current_season()
    sql("INSERT INTO answers (user_id, season_id, question_id, is_correct, answered_at) VALUES (1,?,?,0,?)",
        (season["id"], q, hpcup._utc_iso(hpcup.now_tk())))
    d = await ask(1)
    check("kunlik savol javobi bazadan ko'rindi - 6 / 6", d["n"] == 6 and d["can_open"])
    gal0 = sql("SELECT galleons FROM users WHERE user_id=1")[0][0]
    d = await ask(1, open=True)
    gal1 = sql("SELECT galleons FROM users WHERE user_id=1")[0][0]
    check("sandiq ochildi: +10 ball, +1 galleon, ketma-ketlik 1",
          d["opened"] and d["reward"]["ball"] == 10 and d["reward"]["gal"] == 1 and d["streak"] == 1
          and ball(1) == 10 and gal1 - gal0 == 1)
    k1 = d["reward"]["card"]
    check("kartochka berildi: shaxsiy, yangi, holatda ham o'sha", k1 in hpsandiq.KARTALAR and d["reward"]["card_new"] is True
          and d["cards"] == {k1: 1} and d["cards_total"] == 24 and d["card"] == k1
          and sql("SELECT karta FROM sandiq WHERE user_id=1 AND kun=?", (kun,))[0][0] == k1)
    d = await ask(1)
    check("qayta so'ralganda ham o'sha kartochka ko'rinadi", d["card"] == k1)
    # Shaxsiy tanlov: o'zida yo'q kartochkalardan; 24 ochishda hammasi yig'iladi, keyin - istalgani (2026-10-26)
    c = hpcup._connect()
    try:
        yig = set()
        for i in range(24):
            kk = hpsandiq.shaxsiy_karta(c, 777, "2026-11-%02d" % (i + 1))
            yig.add(kk)
            c.execute("INSERT OR IGNORE INTO qurbaqa (user_id, card, soni, vaqt) VALUES (777,?,1,'x')", (kk,))
        check("24 ochishda 24 xil kartochka (takrorsiz)", len(yig) == 24)
        check("hammasi yig'ilgach ham kartochka beriladi", hpsandiq.shaxsiy_karta(c, 777, "2026-12-01") in hpsandiq.KARTALAR)
        har = {hpsandiq.shaxsiy_karta(c, u, "2026-11-01") for u in range(1000, 1040)}
        check("bir kunda turli o'quvchilarga turli kartochka", len(har) >= 10)
    finally:
        c.close()
    d = await ask(1, open=True)
    check("ikkinchi marta ochilmaydi", ball(1) == 10 and sql("SELECT galleons FROM users WHERE user_id=1")[0][0] == gal1)
    check("kubokda 'chest' manbasi", (await hpcup.user_stats(1, season["id"]))["by"].get("chest") == 10)

    # Ketma-ketlik: oldingi 6 kun ochilgan, bugun 7-kun -> katta sandiq
    await hpcup.touch_user(2, "Ron")
    await hpcup.set_house(2, "gryffindor")
    sql("UPDATE users SET sorted_at='2026-10-01T00:00:00Z' WHERE user_id=?", (2,))
    bugun = datetime.strptime(kun, "%Y-%m-%d")
    for i in range(1, 7):
        sql("INSERT INTO sandiq (user_id, kun, done, bosqich, ochildi) VALUES (2, ?, '[]', 2, 'x')",
            ((bugun - timedelta(days=i)).strftime("%Y-%m-%d"),))
    d = await ask(2)
    check("6 kunlik ketma-ketlik, bugun katta sandiq", d["streak"] == 6 and d["big"] is True)
    sql("UPDATE sandiq SET done=? WHERE user_id=2 AND kun=?", (json.dumps(kodlar), kun))
    sql("INSERT OR IGNORE INTO sandiq (user_id, kun, done) VALUES (2, ?, ?)", (kun, json.dumps(kodlar)))
    g0 = sql("SELECT galleons FROM users WHERE user_id=2")[0][0]
    d = await ask(2, open=True)
    check("7-kun: +1 va +3 galleon", d["reward"]["gal"] == 4 and d["reward"]["big"] and d["streak"] == 7
          and sql("SELECT galleons FROM users WHERE user_id=2")[0][0] - g0 == 4)

    aylana = [hpsandiq.kun_kartasi((datetime(2026, 10, 5) + timedelta(days=i)).strftime("%Y-%m-%d")) for i in range(48)]
    check("24 kunda 24 xil kartochka, keyingi aylanada yana hammasi",
          len(set(aylana[:24])) == 24 and len(set(aylana[24:])) == 24 and set(aylana[:24]) == set(hpsandiq.KARTALAR))

    # Kun o'tkazib yuborilsa - noldan
    await hpcup.touch_user(3, "Nevill")
    await hpcup.set_house(3, "gryffindor")
    sql("UPDATE users SET sorted_at='2026-10-01T00:00:00Z' WHERE user_id=?", (3,))
    for i in (2, 3, 4):
        sql("INSERT INTO sandiq (user_id, kun, done, bosqich, ochildi) VALUES (3, ?, '[]', 2, 'x')",
            ((bugun - timedelta(days=i)).strftime("%Y-%m-%d"),))
    check("kecha o'tkazib yuborilgan - ketma-ketlik 0", (await ask(3))["streak"] == 0)

    # ---------- YANGI RO'YXAT (2026-10-12 dan): 2 yengil + 3 o'rtacha + 1 qiyin ----------
    hpsandiq.YANGI_DAN = "2000-01-01"
    import hpdars, hpduel, hpissiq, hpqoriq
    for m in (hpdars, hpduel, hpissiq, hpqoriq):
        try:
            m._init()
        except Exception:
            pass
    check("25-oktabrdan «rekordni yangilang» qiyin vazifalarda yo'q, 24-oktabr o'zgarmadi",
          all("rek_yangi" not in hpsandiq.kun_topshiriqlari("2026-%s" % k) for k in ("10-25", "10-26", "10-27", "10-28", "10-29", "11-01", "11-07"))
          and hpsandiq.kun_topshiriqlari("2026-10-24")[-1] == "rek_yangi")
    tur = lambda k: [1 if x in hpsandiq.OSON else 3 if x in hpsandiq.QIYIN else 2 for x in hpsandiq.kun_topshiriqlari(k)]
    check("yangi ro'yxat: har kuni 2 yengil, 3 o'rtacha, 1 qiyin; takrorsiz", all(tur("2026-10-%02d" % d_) == [1, 1, 2, 2, 2, 3]
          and len(set(hpsandiq.kun_topshiriqlari("2026-10-%02d" % d_))) == 6 for d_ in range(12, 32)))
    check("yangi ro'yxatda «sahifani och» vazifalari va majburiy tarix bellashuvi yo'q",
          not any(x in ("daily", "owl", "cup", "house", "music") for d_ in range(12, 32) for x in hpsandiq.kun_topshiriqlari("2026-10-%02d" % d_)))
    await hpcup.touch_user(7, "Luna")
    await hpcup.set_house(7, "ravenclaw")
    sql("UPDATE users SET sorted_at='2026-10-01T00:00:00Z' WHERE user_id=?", (7,))
    kun = hpcup.today_tk()
    hpsandiq.kun_topshiriqlari = lambda k: ["parvarish", "chat", "dars", "bell3", "duel", "bell_top"]
    d = await ask(7)
    kod7 = [x["code"] for x in d["tasks"]]
    check("o'simligi ham, maxluqi ham yo'q odamga «parvarish» o'rniga boshqa yengil vazifa", "parvarish" not in kod7 and "share" in kod7 and d["tasks"][0]["tier"] == 1 and d["tasks"][5]["tier"] == 3)
    sql("INSERT INTO issiq (user_id, kod, olgan, sugorildi, oxirgi) VALUES (7,'mandragora',?,1,NULL)", (kun,))
    d = await ask(7)
    check("o'simligi bor odamda «parvarish» bor, hali bajarilmagan", d["tasks"][0]["code"] == "parvarish" and not d["tasks"][0]["done"])
    d = await ask(7, task="parvarish")
    d = await ask(7, task="bell3")
    d = await ask(7, task="duel")
    d = await ask(7, task="bell_top")
    check("server ko'radigan vazifalarni ilova aytgani bilan sanalmaydi", d["n"] == 0)
    sql("UPDATE issiq SET oxirgi=? WHERE user_id=7", (kun,))
    d = await ask(7)
    check("bugun sug'ordi - «parvarish» bajarildi", d["tasks"][0]["done"] and d["n"] == 1)
    for i_, fan in enumerate(("tarix", "afsun")):
        sql("INSERT INTO dars_bellashuv (kun, dars, user_id, ms, vaqt) VALUES (?,?,7,?,?)", (kun, fan, 9000 + i_, "2026-10-12T05:00:00Z"))
    d = await ask(7)
    t7 = {x["code"]: x["done"] for x in d["tasks"]}
    check("ikki fanda bellashdi: «uch fanda» hali yo'q, lekin o'ntalikda - qiyin vazifa bajarildi", not t7["bell3"] and t7["bell_top"])
    sql("INSERT INTO dars_bellashuv (kun, dars, user_id, ms, vaqt) VALUES (?,?,7,?,?)", (kun, "iksir", 9500, "2026-10-12T05:00:00Z"))
    sql("INSERT INTO duel_oyin (user_id, daraja, jon, rjon, holat, hafta, vaqt) VALUES (7,1,0,3,'yutqazdi','2026-10-12',?)", (hpcup._utc_iso(hpcup.now_tk()),))
    d = await ask(7, task="chat")
    d = await ask(7, task="dars")
    check("uch fanda bellashdi, duel o'ynadi (yutqazsa ham), chat va dars - 6 / 6", d["n"] == 6 and d["can_open"])
    d = await ask(7, open=True)
    check("yangi ro'yxat bilan ham quti ochiladi: +10 ball, kartochka", d["opened"] and d["reward"]["ball"] == 10 and ball(7) == 10)
    # o'ntalikdan tashqarida
    await hpcup.touch_user(8, "Cho")
    await hpcup.set_house(8, "ravenclaw")
    sql("UPDATE users SET sorted_at='2026-10-01T00:00:00Z' WHERE user_id=?", (8,))
    for u_ in range(20, 31):
        await hpcup.touch_user(u_, "S%d" % u_)
        await hpcup.set_house(u_, "ravenclaw")
        sql("UPDATE users SET sorted_at='2026-10-01T00:00:00Z' WHERE user_id=?", (u_,))
        sql("INSERT INTO dars_bellashuv (kun, dars, user_id, ms, vaqt) VALUES (?,?,?,?,?)", (kun, "himoya", u_, 1000 + u_, "2026-10-12T05:00:00Z"))
    sql("INSERT INTO dars_bellashuv (kun, dars, user_id, ms, vaqt) VALUES (?,?,8,?,?)", (kun, "himoya", 99999, "2026-10-12T05:00:00Z"))
    sql("INSERT INTO duel_oyin (user_id, daraja, jon, rjon, holat, hafta, vaqt) VALUES (8,1,0,3,'yutqazdi','2026-10-12',?)", (hpcup._utc_iso(hpcup.now_tk()),))
    hpsandiq.kun_topshiriqlari = lambda k: ["chat", "share", "dars", "bell3", "duel", "duel_yut"]
    d = await ask(8)
    t8 = {x["code"]: x["done"] for x in d["tasks"]}
    check("duelda yutqazgan: «duel o'ynash» bor, «duelda yutish» yo'q", t8["duel"] and not t8["duel_yut"])
    hpsandiq.kun_topshiriqlari = lambda k: ["chat", "share", "dars", "bell3", "duel", "bell_top"]
    sql("DELETE FROM sandiq WHERE user_id=8")
    d = await ask(8)
    check("o'n birinchi o'rinda - o'ntalik vazifasi bajarilmagan", not {x["code"]: x["done"] for x in d["tasks"]}["bell_top"])

    # ---------- BIRINCHI KUN: yangi o'quvchiga birinchi qutisigacha eng sodda vazifalar ----------
    await hpcup.touch_user(40, "Luna")
    await hpcup.set_house(40, "ravenclaw")                      # sorted_at - hozir (yangi o'quvchi)
    d = await ask(40)
    check("yangi o'quvchi: birinchi kunlik sodda ro'yxat, hammasi yengil", d["first"] and [x["code"] for x in d["tasks"]] == list(hpsandiq.BIRINCHI)
          and all(x["tier"] == 1 for x in d["tasks"]))
    for k_ in ("chat", "dars", "kitob", "music", "house"):
        d = await ask(40, task=k_)
    sql("INSERT OR REPLACE INTO dars_bellashuv (kun, dars, user_id, ms, vaqt) VALUES (?,?,40,?,?)", (d["kun"], "tarix", 9000, "2026-10-12T05:00:00Z"))
    d = await ask(40)
    check("birinchi kun: tarix bellashuvi server o'zi ko'radi, 6 / 6", d["n"] == 6 and d["can_open"])
    d = await ask(40, open=True)
    check("birinchi kun: quti ochiladi, ochilgan kun oxirigacha ro'yxat o'zgarmaydi", d["opened"] and d["first"] and d["n"] == 6)
    sql("UPDATE sandiq SET kun='2000-01-01' WHERE user_id=40")
    d = await ask(40)
    check("ertasiga - odatdagi ro'yxat", not d["first"])
    await hpcup.touch_user(41, "Din")
    await hpcup.set_house(41, "gryffindor")
    sql("UPDATE users SET sorted_at='2026-10-01T00:00:00Z' WHERE user_id=41")
    check("eski o'quvchi (kurslardan oldin saralangan) - odatdagi ro'yxat", not (await ask(41))["first"])

    # ---------- BIR VAQTDA ikki topshiriq: ikkala belgi ham saqlanadi (done butun ro'yxat bo'lib yoziladi) ----------
    import threading
    hpsandiq.kun_topshiriqlari = lambda k: ["chat", "share", "chess", "rek", "kitob", "duel_yut"]
    yoqoldi = 0
    for i in range(20):
        sql("DELETE FROM sandiq WHERE user_id=41")
        hpsandiq._ish(41)                                       # qator bor, bo'sh
        darvoza, xatolar = threading.Barrier(2), []
        def belgila(kod):
            try:
                darvoza.wait()
                hpsandiq._ish(41, kod)
            except Exception as e:
                xatolar.append(e)
        ip = [threading.Thread(target=belgila, args=(k_,)) for k_ in ("chat", "share")]
        for t_ in ip: t_.start()
        for t_ in ip: t_.join()
        bor_ = json.loads(sql("SELECT done FROM sandiq WHERE user_id=41")[0][0])
        yoqoldi += xatolar != [] or set(bor_) != {"chat", "share"}
    check("bir vaqtda yuborilgan ikki topshiriqning ikkalasi ham saqlanadi", yoqoldi == 0)

    # ---------- Faqat holat so'ralsa bazaga yozilmaydi ----------
    asl_u, buyruq = hpcup._connect, []
    def kuzat():
        c_ = asl_u()
        c_.set_trace_callback(buyruq.append)
        return c_
    hpcup._connect = kuzat
    d = hpsandiq._ish(41)
    d2 = hpsandiq._ish(41, "chat")                              # allaqachon bajarilgan topshiriq
    hpcup._connect = asl_u
    hpcup._connect().set_trace_callback(None)
    check("o'zgarish bo'lmasa yozilmaydi, holat to'liq", d["n"] == 2 and d == d2
          and not [b for b in buyruq if b.split()[0].upper() in ("BEGIN", "INSERT", "UPDATE", "COMMIT")])


asyncio.run(amain())
print("O'tdi: %d, xato: %d" % (ok, fail))
sys.exit(1 if fail else 0)
