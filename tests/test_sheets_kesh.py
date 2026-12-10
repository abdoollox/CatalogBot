"""Kuzatuv paneli keshi (sheets.py): faqat yangi qatorlar olinadi, bo'laklab qayta qurish, gzip.

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import csv
import gzip
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="hp-sheets-")
os.environ["SHEET_ID"] = ""
os.environ["SHEETS_CACHE"] = os.path.join(TMP, "logs_cache.csv")

import sheets   # noqa: E402

ok = fail = 0


def check(nom, shart):
    global ok, fail
    if shart:
        ok += 1
    else:
        fail += 1
        print("XATO:", nom)


class Jadval:
    """gspread Worksheet o'rniga: get("A5:G9") / get("A5:G")."""
    def __init__(self, rows, grid=None):
        self.rows, self.grid, self.sorovlar = rows, grid, []

    def get(self, rng):
        self.sorovlar.append(rng)
        a, b = rng.split(":")
        a = int(a[1:])
        b = b.lstrip("ABCDEFG")
        b = int(b) if b else len(self.rows)
        if self.grid and b > self.grid:
            raise Exception("APIError: Range ('Logs'!%s) exceeds grid limits. Max rows: %d" % (rng, self.grid))
        # Sheets kabi: qatorlar oxiridagi bo'sh kataklar qaytarilmaydi
        out = []
        for r in self.rows[a - 1:b]:
            r = list(r)
            while r and r[-1] == "":
                r.pop()
            out.append(r)
        return out


def qator(i):
    return [str(1000 + i), "Ism, %d" % i, "@u%d" % i, "start", "2026-12-10 10:00:%02d" % (i % 60), "", "10/12"]


def fayl():
    with open(sheets.CACHE_FILE, encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


async def main():
    sheets.PAGE = 7
    bosh = [["User ID", "Nickname", "Username", "Kino ID va Til", "Bosilgan Vaqt", "Toshkent", ""]]
    rows = bosh + [qator(i) for i in range(1, 30)]
    j = Jadval(rows, grid=30)
    sheets._ws = j

    # 1) kesh yo'q -> bo'laklab qayta quriladi (grid chegarasidagi xato ham)
    gz = await sheets._refresh()
    check("qayta qurish: qatorlar soni", fayl() == [sheets._norm(r) for r in rows])
    check("bo'laklab olindi", len(j.sorovlar) >= 4)
    check("gzip ochiladi va fayl bilan bir xil",
          gzip.decompress(gz) == open(sheets.CACHE_FILE, "rb").read())
    check("vergulli ism to'g'ri saqlandi", fayl()[5][1] == "Ism, 5")
    check("bo'sh oxirgi katak saqlandi", len(fayl()[0]) == 7)

    # 2) yangi qatorlar -> faqat ular olinadi
    for i in range(30, 45):
        rows.append(qator(i))
    j.grid = 50
    j.sorovlar = []
    await sheets._refresh()
    check("yangi qatorlar qo'shildi", fayl() == [sheets._norm(r) for r in rows])
    check("eski qatorlar qayta olinmadi", all(not s.startswith("A1:") for s in j.sorovlar))
    check("birinchi so'rov - oxirgi qatorni tekshirish", j.sorovlar[0] == "A30:G30")

    # 3) yangi qator yo'q
    j.sorovlar = []
    await sheets._refresh()
    check("o'zgarishsiz", len(fayl()) == len(rows) and len(j.sorovlar) <= 3 and all(not s.startswith("A1:") for s in j.sorovlar))

    # 4) jadval qo'lda o'zgartirilgan -> qaytadan quriladi
    rows[10] = qator(99)
    del rows[20]
    await sheets._refresh()
    check("mos kelmasa qayta qurildi", fayl() == [sheets._norm(r) for r in rows])

    # 5) bot qayta ishga tushdi: xotira bo'sh, fayldan sanaladi
    sheets._cache.update({"n": None, "last": None, "gz": None, "at": 0.0})
    rows.append(qator(77))
    await sheets._refresh()
    check("qayta ishga tushgandan keyin davom etdi", fayl() == [sheets._norm(r) for r in rows])

    # 6) Google xato bersa - eski nusxa qoladi
    class Buzuq:
        def get(self, rng):
            raise Exception("tarmoq uzildi")
    oldin = open(sheets.CACHE_FILE, "rb").read()
    sheets._ws = Buzuq()
    gz = await sheets._refresh()
    check("xatoda fayl buzilmadi", open(sheets.CACHE_FILE, "rb").read() == oldin)
    check("xatoda eski gzip beriladi", gz is not None and gzip.decompress(gz) == oldin)

    # 7) read_gz: eskirgan bo'lsa ham darhol javob, read_csv matn qaytaradi
    sheets._ws = None
    sheets._cache["at"] = 0.0
    check("read_gz javob beradi", gzip.decompress(await sheets.read_gz()) == oldin)
    check("read_csv matn", (await sheets.read_csv()).startswith("User ID,"))


asyncio.run(main())
print("=" * 40)
print("sheets keshi: %d to'g'ri, %d xato" % (ok, fail))
sys.exit(1 if fail else 0)
