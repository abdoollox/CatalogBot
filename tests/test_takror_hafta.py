"""Hafta almashganda bir necha so'rov birga kelsa ham bitta yangi hafta ochiladi (2026-12-31 xatosi).

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import os
import sqlite3
import sys
import tempfile
import threading
import time
import types
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="hp-takror-")
DB = os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["HP_QUESTIONS_DIR"] = os.path.join(ROOT, "questions")
os.environ["BOT_TOKEN"] = "123456:TEST-token"
os.environ["ADMIN_IDS"] = "42"
sheets = types.ModuleType("sheets")
async def _none(*a, **k): return None
sheets.append_click = sheets.read_csv = _none
sys.modules["sheets"] = sheets

import hpcup, hpdars, hppochta   # noqa: E402

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)


def sql(q, a=()):
    c = sqlite3.connect(DB)
    try:
        r = c.execute(q, a).fetchall()
        c.commit()
        return r
    finally:
        c.close()


async def amain():
    yoq = os.path.join(TMP, "yoq.json")
    await hpcup.init(yoq)
    hpdars._init()
    for uid, uy in ((1, "gryffindor"), (2, "slytherin")):
        await hpcup.touch_user(uid, "Sehrgar %d" % uid)
        await hpcup.set_house(uid, uy)
    s = await hpcup.current_season()
    oxirgi = hpcup._parse_iso(s["ends_at"]).astimezone(hpcup.TASHKENT)
    kun = oxirgi.strftime("%Y-%m-%d")
    hpcup._award(2, "dars", "oldin", 12)
    # Yakshanba bellashuvi 1-o'quvchini g'olib qiladi: sovrin galleondan OLDIN yozilishi shart
    sql("INSERT INTO dars_bellashuv (kun, dars, user_id, ms, urinish) VALUES (?,'afsun',1,9000,1)", (kun,))
    sql("INSERT INTO dars_rekord (user_id, dars, hafta, ball) VALUES (1, 'himoya', '2026-10-05', 30)")
    sql("INSERT INTO dars_rekord (user_id, dars, hafta, ball) VALUES (1, 'uchish', '2026-10-05', 30)")

    asl = hpcup.now_tk
    hpcup.now_tk = lambda: oxirgi + timedelta(minutes=2)
    # Ilgak sekin ishlasin: to'qnashuv oynasi kengayadi
    asl_ilgak = list(hpcup.YOPISH_ILGAKLARI)
    hpcup.YOPISH_ILGAKLARI[:] = [lambda b: time.sleep(.4)] + asl_ilgak
    natija, xato, tosiq = [], [], threading.Barrier(12)

    def yur(i):
        try:
            tosiq.wait()
            if i % 3 == 0:
                hpcup._award(1, "sandiq", "yangi%d" % i, 1)
            elif i % 3 == 1:
                hpcup._cup_history()
            natija.append(hpcup._current_season()["id"])
        except Exception as e:
            xato.append(repr(e))
    ip = [threading.Thread(target=yur, args=(i,)) for i in range(12)]
    [t.start() for t in ip]
    [t.join(30) for t in ip]
    hpcup.YOPISH_ILGAKLARI[:] = asl_ilgak
    check("hech bir so'rov yiqilmadi/qotmadi %s" % xato, not xato and len(natija) == 12)
    check("hamma bitta haftani oldi", len(set(natija)) == 1 and natija[0] != s["id"])
    check("jami ikki hafta", len(sql("SELECT id FROM seasons")) == 2)
    check("bitta faol hafta", len(sql("SELECT id FROM seasons WHERE status='active'")) == 1)
    farq = sql("SELECT g.user_id, g.ball, (SELECT SUM(points) FROM points p WHERE p.user_id=g.user_id AND p.season_id=g.season_id) "
               "FROM galleon_mukofot g WHERE g.season_id=?", (s["id"],))
    check("galleon hamma ballardan hisoblandi %s" % farq, farq and all(a == b for _u, a, b in farq))
    check("yangi hafta ballari yangi haftada", len(sql("SELECT id FROM points WHERE source_ref LIKE 'yangi%' AND season_id=?", (natija[0],))) == 4)
    check("g'olib to'g'ri", sql("SELECT winner_house FROM seasons WHERE id=?", (s["id"],))[0][0] ==
          max((("gryffindor", 1), ("slytherin", 2)), key=lambda x: sql("SELECT COALESCE(SUM(points),0) FROM points WHERE user_id=? AND season_id=?", (x[1], s["id"]))[0][0])[0])

    # Eski takrorlarni tozalash (jonli bazadagi holat)
    hppochta._ulan().close()
    sql("DROP INDEX idx_seasons_faol")
    yangi = natija[0]
    h = sql("SELECT starts_at, ends_at FROM seasons WHERE id=?", (yangi,))[0]
    e = sql("SELECT starts_at, ends_at FROM seasons WHERE id=?", (s["id"],))[0]
    sql("INSERT INTO seasons (id, starts_at, ends_at, status) VALUES (101,?,?,'active')", h)
    sql("INSERT INTO seasons (id, starts_at, ends_at, status) VALUES (102,?,?,'closed')", e)
    for q in ("102", str(s["id"])):
        sql("INSERT INTO pochta (user_id, tur, qadam, n, yaratildi, matn) VALUES (1,'kubok',?,1,'2026','{}')", (q,))
    ball = sql("SELECT COUNT(*), SUM(points) FROM points")
    await hpcup.init(yoq)
    check("takrorlar ketdi, haqiqiylari qoldi", [r[0] for r in sql("SELECT id FROM seasons ORDER BY id")] == [s["id"], yangi])
    check("nusxasi saqlandi", [r[0] for r in sql("SELECT id FROM seasons_takror ORDER BY id")] == [101, 102])
    check("ballar o'zgarmadi", ball == sql("SELECT COUNT(*), SUM(points) FROM points"))
    check("faqat bo'sh xat yashirildi", [r[0] for r in sql("SELECT qadam FROM pochta WHERE tur='kubok' AND ochirildi IS NULL")] == [str(s["id"])])
    check("tarixda raqamlar ketma-ket", [x["number"] for x in (await hpcup.cup_history())["seasons"]] == [2, 1])
    await hpcup.init(yoq)
    check("qayta ishga tushganda o'zgarmaydi", len(sql("SELECT id FROM seasons")) == 2)
    hpcup.now_tk = asl
    print("TAKROR HAFTA: %d o'tdi, %d yiqildi" % (ok, fail))
    return fail


sys.exit(1 if asyncio.run(amain()) else 0)
