"""Nishonlar (profil sahifasidagi yutuqlar) - egasi, 2026-10-04.

Nishon bazadagi mavjud izlardan hisoblanadi (olingan filmlar, fakultet, tayoqcha, ballar,
do'stlar, albom, serial), shuning uchun eski foydalanuvchilar ham o'z nishonlarini oladi.
Bir marta olingan nishon `nishon` jadvaliga yoziladi va qaytib olinmaydi.
Galleon berilmaydi (egasi: hozircha yo'q).

API: /api/nishon
  {}            -> o'zining ro'yxati: hamma nishon (olingan/olinmagan, bajarilish) + `yangi`
  {seen: true}  -> yangi nishonlar ko'rildi deb belgilanadi
  {uid: N}      -> boshqa odamning FAQAT olingan nishonlari (boshqalar ham ko'ra oladi)
"""

import asyncio
import datetime as _dt
import logging
import os
import re
import sqlite3
import time

from aiohttp import web

DB_PATH = os.getenv("HP_DB_PATH", "/data/hp.db")
BEXATO_KUN = 5          # «Bexato hafta»: bir haftada shuncha kun tarix bellashuvi xatosiz
_cfg = {}

# Tartib ilovadagi ko'rinish tartibi. (kod, guruh)
NISHONLAR = (
    ("film_1", "kino"), ("film_8", "kino"), ("fb_3", "kino"), ("poliglot", "kino"),
    ("oquvchi", "yol"), ("tayoqcha", "yol"), ("patronus", "yol"),
    ("ball_1", "kubok"), ("streak_7", "kubok"), ("perfect_week", "kubok"),
    ("kubok_golib", "kubok"), ("top_3", "kubok"), ("sardor", "kubok"), ("shogird", "kubok"), ("sandiq_1", "kubok"), ("sandiq_7", "kubok"),
    ("dost_1", "dostlik"), ("dost_5", "dostlik"), ("shaxmat", "dostlik"),
    ("albom", "kolleksiya"), ("serial_1", "kolleksiya"),
    # Qo'riqxona (hpqoriq, 2026-10-08): birinchi maxluq, birinchi katta maxluq, o'n ikkitasining hammasi
    ("maxluq_1", "maxluq"), ("maxluq_katta", "maxluq"), ("maxluq_12", "maxluq"),
    # Issiqxona (hpissiq, 2026-10-10): birinchi urug', birinchi yetilgan o'simlik, birinchi hosil, o'n ikkitasining hammasi
    ("issiq_1", "issiq"), ("issiq_yetilgan", "issiq"), ("issiq_hosil", "issiq"), ("issiq_12", "issiq"),
    # Kitoblar (hpkitob, 2026-10-10): ilovada birinchi kitobni ochgan, yettala kitobni ochgan (istalgan tilda)
    ("kitob_1", "kitob"), ("kitob_7", "kitob"),
    # Duel va rekord (2026-10-10): duelda birinchi g'alaba; biror fanning rekord jadvalida kun yakunida birinchi uchlikda bo'lish
    ("duel_golib", "maydon"), ("rekord_top", "maydon"),
    # Yuqori kurslar (2026-10-31): hpdars.kurs
    ("kurs_5", "kurs"), ("kurs_6", "kurs"), ("kurs_7", "kurs"),
    # Donat (hpdonat, 2026-11-08): egasi paneldan beradi; olinmaganlarda qulflangan nishon bo'lib ko'rinadi (egasi)
    ("homiy", "homiy"),
    # Kanalga boost (hpboost, 2026-12-23): olinmaguncha ko'rinmaydi - uni faqat Telegram Premium egasi ola oladi
    ("boost", "homiy"),
)
KODLAR = tuple(k for k, _ in NISHONLAR)

_FILM = re.compile(r"^(?:web_)?((?:hp[1-8])|(?:fb[1-3]))_(uz|ru|en)(?:~\w+)?(?:@\w+)?$")
_KITOB = re.compile(r"^read_(kt[1-7])_(?:uz|ru|en)$")
_SERIAL = re.compile(r"^(?:web_)?sr_s\d+e\d+_")


