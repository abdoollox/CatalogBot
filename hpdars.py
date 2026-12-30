# -*- coding: utf-8 -*-
"""Darslar (egasi, 2026-10-07): Xogvarts sahifasida kunlik savol o'rnida fanlar bo'limi.

Faqat SARALANGANLARGA. Ikki qism (egasi, 2026-10-07 kechqurun: mashq - ballsiz va cheklovsiz, ball - faqat bellashuvdan):

1) DARSLAR (mashq) - har fanda DARS_SONI ta dars (bosqich). Har odam o'z bosqichida: keyingi darsni o'tsa
     bosqichi +1. Kunlik chegara YO'Q, ball BERILMAYDI - xohlagancha o'tadi, o'tilganini qayta o'ynay oladi.
     Mavzu va qiyinlik dars raqamiga bog'liq (ilova hisoblaydi):
       afsun - 12 afsun x 2 aylana; iksir - 12 damlama x 2 aylana;
       tarix - Sehrgarlik tarixi: 46 dars; har darsda 6 yangi + 2 takror savol (277 ta savol havzasidan,
               avval filmlar tartibida), HAMMASIGA to'g'ri javob berilsa dars o'tadi (2026-10-08).

2) BELLASHUV (musobaqa) - kuniga bitta topshiriq HAMMAGA BIR XIL (sana bo'yicha), kim tezroq va xatosiz.
     Vaqtni SERVER o'lchaydi ({start} -> {finish}); har xato +3 soniya. Kuniga 3 urinish, eng yaxshisi hisob.
     tarix bellashuvi - 10 ta savol: javoblarni SERVER tekshiradi (to'g'ri javob ilovaga yuborilmaydi).
     Kun tugagach (keyingi kun birinchi so'rovda) eng yaxshilarga ball: 1-o'rin +5, 2-o'rin +3, 3-o'rin +2,
     4-10-o'rinlar +1 (2026-11-01 gacha +15, +10, +7, +3). Ball kubokka 'dars' manbasi bo'lib yoziladi (ref "m:afsun:2026-10-08").

Kunlik savol ilovadan OLIB TASHLANDI (egasi, 2026-10-07): Shokolad qurbaqaning birinchi topshirig'i endi
tarix bellashuvida qatnashish (hpsandiq._daily_bajarildi). Server tomonda kunlik savol kodi turibdi (eski nusxalar uchun).
Kun - Toshkent vaqti. Qolgan fanlar ilovada "Tez orada" - qo'shilganda DARSLAR ga yoziladi.

API: POST /api/dars
  {}                                     -> holat (bosqichlar, bellashuv jadvali, kechagi g'oliblar)
  {done: "afsun", level: 7}              -> 7-dars o'tildi (faqat navbatdagi dars bosqichni oshiradi)
  {quiz: 7, lang: "uz"}                  -> tarix 7-darsining savollari (to'g'ri javobi bilan - mashq)
  {start: "afsun"}                       -> bellashuv urinishi boshlandi (tarixda - savollar qaytadi)
  {finish: "afsun", xato: 2}             -> bellashuv urinishi tugadi
  {finish: "tarix", answers: [1,0,3,2,1]} -> tarix: javoblar, xatoni server sanaydi
"""

import asyncio
import hashlib
import datetime as _dt
import json
import logging
import os
import random
import sqlite3
import time
from datetime import timedelta

from aiohttp import web

import hpcup
import hpdokon
import hpsandiq

_cfg = {}
_kesh = {}                     # uid -> (vaqt, oxirgi holat javobi - tayyor JSON matni)
KESH_S = 5

DARS_SONI = 24                 # fanda nechta dars (bosqich); tarixda ko'proq - dars_soni() ga qarang
DARSLAR = {
    "tarix": {"items": ()},
    "afsun": {"items": ("lumos", "leviosa", "alohomora", "expelliarmus", "accio", "protego",
                        "incendio", "reparo", "stupefy", "aguamenti", "nox", "patronum",
                        "petrificus", "impedimenta", "riddikulus", "finite", "reducto", "diffindo",
                        "episkey", "silencio", "engorgio", "reducio", "colloportus", "obliviate")},
    "iksir": {"items": ("boils", "forget", "shrink", "antidote", "wiggenweld", "uyqu",
                        "skelegro", "living", "wit", "peace", "polyjuice", "felix")},
    # Qora kuchlardan himoya (2026-10-08): xavflar; bellashuvda shu kungi xavfdan to'lqinlar tartibi yasaladi (ilovada)
    "himoya": {"items": ("dementor", "boggart", "curse", "duelist", "dark", "troll",
                         "fire", "pixies", "inferi", "spider", "rock", "attacker")},
    # Uchish darsi (2026-10-08): bellashuv yo'nalishlari - nomdan urug' olinadi, halqalar tartibi ilovada yasaladi
    "uchish": {"items": ("y1", "y2", "y3", "y4", "y5", "y6", "y7", "y8", "y9", "y10", "y11", "y12")},
    # Sehrli maxluqlar parvarishi (2026-10-08): bellashuvda kartalar joylashuvi shu nomdan (urug') yasaladi
    "maxluq": {"items": ("m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m9", "m10", "m11", "m12")},
    # Astronomiya (2026-10-08): bellashuv savollari (burilgan turkumni tanish) shu nomdan (urug') yasaladi
    "astro": {"items": ("a1", "a2", "a3", "a4", "a5", "a6", "a7", "a8", "a9", "a10", "a11", "a12")},
    # O'simlikshunoslik (2026-10-08): bellashuvda ehtiyojlar tartibi shu nomdan (urug') yasaladi
    "osimlik": {"items": ("o1", "o2", "o3", "o4", "o5", "o6", "o7", "o8", "o9", "o10", "o11", "o12")},
    # Transfiguratsiya (2026-10-08): bellashuv savollari (afsun qoidasini topish) shu nomdan (urug') yasaladi
    "trans": {"items": ("t1", "t2", "t3", "t4", "t5", "t6", "t7", "t8", "t9", "t10", "t11", "t12")},
}
# Afsunlar (egasi, 2026-10-08): 24 afsun, 48 dars - 1-24 o'rganish, 25-36 vaziyat (afsunni o'zi topadi),
# 37-48 ketma-ket uch afsun (tartib ilovada: js/09-darslar.js afPlan). 2026-10-08 gacha 12 afsun edi:
# bellashuv mavzusi o'sha kunlar uchun eski ro'yxatdan (jadval o'zgarmasin).
AFSUN_DARS = 48
# Damlamalar (o'zbekcha nomi 2026-10-08 dan; kodda "iksir"): 12 damlama x 3 bosqich - oddiy, ko'proq masalliq,
# imtihon (retsept o'zi yopiladi). Tartib ilovada: js/09-darslar.js IK_BOSQ.
IKSIR_DARS = 36
HIMOYA_DARS = 36               # tartib ilovada: js/09-darslar.js hmPlan
UCHISH_DARS = 36               # js/09-darslar.js uchPlan
MAXLUQ_DARS = 36               # js/09-darslar.js mxPlan
ASTRO_DARS = 36                # js/09-darslar.js ylPlan
OSIMLIK_DARS = 36              # js/09-darslar.js osPlan
TRANS_DARS = 36                # js/09-darslar.js tfPlan
AFSUN_ESKI = 12
# Sehrgarlik tarixi darslari (egasi, 2026-10-08: bir kunda 4 kishi 24 darsni tugatdi - dars ko'proq, darsda savol
# ko'proq bo'lsin va HAMMA savolga to'g'ri javob bergan odamgina keyingi darsga o'tsin):
#   har darsda TARIX_DARS ta YANGI savol + TARIX_TAKROR ta oldingi darslardan takror (1-darsda takror yo'q);
#   darslar soni = havzadagi savollar // TARIX_DARS (277 savol -> 46 dars); o'tish - hammasi to'g'ri.
TARIX_DARS = 6
TARIX_TAKROR = 2
TARIX_ESKI_DARS = 4            # 2026-10-08 gacha darsda 4 savol edi (bosqichlarni ko'chirish uchun)
TARIX_BELL = 10                # tarix bellashuvida nechta savol (egasi, 2026-10-07: 5 ta kam, kamida 10)
TARIX_BELL_ESKI = 5            # 2026-10-07 gacha (o'sha kunning jadvali 5 savol bilan to'plangan)
BOSHI = (2026, 10, 7)
URINISH = 3                    # bellashuvda kuniga nechta urinish
XATO_MS = 3000                 # har xato uchun jarima
ENG_KAM_MS = 1500              # bundan tez natija bo'lmaydi (soxta so'rovdan himoya)
ENG_KOP_MS = 5 * 60 * 1000     # bundan uzoq urinish hisobga olinmaydi
# Ilova o'z soati bilan o'lchagan vaqtni ham yuboradi (cms). Server vaqtiga internet kechikishi (boshlash javobi
# kelguncha va natija yetib borguncha) qo'shiladi - sekin aloqada 1-3 s. Chat tahlili (2026-10-23): «eng yaxshi
# urinishim tasdiqlanmadi». Endi ilova vaqti olinadi, lekin server o'lchaganidan ko'pi bilan shuncha kam bo'la oladi:
KECHIKISH_MS = 2000
# Egasi, 2026-11-01: kunlik bellashuv kubokni haddan tashqari hal qilardi (haftalik ballarning 34-42 %), ballar uch baravar kam.
# Yangi qiymat 2-noyabr bellashuvidan; 1-noyabr bellashuvi va shu kungacha berilgan ballar o'zgarmaydi.
SOVRIN_ESKI, SOVRIN_10_ESKI = (15, 10, 7), 3
SOVRIN = (5, 3, 2)             # 1-3 o'rinlar
SOVRIN_10 = 1                  # 4-10 o'rinlar
SOVRIN_DAN = "2026-11-02"
# Tarix bellashuvida xato jarimasi kattaroq (chat tahlili, 2026-10-23: «to'g'ri javob muhim emas, tez bosish muhim —
# hammasini noto'g'ri bossa ham 24 soniya» - 3 s jarima tavakkal bosishni foydali qilib qo'ygan edi). Bugungi bellashuv
# boshlangan qoidada tugashi uchun - shu kundan. Do'kondagi eslatgich jarimani shu nisbatda kamaytiradi.
TARIX_XATO_MS = 10000
TARIX_XATO_DAN = "2026-10-24"
TOP_N = 10


