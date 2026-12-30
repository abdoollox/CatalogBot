"""Ulanishlar hovuzi (hpcup._connect): qayta ishlatish, bekor qilish, oqimlar va migratsiyadan keyingi holat.

    python tests/run_all.py
"""
import asyncio
import os
import sqlite3
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="hp-hovuz-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")

import hpcup   # noqa: E402

ok = fail = 0


def check(nom, shart):
    global ok, fail
    if shart:
        ok += 1
    else:
        fail += 1
        print("XATO:", nom)


def soni(conn):
    return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


asyncio.run(hpcup.init(os.path.join(TMP, "yoq.json")))

a = hpcup._connect()
check("tashqi kalitlar yoqiq", a.execute("PRAGMA foreign_keys").fetchone()[0] == 1)
b = hpcup._connect()
check("ichma-ich ochilsa - boshqa ulanish", a is not b)
a.execute("INSERT INTO users (user_id, created_at) VALUES (1, 'x')")
a.close()                                   # commit yo'q
b.close()
c = hpcup._connect()
check("ulanish qayta ishlatiladi", c is a or c is b)
check("commit qilinmagan yozuv bekor bo'ladi", soni(c) == 0 and not c.in_transaction)
c.row_factory = None
c.close()
c.close()                                   # ikki marta yopilsa ham bitta nusxa turadi
d, e = hpcup._connect(), hpcup._connect()
check("ikki marta yopilgan ulanish ikki egaga berilmaydi", d is not e)
check("qator turi asliga qaytadi", d.execute("SELECT 1 AS n").fetchone()["n"] == 1)
d.close()
e.close()

boshqa = []
t = threading.Thread(target=lambda: boshqa.append(hpcup._connect()))
t.start()
t.join()
check("har oqimning o'z ulanishi", boshqa[0] is not d and boshqa[0] is not e)

ulanishlar = [hpcup._connect() for _ in range(6)]
for x in ulanishlar:
    x.close()
check("bo'sh ulanishlar soni cheklangan", len(hpcup._oqim.bosh) == hpcup.HOVUZ)
yopiq = 0
for x in ulanishlar:
    try:
        sqlite3.Connection.execute(x, "SELECT 1")
    except sqlite3.ProgrammingError:
        yopiq += 1
check("ortig'i haqiqatan yopiladi", yopiq == 6 - hpcup.HOVUZ)

# Bir vaqtda yozish: hech narsa yo'qolmaydi, baza butun
xato = []


def yoz(k):
    try:
        for i in range(60):
            hpcup._award(1000 + k, "dars", "s:%d" % i, 1)
            hpcup._leaderboard(1)
    except Exception as ex:
        xato.append(ex)


oqimlar = [threading.Thread(target=yoz, args=(k,)) for k in range(6)]
[x.start() for x in oqimlar]
[x.join() for x in oqimlar]
conn = hpcup._connect()
check("olti oqim yozdi - xato yo'q, hammasi joyida",
      not xato and conn.execute("SELECT COUNT(*) FROM points").fetchone()[0] == 360)
check("baza butun", conn.execute("PRAGMA quick_check").fetchone()[0] == "ok")
conn.close()

# Boshqa baza yo'li: eski ulanish ishlatilmaydi
hpcup.DB_PATH = os.path.join(TMP, "ikkinchi.db")
conn = hpcup._connect()
check("yo'l o'zgarsa yangi baza ochiladi", conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0)
conn.close()

print("Hovuz: %d ta tekshiruv o'tdi, %d ta xato" % (ok, fail))
sys.exit(1 if fail else 0)