def _db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _init():
    conn = _db()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS nishon ("
            " user_id INTEGER NOT NULL, code TEXT NOT NULL, vaqt TEXT NOT NULL,"
            " korildi INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (user_id, code))")
        conn.commit()
    finally:
        conn.close()


def YASHIRIN():
    """Hali ochilmagan bo'lim nishonlari - olinmagan bo'lsa ro'yxatda ko'rinmaydi (2026-10-24: o'quvchilar
    «Birinchi qism» nishonini tushunmagan - serial 25-dekabrda chiqadi)."""
    try:
        import hpserial
        yash = set() if hpserial._data.get("ochiq") else {"serial_1"}
    except Exception:
        yash = {"serial_1"}
    # Homiy nishoni: donat hammaga ochiq bo'lmasa (hpdonat.HAMMAGA) qulflangan holda ham ko'rsatilmaydi (egasi, 2026-11-09)
    try:
        import hpdonat
        if not hpdonat.HAMMAGA:
            yash.add("homiy")
    except Exception:
        yash.add("homiy")
    yash.add("boost")
    return yash


def _kurs_n(uid):
    try:
        import hpdars                # hpdars hpnishon'ga bog'liq emas, lekin ishga tushish tartibi muhim - shu yerda
        return int(hpdars.kurs(uid)["n"])
    except Exception:
        return 0


def _one(conn, sql, args=()):
    """Jadval yoki ustun hali bo'lmasa ham yiqilmaydi."""
    try:
        return conn.execute(sql, args).fetchone()
    except sqlite3.OperationalError:
        return None


def _all(conn, sql, args=()):
    try:
        return conn.execute(sql, args).fetchall()
    except sqlite3.OperationalError:
        return []


_top3_kesh = {}                 # yopilgan hafta -> (vaqt, birinchi uchlik): har nishon so'rovida qayta yig'ilmasin
TOP3_KESH_S = 3600


def _top3(conn, uid):
    """Yopilgan haftalarning birortasida saralanganlar orasida eng ko'p ball to'plagan uchlikdami."""
    if _one(conn, "SELECT 1 FROM galleon_mukofot WHERE user_id=? AND top>0", (uid,)):
        return True
    hozir = time.monotonic()
    for s in _all(conn, "SELECT DISTINCT p.season_id FROM points p JOIN seasons s ON s.id=p.season_id "
                        "WHERE p.user_id=? AND s.status='closed'", (uid,)):
        k = _top3_kesh.get(s[0])
        if k and hozir - k[0] < TOP3_KESH_S:
            if uid in k[1]:
                return True
            continue
        ilk = _all(conn,
                   "SELECT p.user_id FROM points p JOIN users u ON u.user_id=p.user_id "
                   "WHERE p.season_id=? AND u.house IN ('gryffindor','slytherin','ravenclaw','hufflepuff') AND p.user_id>0 "
                   "GROUP BY p.user_id ORDER BY SUM(p.points) DESC, MAX(p.created_at) LIMIT 3", (s[0],))
        if ilk:                      # bo'sh (baza band bo'lgan ham bo'lishi mumkin) - eslab qolinmaydi
            _top3_kesh[s[0]] = (hozir, [r[0] for r in ilk])
        if any(r[0] == uid for r in ilk):
            return True
    return False