def _init():
    hpdokon._init()                              # do'kon jadvallari (jihoz/damlama) shu modulda ham ishlatiladi
    conn = hpcup._connect()
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS dars_daraja ("
                     " user_id INTEGER NOT NULL, dars TEXT NOT NULL, daraja INTEGER NOT NULL DEFAULT 0,"
                     " kun TEXT, PRIMARY KEY (user_id, dars))")
        conn.execute("CREATE TABLE IF NOT EXISTS dars_bellashuv ("
                     " kun TEXT NOT NULL, dars TEXT NOT NULL, user_id INTEGER NOT NULL,"
                     " ms INTEGER, xato INTEGER NOT NULL DEFAULT 0, urinish INTEGER NOT NULL DEFAULT 0,"
                     " boshladi REAL, vaqt TEXT, PRIMARY KEY (kun, dars, user_id))")
        # Dars bahosi (1-5; ilova qo'yadi, eng yaxshisi saqlanadi) - «Qobiliyatlar» boshqalarga ham ko'rinishi uchun (2026-10-08)
        conn.execute("CREATE TABLE IF NOT EXISTS dars_baho ("
                     " user_id INTEGER NOT NULL, dars TEXT NOT NULL, daraja INTEGER NOT NULL, baho INTEGER NOT NULL,"
                     " PRIMARY KEY (user_id, dars, daraja))")
        # Rekord («kim uzoqqa boradi», egasi g'oyasi, 2026-10-08): xatosiz eng uzoq natija, hafta bo'yicha (dushanba sanasi)
        conn.execute("CREATE TABLE IF NOT EXISTS dars_rekord ("
                     " user_id INTEGER NOT NULL, dars TEXT NOT NULL, hafta TEXT NOT NULL, ball INTEGER NOT NULL, vaqt TEXT,"
                     " PRIMARY KEY (user_id, dars, hafta))")
        # Rekordlar fan bo'yicha o'qiladi, asosiy kalit esa user_id dan boshlanadi
        conn.execute("CREATE INDEX IF NOT EXISTS dars_rekord_fan ON dars_rekord (dars, user_id, ball, vaqt)")
        conn.execute("CREATE TABLE IF NOT EXISTS dars_eslatma ("
                     " user_id INTEGER NOT NULL, tur TEXT NOT NULL, vaqt TEXT NOT NULL, PRIMARY KEY (user_id, tur))")
        # O'quvchi bo'yicha qidiruv (kurs, nishonlar, eslatmalar): asosiy kalit kun dan boshlanadi - butun jadval o'qilardi
        conn.execute("CREATE INDEX IF NOT EXISTS dars_bell_odam ON dars_bellashuv (user_id, dars, ms, xato, kun)")
        conn.execute("CREATE TABLE IF NOT EXISTS dars_yakun ("
                     " kun TEXT NOT NULL, dars TEXT NOT NULL, vaqt TEXT NOT NULL, PRIMARY KEY (kun, dars))")
        conn.commit()
        # Bir martalik ko'chirish (2026-10-08): tarix darsi 4 savoldan 6 savolga o'tdi. Eski N-dars = N*4 savol
        # ko'rilgan, yangi hisobda bu N*4 // 6 dars (24-dars -> 16-dars): odam ko'rmagan savollari o'tilgan
        # bo'lib qolmasin. Belgi dars_yakun da ("migr", "tarix-6") - ikkinchi marta ishlamaydi.
        cur = conn.execute("INSERT OR IGNORE INTO dars_yakun (kun, dars, vaqt) VALUES ('migr', 'tarix-6', ?)",
                           (hpcup._utc_iso(hpcup.now_tk()),))
        if cur.rowcount > 0:
            conn.execute("UPDATE dars_daraja SET daraja = daraja * ? / ? WHERE dars = 'tarix'",
                         (TARIX_ESKI_DARS, TARIX_DARS))
        # Bir martalik ko'chirish (2026-10-08): afsunlarda 13-24-darslar eski 12 afsunning takrori edi, endi ular
        # YANGI afsunlar - o'rganilmagan afsun o'tilgan bo'lib qolmasin: 12 dan yuqori bosqich 12 ga tushadi.
        cur = conn.execute("INSERT OR IGNORE INTO dars_yakun (kun, dars, vaqt) VALUES ('migr', 'afsun-48', ?)",
                           (hpcup._utc_iso(hpcup.now_tk()),))
        if cur.rowcount > 0:
            conn.execute("UPDATE dars_daraja SET daraja = ? WHERE dars = 'afsun' AND daraja > ?", (AFSUN_ESKI, AFSUN_ESKI))
        conn.commit()
    finally:
        conn.close()


_savollar = None


def savollar():
    """Sehrgarlik tarixi savollari (questions/kino.json, 96 ta). Bir marta o'qiladi."""
    global _savollar
    if _savollar is None:
        try:
            with open(os.path.join(hpcup._questions_dir(), "kino.json"), encoding="utf-8") as f:
                _savollar = json.load(f)
        except Exception as e:
            logging.error("Tarix savollari o'qilmadi: %s", e)
            _savollar = []
    return _savollar


_bell_savollar = None


def bell_savollar():
    """Tarix BELLASHUVI uchun savollar havzasi: kino.json (96) + kunlik.json (120 - olib tashlangan kunlik savoldan)
    + tarix_savollar.json (kitoblar va sehrgarlar olami bo'yicha yangilari, 2026-10-08). Darslar faqat kino.json dan.
    Yangi savol qo'shish: tarix_savollar.json ga yozing (kalit takrorlanmasin) - kod o'zgarmaydi."""
    global _bell_savollar
    if _bell_savollar is None:
        hammasi = list(savollar())
        # tarix_savollar.json ATAYLAB questions/ papkasida EMAS: u papkani hpcup to'liq o'qiydi va faqat
        # "film"/"daily" turini taniydi - boshqa fayl kunlik savol yuklagichini buzadi (sinovlar ushlagan).
        for yol in (os.path.join(hpcup._questions_dir(), "kunlik.json"),
                    os.path.join(os.path.dirname(os.path.abspath(__file__)), "tarix_savollar.json")):
            fayl = os.path.basename(yol)
            try:
                with open(yol, encoding="utf-8") as f:
                    hammasi += [q for q in json.load(f) if q.get("uz") and isinstance(q.get("correct"), int)]
            except Exception as e:
                logging.error("Bellashuv savollari o'qilmadi (%s): %s", fayl, e)
        _bell_savollar = hammasi
    return _bell_savollar


def _savol(q, lang, javob, tartib=None):
    """Savol ilova uchun. JAVOB VARIANTLARI HAR SAFAR ARALASHTIRILADI (egasi, 2026-10-11: o'quvchilar javobni
    «ikkinchisi», «B» deb bir-biriga aytib berardi). tartib - variantlarning berilgan tartibi (bellashuvda, server o'zi eslab qoladi);
    berilmasa tasodifiy. javob=True bo'lsa to'g'ri javobning YANGI o'rni ham qaytadi."""
    t = q.get(lang) or q["uz"]
    n = len(t["a"])
    if tartib is None:
        tartib = list(range(n))
        random.shuffle(tartib)
    out = {"q": t["q"], "a": [t["a"][i] for i in tartib]}
    if javob:
        out["c"] = tartib.index(q["correct"])
    return out


def _bell_aralash(uid, kun, urinish, soni, variant=4):
    """Tarix bellashuvi: shu odamning shu urinishi uchun savollar tartibi va har savol variantlarining tartibi.
    Hech narsa saqlanmaydi - odam, kun va urinish raqamidan qayta hisoblanadi (boshlashda ham, tugatishda ham bir xil chiqadi).
    Har o'quvchida va har qayta urinishda BOSHQA tartib. Qaytaradi: (savollar tartibi, [har o'rin uchun variantlar tartibi])."""
    sir = hashlib.sha256(("bell|%s|%s|%s|%s" % (os.getenv("BOT_TOKEN", ""), uid, kun, urinish)).encode()).hexdigest()
    rnd = random.Random(sir)
    tartib = list(range(soni))
    rnd.shuffle(tartib)
    variantlar = []
    for _ in range(soni):
        v = list(range(variant))
        rnd.shuffle(v)
        variantlar.append(v)
    return tartib, variantlar


def _urinish(uid, dars, kun):
    conn = hpcup._connect()
    try:
        r = conn.execute("SELECT urinish FROM dars_bellashuv WHERE kun=? AND dars=? AND user_id=?", (kun, dars, uid)).fetchone()
        return int(r["urinish"] or 0) if r else 0
    finally:
        conn.close()