def hisob(conn, uid, bor=()):
    """{kod: (bor, kerak)} - bor >= kerak bo'lsa nishon olingan.
    bor - allaqachon olingan nishonlar: og'irlari (top_3, kurs_*) ular uchun qayta hisoblanmaydi, chaqiruvchi natijasini ishlatmaydi."""
    uid = int(uid)
    filmlar, tillar, serial, kitoblar = set(), set(), False, set()
    for r in _all(conn, "SELECT DISTINCT payload FROM events WHERE user_id=?", (uid,)):
        mk = _KITOB.match(r[0] or "")
        if mk:
            kitoblar.add(mk.group(1))
            continue
        m = _FILM.match(r[0] or "")
        if m:
            filmlar.add(m.group(1))
            tillar.add(m.group(2))
        elif _SERIAL.match(r[0] or ""):
            serial = True
    hp = len([f for f in filmlar if f.startswith("hp")])
    fb = len([f for f in filmlar if f.startswith("fb")])

    u = _one(conn, "SELECT house, refs FROM users WHERE user_id=?", (uid,))
    house = u["house"] if u else None
    refs = int(u["refs"] or 0) if u else 0
    w = _one(conn, "SELECT wand_at FROM users WHERE user_id=?", (uid,))
    # Tayoqcha Gringotts tartibidan OLDIN olingan bo'lsa wand_at bo'sh (2026-10-07: 246 kishi nishonsiz qolgan edi) -
    # shuning uchun ilova yozgan hodisa ("wand_oak_phoenix_rigid") ham hisobga olinadi
    wand = bool(w and w[0]) or bool(_one(conn, "SELECT 1 FROM events WHERE user_id=? AND payload LIKE 'wand_%' LIMIT 1", (uid,)))
    pt = _one(conn, "SELECT patronus FROM users WHERE user_id=?", (uid,))
    patronus = bool(pt and pt[0])

    ball = bool(_one(conn, "SELECT 1 FROM points WHERE user_id=? LIMIT 1", (uid,))
                or _one(conn, "SELECT 1 FROM points_arxiv WHERE user_id=? LIMIT 1", (uid,)))
    eski = {r[0] for r in _all(conn, "SELECT DISTINCT code FROM badges WHERE user_id=?", (uid,))}
    kun = _one(conn, "SELECT MAX(n) FROM (SELECT COUNT(DISTINCT DATE(created_at)) n FROM points "
                     "WHERE user_id=? GROUP BY season_id)", (uid,))
    kun = int(kun[0] or 0) if kun else 0
    if "streak_7" in eski:
        kun = 7
    golib = bool(_one(conn, "SELECT 1 FROM galleon_mukofot WHERE user_id=? AND golib>0", (uid,))) or bool(
        house and _one(conn, "SELECT 1 FROM points p JOIN seasons s ON s.id=p.season_id "
                             "WHERE p.user_id=? AND s.status='closed' AND s.winner_house=? LIMIT 1", (uid, house)))
    shaxmat = bool(_one(conn, "SELECT 1 FROM points WHERE user_id=? AND source_type='chess_win' LIMIT 1", (uid,))
                   or _one(conn, "SELECT 1 FROM chess_ratings WHERE user_id=? AND wins>0", (uid,)))
    albom = bool(_one(conn, "SELECT 1 FROM album_egasi WHERE user_id=? LIMIT 1", (uid,)))

    # Kunlik sandiq: nechta ochilgan va eng uzun ketma-ketlik
    kunlar = sorted(r[0] for r in _all(conn, "SELECT kun FROM sandiq WHERE user_id=? AND ochildi IS NOT NULL", (uid,)))
    uzun = joriy = 0
    oldingi = None
    for k in kunlar:
        try:
            d = _dt.date(*(int(x) for x in k.split("-")))
        except ValueError:
            continue
        joriy = joriy + 1 if (oldingi and (d - oldingi).days == 1) else 1
        uzun = max(uzun, joriy)
        oldingi = d

    # «Bexato hafta» (2026-10-24, kunlik savol olib tashlangach): bir hafta (du-ya) ichida Sehrgarlik tarixi
    # bellashuvini 5 kun xatosiz yakunlash. Eski qoidada olinganlar (badges) saqlanadi.
    hafta = {}
    for (k,) in _all(conn, "SELECT kun FROM dars_bellashuv WHERE user_id=? AND dars='tarix' "
                           "AND ms IS NOT NULL AND xato=0", (uid,)):
        try:
            iso = _dt.date(*(int(x) for x in k.split("-"))).isocalendar()
        except ValueError:
            continue
        hafta[(iso[0], iso[1])] = hafta.get((iso[0], iso[1]), 0) + 1
    bexato = max(hafta.values()) if hafta else 0
    if "perfect_week" in eski:
        bexato = BEXATO_KUN

    mx = [int(r[0]) for r in _all(conn, "SELECT boqildi FROM qoriq WHERE user_id=?", (uid,))]
    # Issiqxona: o'simliklar va ularning sug'orilgani. Hosil - yetilgan (10) o'simlik har 3-sug'orishda beradi,
    # zaxira sarflanib nolga tushishi mumkin, shuning uchun «bergan» ekani sug'orishlar sonidan bilinadi.
    os_ = [int(r[0]) for r in _all(conn, "SELECT sugorildi FROM issiq WHERE user_id=?", (uid,))]
    # Duel: g'alaba - saralash jadvaliga faqat yutilgan duel yoziladi (duel_saral); pley-offdagi g'alaba ham (sinov dueli emas)
    duel = bool(_one(conn, "SELECT 1 FROM duel_saral WHERE user_id=? LIMIT 1", (uid,))
                or _one(conn, "SELECT 1 FROM duel_match WHERE golib=? AND holat='tugadi' AND hafta NOT LIKE 'sinov%' LIMIT 1", (uid,)))
    # Rekord: kun yakunida birinchi uchlikka berilgan sovrin (hpdars.rekord_yakunla, ref "r:<fan>:<kun>")
    rekord = bool(_one(conn, "SELECT 1 FROM points WHERE user_id=? AND source_ref LIKE 'r:%' LIMIT 1", (uid,))
                  or _one(conn, "SELECT 1 FROM points_arxiv WHERE user_id=? AND source_ref LIKE 'r:%' LIMIT 1", (uid,)))
    kn = _kurs_n(uid) if any("kurs_%d" % i not in bor for i in (5, 6, 7)) else 0
    return {
        "duel_golib": (1 if duel else 0, 1),
        "rekord_top": (1 if rekord else 0, 1),
        "issiq_1": (min(len(os_), 1), 1),
        "issiq_yetilgan": (1 if any(b >= 10 for b in os_) else 0, 1),
        "issiq_hosil": (1 if any(b >= 13 for b in os_) else 0, 1),
        "issiq_12": (min(len(os_), 12), 12),
        "kitob_1": (min(len(kitoblar), 1), 1),
        "kitob_7": (len(kitoblar), 7),
        "maxluq_1": (min(len(mx), 1), 1),
        "maxluq_katta": (1 if any(b >= 10 for b in mx) else 0, 1),
        "maxluq_12": (min(len(mx), 12), 12),
        "film_1": (min(len(filmlar), 1), 1),
        "film_8": (hp, 8),
        "fb_3": (fb, 3),
        "poliglot": (len(tillar), 3),
        "oquvchi": (1 if house else 0, 1),
        "tayoqcha": (1 if wand else 0, 1),
        "patronus": (1 if patronus else 0, 1),
        "ball_1": (1 if ball else 0, 1),
        "streak_7": (min(kun, 7), 7),
        "perfect_week": (min(bexato, BEXATO_KUN), BEXATO_KUN),
        "kubok_golib": (1 if golib else 0, 1),
        "top_3": (1 if "top_3" not in bor and _top3(conn, uid) else 0, 1),
        # Hafta sardori (2026-10-25): biror hafta fakultetida eng ko'p ball to'plagan (hpcup.sardor jadvali)
        "sardor": (1 if _one(conn, "SELECT 1 FROM sardor WHERE user_id=? LIMIT 1", (uid,)) else 0, 1),
        # Professor shogirdi (2026-10-31): biror hafta fan bellashuvida eng ko'p ball olgan (hpcup.shogird jadvali)
        "shogird": (1 if _one(conn, "SELECT 1 FROM shogird WHERE user_id=? LIMIT 1", (uid,)) else 0, 1),
        "homiy": (1 if _one(conn, "SELECT 1 FROM homiy WHERE user_id=?", (uid,)) else 0, 1),
        # Yozuvni hpboost qo'yadi; bu yerda faqat bor-yo'qligi
        "boost": (1 if _one(conn, "SELECT 1 FROM nishon WHERE user_id=? AND code='boost'", (uid,)) else 0, 1),
        "kurs_5": (1 if kn >= 5 else 0, 1),
        "kurs_6": (1 if kn >= 6 else 0, 1),
        "kurs_7": (1 if kn >= 7 else 0, 1),
        "sandiq_1": (min(len(kunlar), 1), 1),
        "sandiq_7": (min(uzun, 7), 7),
        "dost_1": (min(refs, 1), 1),
        "dost_5": (min(refs, 5), 5),
        "shaxmat": (1 if shaxmat else 0, 1),
        "albom": (1 if albom else 0, 1),
        "serial_1": (1 if serial else 0, 1),
    }