def dars_soni(dars):
    """Fanda nechta dars bor."""
    if dars == "tarix":
        return max(1, len(bell_savollar()) // TARIX_DARS)
    if dars == "afsun":
        return AFSUN_DARS
    if dars == "iksir":
        return IKSIR_DARS
    if dars == "himoya":
        return HIMOYA_DARS
    if dars == "uchish":
        return UCHISH_DARS
    if dars == "maxluq":
        return MAXLUQ_DARS
    if dars == "astro":
        return ASTRO_DARS
    if dars == "osimlik":
        return OSIMLIK_DARS
    if dars == "trans":
        return TRANS_DARS
    return DARS_SONI


def tarix_dars(daraja, lang):
    """N-darsning savollari (1 dan), to'g'ri javobi bilan: 6 ta yangi + 2 ta oldingi darslardan takror, aralash.
    Tartib doimiy (dars raqamiga bog'liq) - qayta urinishda savollar o'sha, faqat o'rni o'zgarmaydi."""
    s = bell_savollar()
    n = int(daraja)
    bosh = (n - 1) * TARIX_DARS
    idx = list(range(bosh, min(bosh + TARIX_DARS, len(s))))
    if bosh > 0:
        idx += random.Random("takror|%d" % n).sample(range(bosh), min(TARIX_TAKROR, bosh))
    random.Random("aralash|%d" % n).shuffle(idx)
    return [_savol(s[i], lang, True) for i in idx]


def tarix_bell(kun):
    """Shu kungi bellashuv savollari (bell_savollar() dagi indekslar) - hammaga bir xil.
    2026-10-08 gacha havza faqat kino.json edi (o'sha kunlar jadvali o'zgarmasin)."""
    s = bell_savollar() if kun >= "2026-10-09" else savollar()
    return random.Random("tarix|" + kun).sample(range(len(s)), min(tarix_soni(kun), len(s)))


def tarix_soni(kun):
    """Shu kungi tarix bellashuvida nechta savol."""
    return TARIX_BELL if kun >= "2026-10-08" else TARIX_BELL_ESKI


def kun_mavzusi(dars, kun):
    """Bellashuvning shu kungi mavzusi (hammaga bir xil): ro'yxat bo'yicha aylanadi."""
    y, m, d = (int(x) for x in kun.split("-"))
    n = max(0, (_dt.date(y, m, d) - _dt.date(*BOSHI)).days)
    items = DARSLAR[dars]["items"]
    if not items:
        return str(tarix_soni(kun))         # tarix: savollar soni (savollarning o'zi tarix_bell(kun) dan)
    if dars == "afsun" and kun < "2026-10-09":
        items = items[:AFSUN_ESKI]
    return items[n % len(items)]


def _kecha(kun):
    y, m, d = (int(x) for x in kun.split("-"))
    return (_dt.date(y, m, d) - timedelta(days=1)).strftime("%Y-%m-%d")


def _jadval(conn, kun, dars, limit=None):
    """Natijasi bor qatnashchilar, eng yaxshisidan: [(user_id, ms, xato, name, house)]."""
    sql = ("SELECT b.user_id, b.ms, b.xato, COALESCE(u.first_name, 'Sehrgar') AS name, u.house "
           "FROM dars_bellashuv b JOIN users u ON u.user_id = b.user_id "
           "WHERE b.kun=? AND b.dars=? AND b.ms IS NOT NULL AND u.house IS NOT NULL AND b.user_id > 0 "
           "ORDER BY b.ms ASC, b.vaqt ASC")
    rows = conn.execute(sql + (" LIMIT %d" % limit if limit else ""), (kun, dars)).fetchall()
    return rows


def sovrin_jadval(kun):
    """Shu kun bellashuvining ballari: (1-3 o'rinlar, 4-10 o'rinlar)."""
    return (SOVRIN, SOVRIN_10) if kun >= SOVRIN_DAN else (SOVRIN_ESKI, SOVRIN_10_ESKI)


def sovrin(orin, kun):
    """O'rin (1 dan) uchun qo'shimcha ball."""
    top, ten = sovrin_jadval(kun)
    if orin <= len(top):
        return top[orin - 1]
    return ten if orin <= TOP_N else 0


# Oxirgi marta qaysi kuni (va qachon) «yakunlanmagan kun yo'q» chiqqan: holat so'rovi (_ish) shunga qarab qayta
# tekshirmaydi. Gazeta va hafta yopilishi yakunla() ni to'g'ridan-to'g'ri chaqiradi - ular doim to'liq tekshiradi.
_yak = {"kun": None, "t": 0.0}
YAK_S = 600


def yakunla(bugun):
    """Tugagan kunlar bellashuvini yakunlaydi: g'oliblarga ball. Takror chaqirilsa - hech narsa qilmaydi."""
    conn = hpcup._connect()
    berish = []
    try:
        kunlar = conn.execute(
            "SELECT DISTINCT b.kun, b.dars FROM dars_bellashuv b "
            "WHERE b.kun < ? AND b.ms IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM dars_yakun y WHERE y.kun = b.kun AND y.dars = b.dars) "
            "ORDER BY b.kun DESC LIMIT 12", (bugun,)).fetchall()
        if not kunlar:
            _yak.update(kun=bugun, t=time.monotonic())
        for k in kunlar:
            # Avval belgi qo'yiladi: ikki so'rov bir vaqtda kelsa ham ball ikki marta ketmaydi
            cur = conn.execute("INSERT OR IGNORE INTO dars_yakun (kun, dars, vaqt) VALUES (?,?,?)",
                               (k["kun"], k["dars"], hpcup._utc_iso(hpcup.now_tk())))
            conn.commit()
            if cur.rowcount < 1:
                continue
            for i, r in enumerate(_jadval(conn, k["kun"], k["dars"], TOP_N)):
                berish.append((r["user_id"], "m:%s:%s" % (k["dars"], k["kun"]), sovrin(i + 1, k["kun"]), k["kun"]))
    except sqlite3.OperationalError as e:
        logging.error("Bellashuv yakunlanmadi: %s", e)
    finally:
        conn.close()
    for uid, ref, pts, kun in berish:
        if pts > 0:
            hpcup._award(uid, "dars", ref, pts, kun=kun)      # bellashuv kuni tushgan haftaga (yakshanba - o'sha hafta kubogiga)
    return len(berish)


def _ism(raw):
    """Jadval uchun ism: birinchi so'z. Ichida harf ham, raqam ham bo'lmasa ("." kabi) - "Sehrgar"."""
    raw = (raw or "").strip()
    if raw == hpcup.DIREKTOR_ISM:
        return raw
    soz = raw.split()[0][:20] if raw else ""
    return soz if any(ch.isalnum() for ch in soz) else "Sehrgar"


def _bellashuv(conn, uid, kun, dars):
    rows = _jadval(conn, kun, dars)
    top = [{"uid": r["user_id"], "name": _ism(r["name"]), "house": r["house"], "ms": r["ms"], "xato": r["xato"],
            "me": r["user_id"] == uid} for r in rows[:TOP_N]]
    orin = next((i + 1 for i, r in enumerate(rows) if r["user_id"] == uid), None)
    m = conn.execute("SELECT ms, xato, urinish FROM dars_bellashuv WHERE kun=? AND dars=? AND user_id=?",
                     (kun, dars, uid)).fetchone()
    # Kechagi natija
    kecha = _kecha(kun)
    krows = _jadval(conn, kecha, dars)
    korin = next((i + 1 for i, r in enumerate(krows) if r["user_id"] == uid), None)
    return {
        "item": kun_mavzusi(dars, kun), "top": top, "n": len(rows), "place": orin,
        "ms": m["ms"] if m else None, "tries": int(m["urinish"]) if m else 0, "max": URINISH,
        "prizes": {"top": list(sovrin_jadval(kun)[0]), "ten": sovrin_jadval(kun)[1]},
        "penalty": _jarima(conn, uid, dars, kun),
        "yesterday": {
            "top": [{"uid": r["user_id"], "name": _ism(r["name"]), "house": r["house"], "ms": r["ms"]}
                    for r in krows[:3]],
            "n": len(krows), "place": korin, "pts": sovrin(korin, kecha) if korin else 0,
        },
    }


def _holat(uid, kun):
    conn = hpcup._connect()
    try:
        out = {}
        dar = {r["dars"]: r for r in conn.execute(
            "SELECT dars, daraja FROM dars_daraja WHERE user_id=?", (uid,))}
        bah = {r["dars"]: r for r in conn.execute(
            "SELECT dars, COALESCE(SUM(baho),0) AS s, COUNT(*) AS n FROM dars_baho WHERE user_id=? GROUP BY dars", (uid,))}
        try:                                     # eng yaxshi rekord (bosh sahifadagi «N / 9 fanda» uchun)
            rek = {r["dars"]: r["b"] for r in conn.execute("SELECT dars, MAX(ball) AS b FROM dars_rekord WHERE user_id=? GROUP BY dars", (uid,))}
        except sqlite3.OperationalError:
            rek = {}
        for kod in DARSLAR:
            r = dar.get(kod)
            jami = dars_soni(kod)
            b = bah.get(kod)
            out[kod] = {"level": min(int(r["daraja"]) if r else 0, jami), "total": jami,
                        "gs": int(b["s"]) if b else 0, "gn": int(b["n"]) if b else 0,       # baholar yig'indisi va soni
                        "rek": int(rek.get(kod) or 0),
                        "contest": _bellashuv(conn, uid, kun, kod)}
        return out
    finally:
        conn.close()


# --- KURSLAR (egasi, 2026-10-11): fakultet aniqlangach bosh sahifa bir yo'la og'ir edi - bo'limlar bosqichma-bosqich ochiladi.
#   1-kurs (saralangan zahoti): Darslar va Umumiy xona
#   2-kurs (KURS_2 ta dars o'tgach): Bellashuv, Shokolad qurbaqa, kubok
#   3-kurs: Rekordlar, Qo'riqxona, Issiqxona - shart (egasi, 2026-10-11): har fandan KURS_3 tadan dars + kamida bitta
#           Shokolad qurbaqa kartasi (KURS_3_QURB) + to'qqiz fanning HAR BIRINING bellashuvida kamida bir marta qatnashgan
#   4-kurs (KURS_4 ta dars o'tgach): Maydon (Duel, Shaxmat, Viktorina) va Jadval
# Faqat ISH bilan ochiladi (kunlar bilan emas). KURS_ESKI dan oldin saralanganlar hech narsa yo'qotmaydi - ular 4-kursda.
# Bu faqat bosh sahifadagi ko'rinish (ilova qulflaydi); server hech narsani taqiqlamaydi.
KURS_2, KURS_3, KURS_4 = 3, 9, 15     # HAR FANDAN shuncha dars (egasi, 2026-10-11): 2-kursga 3, 3-kursga 9, 4-kursga 15 tadan
KURS_3_QURB = 1                       # 3-kurs uchun kamida shuncha Shokolad qurbaqa kartasi (egasi, 2026-10-11: «faqat 9 ta dars kamlik qiladi»)
KURS_ESKI = "2026-10-10T22:25:00Z"
# 5-7-kurslar (egasi, 2026-10-31; o'quvchilar: «zeriktim», «uroven qo'ysa bo'larkan»): bo'lim ochmaydi - kurs nomi va nishon beradi.
#   5-kurs: har fandan KURS_5 tadan dars; 6-kurs: haftalik turnirlarda KURS_6_G ta g'alaba; 7-kurs: hamma darslarni tugatish.
#   G'alaba: to'rli turnirda ball berilgan har uchrashuv (dastlabki bosqich ballsiz), poyga va viktorinada 1-o'rin (+30).
KURS_5, KURS_6_G = 24, 3


def turnir_galabalari(conn, uid):
    return int(conn.execute(
        "SELECT COUNT(*) FROM points WHERE user_id=? AND points > 0 AND (((source_ref LIKE 'duel:%' OR source_ref LIKE 'shaxmat:%' "
        "OR source_ref LIKE 'tosh:%' OR source_ref LIKE 'mjang:%') AND source_ref NOT LIKE '%:k') "
        "OR ((source_ref LIKE 'poyga:%' OR source_ref LIKE 'viktorina:%') AND points >= 30))", (int(uid),)).fetchone()[0] or 0)


def kurs(uid):
    """{n: 1..7, lessons: jami darslar, fans: fanlar soni, fan2/fan3/fan4: shartni bajargan fanlar, bell, need2/need3/need4,
    qurb: ochilgan qurbaqa kartalari, needq: KURS_3_QURB, bellf: bellashuvida qatnashgan fanlar soni, bellar: o'sha fanlar ro'yxati}.
    2-kurs - har fandan KURS_2 tadan dars; 3-kurs - har fandan KURS_3 tadan dars + qurbaqa kartasi + to'qqiz fan bellashuvi;
    4-kurs - 3-kurs shartlari + har fandan KURS_4 tadan dars."""
    conn = hpcup._connect()
    try:
        u = conn.execute("SELECT sorted_at FROM users WHERE user_id=?", (int(uid),)).fetchone()
        dar = {r["dars"]: int(r["daraja"] or 0) for r in conn.execute("SELECT dars, daraja FROM dars_daraja WHERE user_id=?", (int(uid),))}
        bell = conn.execute("SELECT 1 FROM dars_bellashuv WHERE user_id=? AND ms IS NOT NULL LIMIT 1", (int(uid),)).fetchone() is not None
        bellar = sorted({r["dars"] for r in conn.execute("SELECT DISTINCT dars FROM dars_bellashuv WHERE user_id=? AND ms IS NOT NULL", (int(uid),))} & set(DARSLAR))
        try:
            qurb = int(conn.execute("SELECT COUNT(*) FROM qurbaqa WHERE user_id=?", (int(uid),)).fetchone()[0] or 0)
        except Exception:
            qurb = 0                              # qurbaqa jadvali hali yaratilmagan
        galaba = turnir_galabalari(conn, uid)
    finally:
        conn.close()
    fanlar = list(DARSLAR)
    eng_kam = min(dar.get(f, 0) for f in fanlar)
    soni = lambda k: sum(1 for f in fanlar if dar.get(f, 0) >= k)
    if int(uid) > 0 and u and (u["sorted_at"] or "") < KURS_ESKI:
        n = 4                                    # joriy qilinishidan oldin saralanganlar (sinov o'quvchisi - yangi odamdek)
    else:
        uch = eng_kam >= KURS_3 and qurb >= KURS_3_QURB and len(bellar) >= len(fanlar)
        n = 4 if uch and eng_kam >= KURS_4 else 3 if uch else 2 if eng_kam >= KURS_2 else 1
    tugatgan = sum(1 for f in fanlar if dar.get(f, 0) >= dars_soni(f))
    if n == 4 and eng_kam >= KURS_5:
        n = 5
        if galaba >= KURS_6_G:
            n = 6
            if tugatgan >= len(fanlar):
                n = 7
    return {"n": n, "lessons": sum(dar.values()), "fans": len(fanlar), "fan2": soni(KURS_2), "fan3": soni(KURS_3), "fan4": soni(KURS_4),
            "bell": bell, "need2": KURS_2, "need3": KURS_3, "need4": KURS_4,
            "qurb": qurb, "needq": KURS_3_QURB, "bellf": len(bellar), "bellar": bellar,
            "fan5": soni(KURS_5), "need5": KURS_5, "galaba": galaba, "need6": KURS_6_G, "fan7": tugatgan}


# ---------- Yangi saralanganlarga eslatma (egasi, 2026-10-11; boyo'g'li pochtasi + bot) ----------
# "ilk"  - saralanganiga bir kun bo'ldi, hali birorta dars o'tmagan;
# "bell" - 2-kursga yetgan (3 dars), ertasiga ham bellashuvda qatnashmagan.
# Har biri bir odamga BIR MARTA. Faqat kurslar joriy qilingandan keyin saralanganlarga (eskilariga ommaviy xat ketmaydi).
ESL_KUT = 20 * 3600            # saralangandan keyin shuncha kutiladi
ESL_ESKI = 7 * 86400           # bir haftadan ortiq jim odamga yuborilmaydi
ESL_SOAT = (10, 21)            # Toshkent vaqti bilan shu oraliqda
ESL_MATN = {
    "ilk": {
        "uz": ("Professor Flitvik sizni kutyapti", "Fakultetingiz aniqlandi, lekin birinchi darsingiz hali o'tilmadi. Afsunlar darsi bir daqiqa vaqt oladi: Xogvarts → Darslar → Afsunlar."),
        "ru": ("Профессор Флитвик ждёт вас", "Факультет определён, но первый урок ещё не пройден. Урок Заклинаний займёт минуту: Хогвартс → Уроки → Заклинания."),
        "en": ("Professor Flitwick is waiting", "You have a house, but your first lesson is still ahead. Charms takes a minute: Hogwarts → Lessons → Charms."),
    },
    "bell": {
        "uz": ("Bugungi bellashuvda hali joy bor", "Siz 2-kursdasiz — endi bellashuvlarda qatnashib, fakultetingizga ball keltira olasiz: Xogvarts → Bellashuv."),
        "ru": ("В сегодняшнем состязании ещё есть место", "Вы на 2 курсе — теперь можно участвовать в состязаниях и приносить баллы факультету: Хогвартс → Состязание."),
        "en": ("Today's contest still has room", "You are in year 2 — you can now enter contests and earn points for your house: Hogwarts → Contest."),
    },
}


def _eslatma_nomzodlar(hozir=None):
    """[(uid, tur)] - hozir eslatma olishi kerak bo'lganlar; shu yerning o'zida belgilanadi (takror ketmaydi)."""
    hozir = hozir or hpcup.now_tk()
    if not (ESL_SOAT[0] <= hozir.hour < ESL_SOAT[1]):
        return []
    ep = hozir.timestamp()
    bugun = hozir.strftime("%Y-%m-%d")
    out = []
    conn = hpcup._connect()
    try:
        bor = {(r["user_id"], r["tur"]) for r in conn.execute("SELECT user_id, tur FROM dars_eslatma")}
        dar = {r["user_id"]: r for r in conn.execute(
            "SELECT user_id, COALESCE(SUM(daraja),0) AS n, MAX(kun) AS kun FROM dars_daraja GROUP BY user_id")}
        for u in conn.execute("SELECT user_id, sorted_at FROM users WHERE user_id > 0 AND house IS NOT NULL AND sorted_at >= ?", (KURS_ESKI,)).fetchall():
            uid = u["user_id"]
            try:
                yosh = ep - hpcup._parse_iso(u["sorted_at"]).timestamp()
            except Exception:
                continue
            if yosh < ESL_KUT:
                continue
            if (uid, "ilk") in bor and (uid, "bell") in bor:
                continue
            d = dar.get(uid) or {"n": 0, "kun": None}
            tur = None
            if d["n"] == 0:
                if yosh < ESL_ESKI:
                    tur = "ilk"
            elif (uid, "bell") not in bor and (d["kun"] or bugun) < bugun and (d["kun"] or "") >= (hozir - timedelta(days=7)).strftime("%Y-%m-%d"):
                k_ = kurs(uid)
                if k_["n"] >= 2 and not k_["bell"]:              # bellashuv ochilgan (2-kurs), lekin hali qatnashmagan
                    tur = "bell"
            if tur and (uid, tur) not in bor:
                conn.execute("INSERT OR IGNORE INTO dars_eslatma (user_id, tur, vaqt) VALUES (?,?,?)", (uid, tur, hpcup._utc_iso(hozir)))
                out.append((uid, tur))
        conn.commit()
    finally:
        conn.close()
    return out


async def eslatma_kuzatuvchi(xat, interval=600):
    """Fon aylanasi: har 10 daqiqada nomzodlarni topib, boyo'g'li xati (va bot xabari) yuboradi."""
    while True:
        try:
            for uid, tur in await asyncio.to_thread(_eslatma_nomzodlar):
                try:
                    await xat(uid, ESL_MATN[tur], True)
                except Exception as e:
                    logging.error("Dars eslatmasi %s/%s: %s", uid, tur, e)
        except Exception as e:
            logging.error("Dars eslatmalari: %s", e)
        await asyncio.sleep(interval)


def _dars_bajarildi(uid, dars, daraja):
    """N-dars o'tildi. Faqat NAVBATDAGI dars (bosqich + 1) bosqichni oshiradi. Oshgan bo'lsa True."""
    daraja = int(daraja)
    if not (1 <= daraja <= dars_soni(dars)):
        return False
    conn = hpcup._connect()
    try:
        conn.execute("INSERT OR IGNORE INTO dars_daraja (user_id, dars, daraja, kun) VALUES (?,?,0,NULL)", (uid, dars))
        cur = conn.execute("UPDATE dars_daraja SET daraja = ?, kun = ? WHERE user_id=? AND dars=? AND daraja = ?",
                           (daraja, hpcup.today_tk(), uid, dars, daraja - 1))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def _baho_yoz(uid, juftlar):
    """[(dars, daraja, baho)] - o'tilgan darslarning bahosi (3-5), eng yaxshisi qoladi. Nechta qator yozilganini qaytaradi."""
    conn = hpcup._connect()
    try:
        dar = {r["dars"]: int(r["daraja"]) for r in conn.execute("SELECT dars, daraja FROM dars_daraja WHERE user_id=?", (uid,))}
        n = 0
        for dars, daraja, baho in juftlar:
            try:
                daraja, baho = int(daraja), int(baho)
            except (TypeError, ValueError):
                continue
            if dars not in DARSLAR or not (1 <= daraja <= dar.get(dars, 0)) or not (3 <= baho <= 5):
                continue
            conn.execute("INSERT INTO dars_baho (user_id, dars, daraja, baho) VALUES (?,?,?,?) "
                         "ON CONFLICT(user_id, dars, daraja) DO UPDATE SET baho = MAX(baho, excluded.baho)", (uid, dars, daraja, baho))
            n += 1
        conn.commit()
        return n
    finally:
        conn.close()


REKORD_MAX = 99999             # o'yinda chegara yo'q (egasi, 2026-11-01); bu faqat buzuq son yozilmasligi uchun
# Kunlik rekord sovg'asi (egasi, 2026-10-09): kun tugaganda har fanning DOIMIY rekord jadvalida 1-3-o'rinda
# turganlarga ball ('dars' manbasi, ref r:<fan>:<kun>). Rekordchi o'rnini saqlab tursa - har kuni oladi.
REK_SOVRIN = (5, 3, 2)
# Natijani ilova aytadi, shuning uchun eng oddiy tekshiruv: urinish serverda boshlanadi ({rek_start}) va
# natija o'tgan vaqtga sig'ishi kerak (bir qadamga eng kam soniya). Boshlanmagan urinish qabul qilinmaydi.
REK_QADAM = {"tarix": 1.0, "afsun": 1.0, "iksir": 0.4, "himoya": 0.5, "uchish": 0.5, "maxluq": 1.0,
             "astro": 0.7, "osimlik": 0.5, "trans": 0.7}
_rek_bosh = {}                 # (uid, fan) -> boshlangan vaqt


def _rek_sigadi(uid, dars, ball):
    t0 = _rek_bosh.pop((uid, dars), None)
    try:
        ball = int(ball)
    except (TypeError, ValueError):
        return False
    return t0 is not None and ball <= (time.time() - t0) / REK_QADAM.get(dars, 1.0) + 2


def _rek_top(conn, dars, n=None):
    rows = conn.execute(
        # Natija teng bo'lsa oxirgi yetgan yuqorida (egasi, 2026-11-01): r.ball - odamning eng yaxshisi, vaqt - unga oxirgi yetgani
        "SELECT r.user_id, r.ball, MAX(r.vaqt) AS vaqt, COALESCE(u.first_name, 'Sehrgar') AS name, u.house FROM dars_rekord r "
        "JOIN (SELECT user_id, MAX(ball) AS eng FROM dars_rekord WHERE dars=? GROUP BY user_id) m ON m.user_id = r.user_id AND m.eng = r.ball "
        "JOIN users u ON u.user_id = r.user_id WHERE r.dars=? AND u.house IS NOT NULL AND r.user_id > 0 "
        "GROUP BY r.user_id ORDER BY r.ball DESC, vaqt DESC", (dars, dars)).fetchall()
    return rows[:n] if n else rows


def rekord_yakunla(bugun):
    """Kecha tugadi: har fan rekord jadvalining birinchi uchligiga ball. Takror chaqirilsa - hech narsa qilmaydi."""
    kecha, berish = _kecha(bugun), []
    conn = hpcup._connect()
    try:
        bor = {r[0] for r in conn.execute("SELECT dars FROM dars_yakun WHERE kun=?", (kecha,))}
        for dars in DARSLAR:
            if "rek:" + dars in bor:               # yakunlangan: jadval o'qilmaydi, yozish qulfi ham olinmaydi
                continue
            top = _rek_top(conn, dars, len(REK_SOVRIN))
            if not top:
                continue
            cur = conn.execute("INSERT OR IGNORE INTO dars_yakun (kun, dars, vaqt) VALUES (?,?,?)",
                               (kecha, "rek:" + dars, hpcup._utc_iso(hpcup.now_tk())))
            conn.commit()
            if cur.rowcount < 1:
                continue
            for i, r in enumerate(top):
                berish.append((r["user_id"], "r:%s:%s" % (dars, kecha), REK_SOVRIN[i]))
    except sqlite3.OperationalError as e:
        logging.error("Rekord yakunlanmadi: %s", e)
    finally:
        conn.close()
    for uid, ref, pts in berish:
        hpcup._award(uid, "dars", ref, pts, kun=kecha)
    return len(berish)


def _hafta_yopilishi(bugun):
    """Hafta yopilishidan oldin (hpcup._finalize): oxirgi kun bellashuvi va rekord sovrinlari shu haftaga beriladi."""
    yakunla(bugun)
    rekord_yakunla(bugun)


hpcup.YOPISH_ILGAKLARI.append(_hafta_yopilishi)


def _hafta():
    """Joriy hafta kaliti: dushanbaning sanasi (Toshkent)."""
    y, m, d = (int(x) for x in hpcup.today_tk().split("-"))
    kun = _dt.date(y, m, d)
    return (kun - timedelta(days=kun.weekday())).strftime("%Y-%m-%d")


def _rekord_yoz(uid, dars, ball):
    """Shu haftadagi eng yaxshi natijani saqlaydi (kattasi qoladi)."""
    try:
        ball = max(0, min(REKORD_MAX, int(ball)))
    except (TypeError, ValueError):
        return
    if ball < 1:
        return
    conn = hpcup._connect()
    try:
        conn.execute("INSERT INTO dars_rekord (user_id, dars, hafta, ball, vaqt) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(user_id, dars, hafta) DO UPDATE SET vaqt = CASE WHEN excluded.ball >= ball THEN excluded.vaqt ELSE vaqt END, "
                     "ball = MAX(ball, excluded.ball)", (uid, dars, _hafta(), ball, hpcup._utc_iso(hpcup.now_tk())))
        conn.commit()
    finally:
        conn.close()


def _rekordlar(uid, faqat=None):
    """{fan: {week, all, place, n, top: [{uid, name, house, score, me}]}} - DOIMIY jadval (egasi, 2026-10-08: haftalik emas); week - o'zining shu haftadagi natijasi."""
    conn = hpcup._connect()
    try:
        hafta, out = _hafta(), {}
        for kod in ([faqat] if faqat else list(DARSLAR)):
            rows = _rek_top(conn, kod)
            men = conn.execute("SELECT COALESCE(MAX(ball),0) AS a, COALESCE(MAX(CASE WHEN hafta=? THEN ball END),0) AS w "
                               "FROM dars_rekord WHERE user_id=? AND dars=?", (hafta, uid, kod)).fetchone()
            out[kod] = {
                "week": int(men["w"] or 0), "all": int(men["a"] or 0), "n": len(rows), "prizes": list(REK_SOVRIN),
                "place": next((i + 1 for i, r in enumerate(rows) if r["user_id"] == uid), None),
                "top": [{"uid": r["user_id"], "name": _ism(r["name"]), "house": r["house"], "score": int(r["ball"]),
                         "me": r["user_id"] == uid} for r in rows[:TOP_N]],
            }
        return out
    finally:
        conn.close()


# Qobiliyatlar: har fan boshqa qobiliyatni mashq qildiradi (ilova: js/09-darslar.js QOB bilan BIR XIL bo'lsin)
QOBILIYAT = (("bilim", ("tarix",)), ("aniqlik", ("afsun",)), ("xotira", ("iksir", "maxluq")), ("tezlik", ("himoya",)),
             ("koord", ("uchish",)), ("fazo", ("astro",)), ("diqqat", ("osimlik",)), ("mantiq", ("trans",)))


def qobiliyat(uid):
    """[{id, score}] - 0..100: 70% o'tilgan darslar ulushi + 30% o'rtacha baho (bahosi yo'q fanda faqat darslar)."""
    conn = hpcup._connect()
    try:
        dar = {r["dars"]: int(r["daraja"]) for r in conn.execute("SELECT dars, daraja FROM dars_daraja WHERE user_id=?", (int(uid),))}
        bah = {r["dars"]: (int(r["s"]), int(r["n"])) for r in conn.execute(
            "SELECT dars, COALESCE(SUM(baho),0) AS s, COUNT(*) AS n FROM dars_baho WHERE user_id=? GROUP BY dars", (int(uid),))}
    except Exception:
        return []
    finally:
        conn.close()

    def fan(kod):
        jami = dars_soni(kod)
        ul = min(1.0, dar.get(kod, 0) / float(jami)) if jami else 0.0
        s, n = bah.get(kod, (0, 0))
        return 100.0 * (0.7 * ul + 0.3 * (ul * (s / float(n) - 1) / 4 if n else ul))
    return [{"id": k, "score": int(round(sum(round(fan(f)) for f in fl) / float(len(fl))))} for k, fl in QOBILIYAT]


def _daraja(uid, dars):
    conn = hpcup._connect()
    try:
        r = conn.execute("SELECT daraja FROM dars_daraja WHERE user_id=? AND dars=?", (uid, dars)).fetchone()
        return int(r["daraja"]) if r else 0
    finally:
        conn.close()


def _boshla(uid, dars, kun):
    conn = hpcup._connect()
    try:
        conn.execute("INSERT OR IGNORE INTO dars_bellashuv (kun, dars, user_id) VALUES (?,?,?)", (kun, dars, uid))
        cur = conn.execute("UPDATE dars_bellashuv SET urinish = urinish + 1, boshladi = ? "
                           "WHERE kun=? AND dars=? AND user_id=? AND urinish < ?",
                           (time.time(), kun, dars, uid, URINISH))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def _jarima(conn, uid, dars, kun):
    """Bellashuvda bitta xato necha ms (fan jihozi kamaytiradi; tarixda TARIX_XATO_DAN dan kattaroq)."""
    j = hpdokon.jarima_ms(conn, uid, dars)
    if dars == "tarix" and kun >= TARIX_XATO_DAN:
        j = int(round(j * TARIX_XATO_MS / hpdokon.JARIMA_MS))
    return j


def _tugat(uid, dars, kun, xato, cms=None):
    """Urinishni yopadi. (ms, eng_yaxshi_ms) yoki None (boshlanmagan / juda uzoq)."""
    conn = hpcup._connect()
    try:
        r = conn.execute("SELECT ms, boshladi FROM dars_bellashuv WHERE kun=? AND dars=? AND user_id=?",
                         (kun, dars, uid)).fetchone()
        if not r or not r["boshladi"]:
            return None
        sof = int((time.time() - float(r["boshladi"])) * 1000)
        conn.execute("UPDATE dars_bellashuv SET boshladi = NULL WHERE kun=? AND dars=? AND user_id=?", (kun, dars, uid))
        if sof > ENG_KOP_MS:
            conn.commit()
            return None
        xato = max(0, min(int(xato), 50))
        # Do'kon: «diqqat» damlamasi birinchi xatoni kechiradi; fan jihozi har xato jarimasini kamaytiradi (hpdokon)
        kechirildi = xato > 0 and hpdokon.damlama_ishlat(conn, uid, "diqqat")
        jarima = _jarima(conn, uid, dars, kun)
        try:
            cms = int(cms) if cms is not None else None
        except (TypeError, ValueError):
            cms = None
        if cms is not None and 0 < cms < sof:
            sof = max(cms, sof - KECHIKISH_MS)
        ms = max(ENG_KAM_MS, sof) + (xato - (1 if kechirildi else 0)) * jarima
        _tugat.oxirgi = {"penalty": jarima, "forgiven": bool(kechirildi)}
        if r["ms"] is None or ms < r["ms"]:
            conn.execute("UPDATE dars_bellashuv SET ms=?, xato=?, vaqt=? WHERE kun=? AND dars=? AND user_id=?",
                         (ms, xato, hpcup._utc_iso(hpcup.now_tk()), kun, dars, uid))
        conn.commit()
        return ms, (ms if r["ms"] is None else min(ms, r["ms"]))
    finally:
        conn.close()


def _ish(uid, body):
    kun = hpcup.today_tk()
    if not hpcup._get_house(uid):
        return {"ok": False, "error": "no_house"}
    try:
        if _yak["kun"] != kun or time.monotonic() - _yak["t"] >= YAK_S:
            yakunla(kun)
        rekord_yakunla(kun)
    except Exception as e:
        logging.error("Bellashuv yakuni: %s", e)
    javob = {"ok": True, "kun": kun}
    lang = str(body.get("lang") or "uz")
    if lang not in ("uz", "ru", "en"):
        lang = "uz"
    dars = body.get("done") or body.get("start") or body.get("finish") or body.get("record") or body.get("rek_start")
    if dars is not None:
        dars = str(dars)
        if dars not in DARSLAR:
            return {"ok": False, "error": "unknown"}
    if body.get("record"):
        # Rekord urinishi tugadi: {record: fan, score: n}
        if _rek_sigadi(uid, dars, body.get("score")):
            _rekord_yoz(uid, dars, body.get("score"))
        javob["records"] = _rekordlar(uid, dars)
        return javob
    if body.get("rek_start"):
        _rek_bosh[(uid, dars)] = time.time()
        if len(_rek_bosh) > 5000:
            _rek_bosh.clear()
        return javob
    if body.get("records"):
        javob["records"] = _rekordlar(uid)
        return javob
    if body.get("quiz_rek"):
        # Tarix rekordi uchun tasodifiy savollar (to'g'ri javobi bilan - mashqdagi kabi)
        s_ = bell_savollar()
        javob["questions"] = [_savol(s_[i], lang, True) for i in random.sample(range(len(s_)), len(s_))]
        return javob
    if isinstance(body.get("grades"), dict):
        # Qurilmada saqlangan eski baholarni bir marta ko'chirish: {fan: {dars raqami: baho}}
        juft = []
        for f, m in list(body["grades"].items())[:20]:
            if isinstance(m, dict):
                juft += [(str(f), k, v) for k, v in list(m.items())[:60]]
        javob["synced"] = _baho_yoz(uid, juft)
    if body.get("quiz") is not None:
        # Tarix darsining savollari: o'tilgan yoki navbatdagi dars
        try:
            n = int(body.get("quiz"))
        except (TypeError, ValueError):
            n = 0
        if not (1 <= n <= min(dars_soni("tarix"), _daraja(uid, "tarix") + 1)):
            return {"ok": False, "error": "locked"}
        qs = tarix_dars(n, lang)
        javob.update(level=n, questions=qs, need=len(qs))        # o'tish uchun HAMMASI to'g'ri bo'lishi kerak
        return javob
    if body.get("done"):
        try:
            n = int(body.get("level") or 0)
        except (TypeError, ValueError):
            n = 0
        javob["new"] = _dars_bajarildi(uid, dars, n)
        javob["pts"] = 0                          # mashq uchun ball yo'q - ball bellashuvdan
        if body.get("grade") is not None:
            _baho_yoz(uid, [(dars, n, body.get("grade"))])
    elif body.get("start"):
        if not _boshla(uid, dars, kun):
            javob.update(ok=False, error="no_tries")
            return javob
        javob["started"] = True
        if dars == "tarix":
            s, idx = bell_savollar(), tarix_bell(kun)
            tartib, var_ = _bell_aralash(uid, kun, _urinish(uid, dars, kun), len(idx))
            javob["questions"] = [_savol(s[idx[p]], lang, False, var_[p]) for p in tartib]
    elif body.get("finish"):
        if dars == "tarix":
            s, idx, jv = bell_savollar(), tarix_bell(kun), body.get("answers")
            jv = jv if isinstance(jv, list) else []
            tartib, var_ = _bell_aralash(uid, kun, _urinish(uid, dars, kun), len(idx))
            xato = 0
            for k, p in enumerate(tartib):          # k - ilovada ko'rsatilgan o'rin, p - savolning asl o'rni
                try:
                    tanlov = var_[p][int(jv[k])]
                except (IndexError, TypeError, ValueError):
                    tanlov = -1
                if tanlov != s[idx[p]]["correct"]:
                    xato += 1
            javob["wrong"] = xato
        else:
            try:
                xato = int(body.get("xato") or 0)
            except (TypeError, ValueError):
                xato = 0
        r = _tugat(uid, dars, kun, xato, body.get("cms"))
        if not r:
            javob.update(ok=False, error="not_started")
            return javob
        javob["ms"], javob["best"] = r
        javob["shop"] = getattr(_tugat, "oxirgi", None)       # jihoz/damlama ta'siri (ilova ko'rsatadi)
    javob["lessons"] = _holat(uid, kun)
    javob["shogirds"] = hpcup.shogirdlar()
    try:
        javob["kurs"] = kurs(uid)
    except Exception as e:
        logging.error("Kurs hisoblanmadi (%s): %s", uid, e)
    return javob


def _ish_matn(uid, body):
    """(javob, uning JSON matni) - matn ham shu oqimda yasaladi."""
    res = _ish(uid, body)
    return res, json.dumps(res)


async def api_dars(request):
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))
    try:
        body = await request.json()
    except Exception:
        body = {}
    user = _cfg["verify_init_data"](request.headers.get("X-Telegram-Init-Data", "")
                                    or str(body.get("initData", "")))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))
    uid = int(user["id"])
    body = body if isinstance(body, dict) else {}
    # Holat so'rovi (amalsiz) bir odamdan 5 soniyada bir marta hisoblanadi - qolganiga oxirgi javob qaytadi.
    # Sabab: ilovaning 2026-10-07 dagi nusxasida bosh sahifa holatni to'xtovsiz so'rab turardi (cheksiz halqa).
    amal = (body.get("done") or body.get("start") or body.get("finish") or body.get("quiz") or body.get("grades")
            or body.get("record") or body.get("records") or body.get("quiz_rek")
            or body.get("rek_start"))          # 2026-12-31: ro'yxatda yo'q edi - urinish ba'zan boshlanmay, rekord yozilmasdi
    hozir = time.monotonic()
    if not amal:
        eski = _kesh.get(uid)
        if eski and hozir - eski[0] < KESH_S:
            return cors(web.json_response(text=eski[1]))
    try:
        res, matn = await asyncio.to_thread(_ish_matn, uid, body)
    except Exception as e:
        logging.error("Dars holati hisoblanmadi (%s): %s", uid, e)
        return cors(web.json_response({"ok": False, "error": "server"}, status=500))
    # Eskirganlari darhol tashlanadi (ilgari 5000 kishi yig'ilguncha turardi: har o'quvchiga ~70 KB, bir kunda o'nlab MB)
    for k in [k for k, v in list(_kesh.items()) if hozir - v[0] > KESH_S]:
        _kesh.pop(k, None)
    if amal:
        _kesh.pop(uid, None)           # amaldan keyin holat o'zgardi - keyingi so'rov yangidan hisoblanadi
    else:
        _kesh[uid] = (hozir, matn)
    if _cfg.get("log") and res.get("ok"):
        try:
            if res.get("new"):
                d = str(body.get("done"))
                await _cfg["log"](user, "dars_%s_%d" % (d, res["lessons"][d]["level"]))
            elif "ms" in res:
                await _cfg["log"](user, "bellashuv_%s" % body.get("finish"))
        except Exception as e:
            logging.error("Dars logi yozilmadi: %s", e)
    return cors(web.json_response(text=matn))


def register(app, cfg):
    """cfg: verify_init_data, cors, log."""
    _cfg.update(cfg)
    try:
        _init()
    except Exception as e:
        logging.error("Darslar jadvallari ochilmadi: %s", e)
    app.router.add_route("*", "/api/dars", api_dars)
    logging.info("Darslar: %s", ", ".join(DARSLAR))