def _royxat(uid, seen=False):
    """O'zining ro'yxati. Yangi bajarilganlarni jadvalga yozadi."""
    uid = int(uid)
    conn = _db()
    try:
        bor = {r["code"]: r for r in conn.execute("SELECT code, vaqt, korildi FROM nishon WHERE user_id=?", (uid,))}
        h = hisob(conn, uid, bor)
        hozir = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        yozildi = False
        for kod in KODLAR:
            if kod not in bor and h[kod][0] >= h[kod][1]:
                conn.execute("INSERT OR IGNORE INTO nishon (user_id, code, vaqt, korildi) VALUES (?,?,?,0)",
                             (uid, kod, hozir))
                bor[kod] = {"code": kod, "vaqt": hozir, "korildi": 0}
                yozildi = True
        yangi = [k for k in KODLAR if k in bor and not bor[k]["korildi"]]
        if seen and yangi:
            conn.execute("UPDATE nishon SET korildi=1 WHERE user_id=?", (uid,))
            yozildi = True
        if yozildi:
            conn.commit()
        lst = []
        for kod, guruh in NISHONLAR:
            b, k = h[kod]
            got = kod in bor
            if kod in YASHIRIN() and not got:
                continue
            lst.append({"code": kod, "group": guruh, "got": got, "at": bor[kod]["vaqt"] if got else None,
                        "have": k if got else min(b, k), "need": k})
        return {"ok": True, "list": lst, "new": [] if seen else yangi,
                "count": len([x for x in lst if x["got"]]), "total": len(lst)}
    finally:
        conn.close()


def _boshqa(uid):
    """Boshqa odamning olingan nishonlari (avval hisoblab yozib qo'yamiz - u ilovani ochmagan bo'lsa ham)."""
    uid = int(uid)
    conn = _db()
    try:
        if not _one(conn, "SELECT 1 FROM users WHERE user_id=?", (uid,)):
            return {"ok": True, "list": [], "count": 0, "total": len(KODLAR)}
        bor = {r["code"]: r["vaqt"] for r in conn.execute("SELECT code, vaqt FROM nishon WHERE user_id=?", (uid,))}
        h = hisob(conn, uid, bor)
        hozir = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        yozildi = False
        for kod in KODLAR:
            if kod not in bor and h[kod][0] >= h[kod][1]:
                conn.execute("INSERT OR IGNORE INTO nishon (user_id, code, vaqt, korildi) VALUES (?,?,?,0)",
                             (uid, kod, hozir))
                bor[kod] = hozir
                yozildi = True
        if yozildi:
            conn.commit()
        lst = [{"code": k, "group": g, "got": True, "at": bor[k]} for k, g in NISHONLAR if k in bor]
        return {"ok": True, "list": lst, "count": len(lst), "total": len(KODLAR) - len(YASHIRIN() - set(bor))}
    finally:
        conn.close()


async def api_nishon(request):
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))
    body = {}
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            return cors(web.json_response({"ok": False, "error": "bad_json"}, status=400))
    user = _cfg["verify_init_data"](request.headers.get("X-Telegram-Init-Data", "")
                                    or str(body.get("initData", "")))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))
    uid = int(user["id"])
    boshqa = body.get("uid") or request.query.get("uid")
    try:
        if boshqa and int(boshqa) != uid:
            return cors(web.json_response(await asyncio.to_thread(_boshqa, int(boshqa))))
        return cors(web.json_response(await asyncio.to_thread(_royxat, uid, bool(body.get("seen")))))
    except (TypeError, ValueError):
        return cors(web.json_response({"ok": False, "error": "bad_uid"}, status=400))
    except Exception as e:
        logging.error("Nishonlar hisoblanmadi (%s): %s", uid, e)
        return cors(web.json_response({"ok": False, "error": "server"}, status=500))


def register(app, cfg):
    """cfg: verify_init_data, cors."""
    _cfg.update(cfg)
    _init()
    app.router.add_route("*", "/api/nishon", api_nishon)
    logging.info("Nishonlar: %d ta", len(KODLAR))
