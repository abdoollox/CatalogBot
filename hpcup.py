"""Xogvarts kubogi — SQLite qatlami (spetsifikatsiya 2.0).

Haftalik fakultetlar musobaqasi: ball, mavsum, savol, nishon.
Bu modul faqat baza bilan ishlaydi — Telegram yoki HTTP haqida bilmaydi.

sqlite3 bloklovchi kutubxona, aiogram esa async. Shuning uchun har bir
ochiq funksiya `asyncio.to_thread` orqali chaqiriladi (sheets.py kabi).
Sinxron variantlari `_` bilan boshlanadi va faqat shu modul ichida ishlatiladi.

2.0 da o'zgargani:
  - fakultet endi `users` jadvalida va UMRBOD (o'zgarmaydi)
  - `points.house` olib tashlandi — fakultet o'zgarmagani uchun keraksiz
  - faol a'zo = mavsumda kamida 1 ball (2026-09-30 gacha 30 edi; foydalanuvchi
    qarori: kichik hissa ham hisobga kirsin - eng kichik ball 5)
"""

import os
import json
import random
import sqlite3
import asyncio
import contextlib
import threading
import time
import logging
from datetime import datetime, timedelta, timezone

# Docker volume ichida bo'lishi SHART - aks holda konteyner yangilanganda
# barcha ballar yo'qoladi.
DB_PATH = os.getenv("HP_DB_PATH", "/data/hp.db")

TASHKENT = timezone(timedelta(hours=5))

# --- Ball qiymatlari ---
PTS_FILM_OPEN = 5     # har qism uchun mavsumda 1 marta   -> 8 * 5  = 40
# Kino imtihoni 2026-10-04 da O'CHIRILDI (egasi): haftalik 400 balldan 240 tasini berib,
# kubok muvozanatini buzardi; kunlik savol shundoq ham bor. Savollar bazada qoladi,
# lekin berilmaydi va ball yozilmaydi. Qayta yoqish kerak bo'lsa - EXAM_ON.
EXAM_ON = False
PTS_FILM_QUIZ = 10    # (o'chirilgan) har to'g'ri javob
PTS_DAILY = 10        # kuniga 1 marta                    -> 7 * 10  = 70

# Shaxmat FAQAT jonli o'yinda (PvP) ballanadi. Bot bilan o'ynash ball
# bermaydi: o'zi bilan o'zi o'ynab cheksiz ball yig'ish mumkin bo'lardi.
PTS_CHESS_WIN = 10    # jonli raqib ustidan g'alaba
PTS_CHESS_DRAW = 5    # durang

# Do'st taklif qilish: taklif qilingan odam kanalga obuna bo'lganda. Mavsum
# chegarasiga (MAX_POINTS) kirmaydi - har bir do'st haqiqiy yangi obunachi,
# uni soxtalashtirish qiyin, shuning uchun cheklanmaydi.
PTS_REFERRAL = 20

# Mavsumda nechta shaxmat natijasi ballanadi. Endi natijani server o'zi
# aniqlaydi (hpchess.py), lekin cheklov baribir SHART: ikki do'st bir-biriga
# ataylab yutqazib cheksiz ball yig'a olardi.
CHESS_MAX_PER_SEASON = 5

FILM_PARTS = 8
QUIZ_PER_FILM = 3
DAILY_PER_WEEK = 7

# Bir mavsumda olish mumkin bo'lgan eng ko'p ball
MAX_POINTS = (PTS_FILM_OPEN * FILM_PARTS
              + PTS_DAILY * DAILY_PER_WEEK
              + PTS_CHESS_WIN * CHESS_MAX_PER_SEASON
              + 10 * 7)                                  # kunlik sandiq: kuniga 10  -> jami 230
# Darslar (mashq) ball bermaydi; bellashuv sovrinlari (hpdars) bu songa kirmaydi - u hammaga kafolatlanmagan.

# --- Hafta yakunidagi galleon mukofoti (egasi, 2026-10-04) ---
# Faqat SARALANGAN o'quvchilarga, o'z balidan: har GAL_PER_POINTS ball uchun 1 galleon;
# g'olib fakultet a'zolariga GAL_WIN_MULT baravar; barcha fakultetlar ichida eng ko'p ball
# to'plagan uch kishiga qo'shimcha GAL_TOP.
GAL_PER_POINTS = 10
GAL_WIN_MULT = 2
GAL_TOP = (15, 10, 5)

# Fakultet baliga kirish uchun kerak ball. 1 = ball to'plagan HAR KIM hisobga
# kiradi (eng kichik ball - 5). Ilgari 30 edi: 5-25 ball to'plaganlar hissasi yo'qolardi.
ACTIVE_MIN_POINTS = 1

# Ball manbalari - ilovadagi "ballar qayerdan keldi" bo'limi uchun guruhlar.
# Kalitlar ilovadagi CUP_SRC bilan bir xil.
SOURCE_GROUP = {
    "film_open": "film", "daily": "daily",
    "chess_win": "chess", "chess_draw": "chess", "referral": "friends",
    "sandiq": "chest", "dars": "lesson",
}
# "dars" manbasi uchga bo'linadi (egasi, 2026-11-01): bell - kunlik bellashuv, rek - rekord, tur - turnirlar; lesson - eski yozuvlar.
SOURCE_KEYS = ("film", "daily", "bell", "rek", "tur", "lesson", "chess", "chest", "friends")
_DARS_TURI = ("CASE WHEN p.source_type <> 'dars' THEN '' WHEN p.source_ref LIKE 'm:%' THEN 'bell' WHEN p.source_ref LIKE 'r:%' THEN 'rek' "
              "WHEN p.source_ref LIKE 'duel:%' OR p.source_ref LIKE 'shaxmat:%' OR p.source_ref LIKE 'tosh:%' OR p.source_ref LIKE 'mjang:%' "
              "OR p.source_ref LIKE 'poyga:%' OR p.source_ref LIKE 'viktorina:%' THEN 'tur' ELSE 'lesson' END")
# Mavsumda har manbadan olish mumkin bo'lgan eng ko'p ball (do'stlar - cheksiz)
SOURCE_CAPS = {
    "film": PTS_FILM_OPEN * FILM_PARTS,
    "daily": PTS_DAILY * DAILY_PER_WEEK,
    "chess": PTS_CHESS_WIN * CHESS_MAX_PER_SEASON,
    "chest": 10 * 7,
    "bell": 5 * 9 * 7,             # 9 fan x 1-o'rin (+5) x 7 kun - nazariy eng ko'pi
    "rek": 5 * 9 * 7,              # 9 fan x 1-o'rin (+5) x 7 kun
    "tur": 65 * 4 + 30 * 2,        # to'rli turnirda g'olib +65 (4 ta), poyga va viktorinada +30
}

HOUSES = ("gryffindor", "slytherin", "ravenclaw", "hufflepuff")
# Egasi (2026-10-24): admin hisobi - Xogvarts direktori «Albus Dambldor». Uning users.house = DIREKTOR:
# hamma joyda qatnashadi, lekin bali hech bir fakultetga qo'shilmaydi (kubok, uchlik, galleon - faqat HOUSES).
# Ism Telegram ismi bilan almashtirilmaydi (_touch_user). Belgilash: direktor_qil(uid).
DIREKTOR = "direktor"
DIREKTOR_ISM = "Albus Dambldor"
UYLAR = HOUSES + (DIREKTOR,)
_UY_SQL = "(%s)" % ",".join("'%s'" % h for h in HOUSES)     # SQL: faqat to'rt fakultet
BADGE_CODES = ("all_films", "flawless_exam", "perfect_week", "streak_7")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    first_name  TEXT,
    house       TEXT,
    sorted_at   TEXT,
    created_at  TEXT NOT NULL,
    lang        TEXT
);

CREATE TABLE IF NOT EXISTS seasons (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    starts_at    TEXT NOT NULL,
    ends_at      TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('active','closed')),
    winner_house TEXT
);

CREATE TABLE IF NOT EXISTS points (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(user_id),
    season_id   INTEGER NOT NULL REFERENCES seasons(id),
    source_type TEXT NOT NULL CHECK (source_type IN
                    ('film_open','film_quiz','daily','chess_win','chess_draw',
                     'referral','sandiq','dars')),
    source_ref  TEXT NOT NULL,
    points      INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    UNIQUE (user_id, season_id, source_type, source_ref)
);

CREATE INDEX IF NOT EXISTS idx_points_season_user ON points(season_id, user_id);

CREATE TABLE IF NOT EXISTS questions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL CHECK (kind IN ('film','daily')),
    film_part     INTEGER,
    lang          TEXT NOT NULL DEFAULT 'uz',
    body          TEXT NOT NULL,
    options       TEXT NOT NULL,
    correct_index INTEGER NOT NULL,
    is_active     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS question_assignments (
    user_id     INTEGER NOT NULL,
    season_id   INTEGER NOT NULL REFERENCES seasons(id),
    film_part   INTEGER NOT NULL,
    question_id INTEGER NOT NULL REFERENCES questions(id),
    PRIMARY KEY (user_id, season_id, film_part, question_id)
);

CREATE TABLE IF NOT EXISTS answers (
    user_id     INTEGER NOT NULL,
    season_id   INTEGER NOT NULL REFERENCES seasons(id),
    question_id INTEGER NOT NULL REFERENCES questions(id),
    is_correct  INTEGER NOT NULL,
    answered_at TEXT NOT NULL,
    PRIMARY KEY (user_id, season_id, question_id)
);

CREATE TABLE IF NOT EXISTS daily_schedule (
    date        TEXT PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES questions(id)
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    house        TEXT NOT NULL,
    user_id      INTEGER NOT NULL,
    message      TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_house_id ON chat_messages(house, id);

-- Chatda bloklanganlar (admin qo'yadi). until NULL - butunlay.
CREATE TABLE IF NOT EXISTS chat_bans (
    user_id   INTEGER PRIMARY KEY,
    banned_by INTEGER,
    banned_at TEXT NOT NULL,
    until     TEXT
);

-- Shaxsiy xabar bloklari: user_id - blocked_id ga "menga yozma" degan.
CREATE TABLE IF NOT EXISTS chat_blocks (
    user_id    INTEGER NOT NULL,
    blocked_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, blocked_id)
);

-- Har odam har xonada qaysi xabargacha o'qigani.
CREATE TABLE IF NOT EXISTS chat_reads (
    user_id INTEGER NOT NULL,
    room    TEXT NOT NULL,
    last_id INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, room)
);

CREATE TABLE IF NOT EXISTS chat_reactions (
    message_id INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    emoji      TEXT NOT NULL,
    PRIMARY KEY (message_id, user_id)
);

CREATE TABLE IF NOT EXISTS badges (
    user_id   INTEGER NOT NULL,
    code      TEXT NOT NULL,
    season_id INTEGER REFERENCES seasons(id),
    earned_at TEXT NOT NULL,
    PRIMARY KEY (user_id, code, season_id)
);

-- Spetsifikatsiyada yo'q, lekin kerak: qayta saralanish muhlati shu yerda
-- saqlanadi (xabar yuborilgan kunda yoziladi, 7 kundan keyin tugaydi).
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS chess_games (
    id           TEXT PRIMARY KEY,
    white_uid    INTEGER NOT NULL,
    black_uid    INTEGER,
    fen          TEXT NOT NULL,
    turn         TEXT NOT NULL DEFAULT 'w',
    status       TEXT NOT NULL DEFAULT 'waiting',
    winner_uid   INTEGER,
    win_reason   TEXT,
    white_time   INTEGER NOT NULL DEFAULT 300,
    black_time   INTEGER NOT NULL DEFAULT 300,
    last_move_at TEXT,
    created_at   TEXT NOT NULL
);
"""

RESORT_KEY = "resort_until"

# TESTNI QAYTA TOPSHIRISH (egasi, 2026-10-12): saralash savollari 2026-09-19 da muvozanatlandi (oldin ko'pchilik
# Xaffelpaffga tushardi). Shu kungacha saralanganlarga yangi testni BIR MARTA qayta topshirish imkoni - QAYTA_GACHA gacha.
# Natija avvalgi fakultet ham bo'lishi mumkin; fakultet o'zgarsa joriy haftaning ballari ham yangi fakultetga o'tadi.
# sorted_at O'ZGARMAYDI (kurs va boshqa «eski o'quvchi» qoidalari unga qaraydi); har urinish qayta_test jadvaliga yoziladi.
QAYTA_CUT = "2026-09-19T14:16:29"          # yangi savollar ilovaga chiqqan payt (UTC)
QAYTA_GACHA = "2026-10-19T18:59:59Z"       # 19-oktabr 23:59 Toshkent


# ---------------------------------------------------------------- vaqt

def now_tk():
    """Hozirgi vaqt, Toshkent mintaqasida."""
    return datetime.now(TASHKENT)


def today_tk():
    """Bugungi sana 'YYYY-MM-DD', Toshkent vaqti bo'yicha."""
    return now_tk().strftime("%Y-%m-%d")


def _utc_iso(dt):
    """Mintaqali vaqtni '...Z' ko'rinishidagi UTC ISO matnga o'giradi."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(text):
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def season_bounds(moment=None):
    """Berilgan payt tushadigan haftaning chegaralari.

    Dushanba 00:00 dan yakshanba 23:59 gacha (Toshkent), UTC ISO matnda.
    """
    moment = (moment or now_tk()).astimezone(TASHKENT)
    monday = (moment - timedelta(days=moment.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    sunday_end = monday + timedelta(days=6, hours=23, minutes=59)
    return _utc_iso(monday), _utc_iso(sunday_end)


# ---------------------------------------------------------------- ulanish

# "dm:5:12" -> "12" (SQL ifodasi, idx_chat_dm2 indeksi bilan aynan bir xil bo'lishi shart)
_DM2 = "substr(house, 4 + instr(substr(house, 4), ':'))"


# Ulanish har amalda qaytadan ochilmaydi (ochish butun sxemani o'qiydi - so'rovning o'zidan qimmat): close() uni shu
# OQIMNING ro'yxatiga qaytaradi, _connect() o'sha yerdan oladi. Ro'yxat (bitta emas) - chaqiruvlar ichma-ich ochadi.
# MUHIM: baza fayli endi doim ochiq (WAL) - jonli hp.db ni cp bilan nusxalash MUMKIN EMAS, faqat sqlite .backup.
_oqim = threading.local()
HOVUZ = 3                  # bir oqimda ko'pi bilan shuncha bo'sh ulanish turadi


class _Ulanish(sqlite3.Connection):
    yol = None

    def close(self):
        """Bazani yopmaydi: tugallanmagan yozuvni bekor qilib, ulanishni shu oqim ro'yxatiga qaytaradi."""
        try:
            if self.in_transaction:
                self.rollback()
            bosh = _oqim.__dict__.setdefault("bosh", [])
            if any(c is self for c in bosh):
                return                       # ikkinchi marta yopildi
            if self.yol == DB_PATH and len(bosh) < HOVUZ:
                bosh.append(self)
                return
        except sqlite3.Error:
            pass
        super().close()


def _connect():
    bosh = _oqim.__dict__.setdefault("bosh", [])
    while bosh:
        conn = bosh.pop()
        if conn.yol == DB_PATH and os.path.exists(DB_PATH):
            conn.row_factory = sqlite3.Row
            return conn
        sqlite3.Connection.close(conn)
    folder = os.path.dirname(DB_PATH)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10, factory=_Ulanish)
    conn.yol = DB_PATH
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA cache_size = -1024")      # ulanish doim turadi - xotirasi 1 MB dan oshmasin
    return conn


@contextlib.contextmanager
def _ulanish(conn=None):
    """Berilgan ulanishning o'zi yoki (berilmasa) yangisi - bir so'rovdagi o'qishlarni bitta ulanishga yig'ish uchun."""
    if conn is not None:
        yield conn
        return
    conn = _connect()
    try:
        yield conn
    finally:
        conn.close()


def _hovuz_yop():
    """Shu oqimdagi bo'sh ulanishlarni haqiqatan yopadi (migratsiyadan keyin: PRAGMA foreign_keys=OFF qolib ketmasin)."""
    bosh = _oqim.__dict__.setdefault("bosh", [])
    while bosh:
        sqlite3.Connection.close(bosh.pop())


# ---------------------------------------------------------------- migratsiya

def _houses_from_json(path):
    """users_db.json dan (user_id, house, sorted_at, first_name) ro'yxatini oladi.

    Fakultet u yerda `clicks` ichida `house_<nom>` hodisasi sifatida yotadi.
    Bir necha marta saralanganlar bor — eng OXIRGISI olinadi.
    """
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            db = json.load(f)
    except (OSError, ValueError):
        return out

    for uid, rec in db.items():
        best_time, best_house = None, None
        for key, stamps in (rec.get("clicks") or {}).items():
            if not key.startswith("house_") or not stamps:
                continue
            name = key[len("house_"):]
            if name not in HOUSES:
                continue
            when = max(stamps)
            if best_time is None or when > best_time:
                best_time, best_house = when, name
        nick = (rec.get("nickname") or "").strip()
        first_name = nick.split()[0] if nick else None
        uname = (rec.get("username") or "").replace("@", "").strip()
        if uname.lower() in ("yo'q", "none", ""):
            uname = None
            
        if best_house:
            try:
                out.append((int(uid), best_house, best_time, first_name, uname))
            except (TypeError, ValueError):
                continue
        elif first_name or uname:
            try:
                out.append((int(uid), None, None, first_name, uname))
            except (TypeError, ValueError):
                continue
    return out


def _migrate(conn, users_json):
    """1.0 -> 2.0/3.0. Bir necha marta chaqirilsa ham xavfsiz."""
    stamp = _utc_iso(now_tk())

    # Savollar: doimiy kalit (questions/*.json dagi "key") va tarjimalar (ru/en)
    q_cols = [r[1] for r in conn.execute("PRAGMA table_info(questions)")]
    if "qkey" not in q_cols:
        conn.execute("ALTER TABLE questions ADD COLUMN qkey TEXT")
    if "tr" not in q_cols:
        conn.execute("ALTER TABLE questions ADD COLUMN tr TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_questions_qkey ON questions(qkey) "
                 "WHERE qkey IS NOT NULL")

    # 0) first_name ustunini users jadvaliga qo'shamiz (agar yo'q bo'lsa)
    user_cols = [r[1] for r in conn.execute("PRAGMA table_info(users)")]
    if "first_name" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN first_name TEXT")
    if "username" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN username TEXT")
    # Botdagi til. Foydalanuvchi /start da bir marta tanlaydi, keyin
    # barcha xabarlar va filmlar shu tilda boradi.
    if "lang" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN lang TEXT")
    # Referal: kim taklif qilgan (bir marta yoziladi), ball qachon berilgan
    # (NULL - hali berilmagan) va shu odam nechta do'st keltirgan.
    if "invited_by" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN invited_by INTEGER")
    if "invited_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN invited_at TEXT")
    if "ref_awarded_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN ref_awarded_at TEXT")
    if "refs" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN refs INTEGER NOT NULL DEFAULT 0")
    # Reklama manbasi: odamni qaysi kanal/post BIRINCHI olib kelgani.
    if "source" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN source TEXT")
    if "source_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN source_at TEXT")
    # Kim shaxsiy xabar yoza oladi: NULL/'all' - hamma, 'house' - fakultetdoshlar, 'none' - hech kim.
    if "dm_privacy" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN dm_privacy TEXT")
    # Ilovada oxirgi marta qachon ko'ringani (UTC ISO) - chatda "oxirgi marta onlayn".
    if "last_seen_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN last_seen_at TEXT")
    # Gringotts hamyoni va Diagon xiyobonidagi xaridlar (onboarding).
    # galleons - qoldiq; vault_at - xona qachon ochilgan (bir marta pul beriladi);
    # wand_at - tayoqcha qachon sotib olingan
    # (ikki marta pul yechilmasligi uchun); ticket_at - Hagrid biletni bergan vaqt.
    if "galleons" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN galleons INTEGER NOT NULL DEFAULT 0")
    if "vault_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN vault_at TEXT")
    if "wand_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN wand_at TEXT")
    if "ticket_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN ticket_at TEXT")

    # Hafta yakunidagi galleon mukofoti: kim, qaysi mavsum uchun, qancha (takror berilmasin).
    conn.execute(
        "CREATE TABLE IF NOT EXISTS galleon_mukofot ("
        " user_id INTEGER NOT NULL, season_id INTEGER NOT NULL, ball INTEGER NOT NULL,"
        " asos INTEGER NOT NULL, golib INTEGER NOT NULL, top INTEGER NOT NULL,"
        " jami INTEGER NOT NULL, vaqt TEXT NOT NULL, PRIMARY KEY (user_id, season_id))")

    # Imtihon ballari kubokdan chiqarildi (egasi, 2026-10-04: "shu haftadan ta'sir qilsin").
    # FAOL mavsumdagi film_quiz ballari arxiv jadvaliga ko'chiriladi (qaytarish mumkin) va
    # points dan o'chiriladi. Yopilgan mavsumlarga tegilmaydi. Bir marta ishlaydi.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS qayta_test (user_id INTEGER PRIMARY KEY, eski TEXT, yangi TEXT, vaqt TEXT NOT NULL)")
    # Yopilgan mavsumlar tarixi muhrlanadi: fakultet almashgan odamning eski ballari tarixda o'z joyida qolsin
    conn.execute("CREATE TABLE IF NOT EXISTS mavsum_muhr (season_id INTEGER PRIMARY KEY, entry TEXT NOT NULL)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS points_arxiv ("
        " user_id INTEGER, season_id INTEGER, source_type TEXT, source_ref TEXT,"
        " points INTEGER, created_at TEXT, sabab TEXT)")
    if not conn.execute("SELECT 1 FROM settings WHERE key='exam_olib_tashlandi'").fetchone():
        faol = [r[0] for r in conn.execute("SELECT id FROM seasons WHERE status='active'")]
        for sid in faol:
            conn.execute(
                "INSERT INTO points_arxiv SELECT user_id, season_id, source_type, source_ref, points, "
                "created_at, 'imtihon_ochirildi' FROM points WHERE season_id=? AND source_type='film_quiz'", (sid,))
            conn.execute("DELETE FROM points WHERE season_id=? AND source_type='film_quiz'", (sid,))
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('exam_olib_tashlandi', ?)",
                     (_utc_iso(now_tk()),))

    # Chat: javob, tahrir, o'chirish. `rev` - o'zgarish raqami: yangi xabar,
    # tahrir, o'chirish va reaksiya uni oshiradi; ilova "shu raqamdan keyin
    # nima o'zgardi?" deb so'raydi va hammasini birdaniga oladi.
    chat_cols = [r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")]
    if "reply_to" not in chat_cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN reply_to INTEGER")
    if "edited_at" not in chat_cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN edited_at TEXT")
    if "deleted" not in chat_cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0")
    if "rev" not in chat_cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN rev INTEGER")
        conn.execute("UPDATE chat_messages SET rev = id")
    # Shaxmat taklifi kartasi: xabar shu o'yinga bog'lanadi (hpchess.py).
    if "chess" not in chat_cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN chess TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_chess ON chat_messages(chess)")
    # Duel taklifi kartasi: xabar do'stona duelga bog'lanadi (hpduel.py). Jadval shu yerda ham yaratiladi -
    # chat so'rovi unga ulanadi (hpduel hali ishga tushmagan bo'lsa ham xato bermasin).
    if "duel" not in chat_cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN duel INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_duel ON chat_messages(duel)")
    conn.execute(DUEL_MATCH_DDL)
    # Toshchalar va Maxluqlar jangi taklifi kartasi (hptosh, hpmjang) - duel kabi
    for kol in ("tosh", "mjang", "poyga"):
        if kol not in chat_cols:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN %s INTEGER" % kol)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_%s ON chat_messages(%s)" % (kol, kol))
    conn.execute(TOSH_MATCH_DDL)
    conn.execute(MJ_MATCH_DDL)
    conn.execute(PG_DOST_DDL)
    # Maxsus xabar turi: "join" - yangi saralangan o'quvchiga xush kelibsiz.
    if "kind" not in chat_cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN kind TEXT")
    # Karta vaqt nazoratini ko'rsatadi - ustunlar hpchess.migrate dan oldin ham bo'lsin.
    chess_cols = [r[1] for r in conn.execute("PRAGMA table_info(chess_games)")]
    if "base" not in chess_cols:
        conn.execute("ALTER TABLE chess_games ADD COLUMN base INTEGER NOT NULL DEFAULT 300")
    if "inc" not in chess_cols:
        conn.execute("ALTER TABLE chess_games ADD COLUMN inc INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_rev ON chat_messages(rev)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_house_rev ON chat_messages(house, rev)")
    # Shaxsiy suhbat "dm:<kichik>:<katta>" - ikkinchi odam bo'yicha topish uchun (chat_dm_list butun chatni o'qimasin)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_dm2 ON chat_messages(" + _DM2 + ", house, id) "
                 "WHERE house >= 'dm:' AND house < 'dm;'")
    # O'qilmaganlar soni faqat indeksdan sanaladi (xabar qatorlari o'qilmaydi)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_ochiq ON chat_messages(house, id, user_id) WHERE deleted=0")

    # Saralanganlar tasmasi va do'stlar reytingi 16 ming odamni to'liq o'qib saralamasin
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_sorted ON users(sorted_at) WHERE house IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_refs ON users(refs) WHERE refs > 0")

    # 1) Eski `points.house` dan foydalanuvchilarni tiklaymiz. Ustun
    #    tushirilgandan keyin bu ma'lumot yo'qoladi, shuning uchun avval.
    cols = [r[1] for r in conn.execute("PRAGMA table_info(points)")]
    if "house" in cols:
        conn.execute(
            "INSERT OR IGNORE INTO users (user_id, first_name, house, sorted_at, created_at) "
            "SELECT p.user_id, NULL, p.house, NULL, ? FROM points p "
            "WHERE p.house IS NOT NULL AND p.house <> 'none' "
            "GROUP BY p.user_id", (stamp,))

    # 2) users_db.json - fakultet va ismlarning manbai (eng oxirgi saralanish).
    #    Yuqoridagi qadam qo'ygan qiymatni ham to'g'rilaydi.
    # users_db.json 2026-09-30 da muzlatildi va events jadvaliga ko'chdi - shundan
    # keyin undan fakultetni qayta tiklash kerak emas (va xavfli: eski qiymat qaytib qoladi).
    json_done = conn.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone() and \
        conn.execute("SELECT 1 FROM settings WHERE key='events_from_json'").fetchone()
    for uid, house, when, first_name, uname in ([] if json_done else _houses_from_json(users_json)):
        conn.execute(
            "INSERT INTO users (user_id, first_name, username, house, sorted_at, created_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "house=COALESCE(excluded.house, users.house), "
            "sorted_at=COALESCE(users.sorted_at, excluded.sorted_at), "
            "first_name=COALESCE(excluded.first_name, users.first_name), "
            "username=COALESCE(excluded.username, users.username)",
            (uid, first_name, uname, house, when, stamp))

    # 3) points jadvalini 2.0/3.0 ko'rinishiga keltiramiz: `house` ustuni olib
    #    tashlanadi va users ga tashqi kalit qo'shiladi. Jadval qayta
    #    quriladi - ALTER bilan tashqi kalit qo'shib bo'lmaydi.
    if "house" in cols:
        # Tashqi kalit buzilmasligi uchun har bir user_id users da bo'lsin
        conn.execute(
            "INSERT OR IGNORE INTO users (user_id, first_name, house, sorted_at, created_at) "
            "SELECT DISTINCT user_id, NULL, NULL, NULL, ? FROM points", (stamp,))

        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP INDEX IF EXISTS idx_points_season_house")
        conn.execute("""
            CREATE TABLE points_v2 (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL REFERENCES users(user_id),
                season_id   INTEGER NOT NULL REFERENCES seasons(id),
                source_type TEXT NOT NULL CHECK (source_type IN ('film_open','film_quiz','daily')),
                source_ref  TEXT NOT NULL,
                points      INTEGER NOT NULL,
                created_at  TEXT NOT NULL,
                UNIQUE (user_id, season_id, source_type, source_ref)
            )""")
        conn.execute(
            "INSERT INTO points_v2 (id, user_id, season_id, source_type, "
            "source_ref, points, created_at) "
            "SELECT id, user_id, season_id, source_type, source_ref, points, "
            "created_at FROM points")
        conn.execute("DROP TABLE points")
        conn.execute("ALTER TABLE points_v2 RENAME TO points")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_points_season_user "
                     "ON points(season_id, user_id)")
        conn.execute("PRAGMA foreign_keys = ON")
        logging.info("Kubok migratsiyasi: points.house olib tashlandi")

    # 3) points.source_type cheklovi barcha ball turlarini qabul qilsin
    #    (avval shaxmat, keyin 'referral' qo'shildi). Cheklovda yo'q tur
    #    bazaga tushmay, xato try/except ichida jimgina yo'qolardi. SQLite da
    #    CHECK ni ALTER bilan o'zgartirib bo'lmaydi - jadval qayta quriladi.
    ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='points'"
    ).fetchone()
    if ddl and "'referral'" not in (ddl[0] or ""):
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("""
            CREATE TABLE points_v3 (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL REFERENCES users(user_id),
                season_id   INTEGER NOT NULL REFERENCES seasons(id),
                source_type TEXT NOT NULL CHECK (source_type IN
                                ('film_open','film_quiz','daily',
                                 'chess_win','chess_draw','referral')),
                source_ref  TEXT NOT NULL,
                points      INTEGER NOT NULL,
                created_at  TEXT NOT NULL,
                UNIQUE (user_id, season_id, source_type, source_ref)
            )""")
        conn.execute(
            "INSERT INTO points_v3 (id, user_id, season_id, source_type, "
            "source_ref, points, created_at) "
            "SELECT id, user_id, season_id, source_type, source_ref, points, "
            "created_at FROM points")
        conn.execute("DROP TABLE points")
        conn.execute("ALTER TABLE points_v3 RENAME TO points")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_points_season_user "
                     "ON points(season_id, user_id)")
        conn.execute("PRAGMA foreign_keys = ON")
        logging.info("Kubok migratsiyasi: points cheklovi yangilandi (referral)")

    # 4) Kunlik sandiq ballari ('sandiq', 2026-10-05) - cheklovga yangi tur qo'shiladi (xuddi shu usul).
    ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='points'"
    ).fetchone()
    if ddl and "'sandiq'" not in (ddl[0] or ""):
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("""
            CREATE TABLE points_v4 (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL REFERENCES users(user_id),
                season_id   INTEGER NOT NULL REFERENCES seasons(id),
                source_type TEXT NOT NULL CHECK (source_type IN
                                ('film_open','film_quiz','daily',
                                 'chess_win','chess_draw','referral','sandiq')),
                source_ref  TEXT NOT NULL,
                points      INTEGER NOT NULL,
                created_at  TEXT NOT NULL,
                UNIQUE (user_id, season_id, source_type, source_ref)
            )""")
        conn.execute(
            "INSERT INTO points_v4 (id, user_id, season_id, source_type, "
            "source_ref, points, created_at) "
            "SELECT id, user_id, season_id, source_type, source_ref, points, "
            "created_at FROM points")
        conn.execute("DROP TABLE points")
        conn.execute("ALTER TABLE points_v4 RENAME TO points")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_points_season_user "
                     "ON points(season_id, user_id)")
        conn.execute("PRAGMA foreign_keys = ON")
        logging.info("Kubok migratsiyasi: points cheklovi yangilandi (sandiq)")

    # 5) Darslar ballari ('dars', 2026-10-07) - xuddi shu usul.
    ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='points'"
    ).fetchone()
    if ddl and "'dars'" not in (ddl[0] or ""):
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("""
            CREATE TABLE points_v5 (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL REFERENCES users(user_id),
                season_id   INTEGER NOT NULL REFERENCES seasons(id),
                source_type TEXT NOT NULL CHECK (source_type IN
                                ('film_open','film_quiz','daily',
                                 'chess_win','chess_draw','referral','sandiq','dars')),
                source_ref  TEXT NOT NULL,
                points      INTEGER NOT NULL,
                created_at  TEXT NOT NULL,
                UNIQUE (user_id, season_id, source_type, source_ref)
            )""")
        conn.execute(
            "INSERT INTO points_v5 (id, user_id, season_id, source_type, "
            "source_ref, points, created_at) "
            "SELECT id, user_id, season_id, source_type, source_ref, points, "
            "created_at FROM points")
        conn.execute("DROP TABLE points")
        conn.execute("ALTER TABLE points_v5 RENAME TO points")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_points_season_user "
                     "ON points(season_id, user_id)")
        conn.execute("PRAGMA foreign_keys = ON")
        logging.info("Kubok migratsiyasi: points cheklovi yangilandi (dars)")


def _questions_dir():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    for c in (os.getenv("HP_QUESTIONS_DIR", "/app/questions"),
              os.path.join(base_dir, "questions"),
              os.path.join(base_dir, "data", "questions")):
        if os.path.isdir(c):
            return c
    return None


def _read_question_files(questions_dir):
    """questions/*.json dagi savollar. Biror fayl buzuq bo'lsa - None
    (shunda sinxronlash umuman bajarilmaydi, hech narsa o'chirilmaydi).

    Fayl formati - ro'yxat:
      {"key": "hp1-01", "kind": "film", "film_part": 1, "correct": 2,
       "uz": {"q": "...", "a": ["", "", "", ""]}, "ru": {...}, "en": {...},
       "was": "eski o'zbekcha matn"}   # ixtiyoriy: matn o'zgargan eski savol
    `key` O'ZGARMAYDI - javoblar tarixi shu savolga bog'langan."""
    items, keys = [], set()
    for filename in sorted(os.listdir(questions_dir)):
        if not filename.endswith(".json"):
            continue
        try:
            with open(os.path.join(questions_dir, filename), encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            logging.error("Savollar fayli o'qilmadi (%s): %s", filename, e)
            return None
        for q in data:
            key, kind, uz = q.get("key"), q.get("kind"), q.get("uz") or {}
            ok = (isinstance(key, str) and key and key not in keys
                  and kind in ("film", "daily")
                  and (kind == "daily" or q.get("film_part") in range(1, FILM_PARTS + 1))
                  and isinstance(q.get("correct"), int) and 0 <= q["correct"] <= 3
                  and uz.get("q") and len(uz.get("a") or []) == 4
                  and all(len((q.get(l) or {}).get("a") or [0] * 4) == 4 for l in ("ru", "en")))
            if not ok:
                logging.error("Savol yaroqsiz (%s): %s", filename, key or uz.get("q"))
                return None
            keys.add(key)
            items.append(q)
    return items


def _dedupe_questions(conn):
    """Kalitsiz AYNAN bir xil savollarni bittaga birlashtiradi.

    Jonli bazada 108 ta savol ikki marta yuklangan edi (id 1-108 va 109-216):
    bir odamga bir haftada bitta savol ikki marta tushardi, kunlik savollar
    ham ikki barobar sekin almashardi. Havolalar (javoblar, biriktirishlar,
    kunlik jadval) eng kichik id ga ko'chiriladi, takror qator o'chiriladi.
    Ikkala nusxaga javob bergan bo'lsa - birinchisi qoladi (ball tarixiga
    tegilmaydi)."""
    pairs = conn.execute(
        "SELECT q.id AS dup, (SELECT MIN(o.id) FROM questions o WHERE o.qkey IS NULL "
        "  AND o.kind=q.kind AND IFNULL(o.film_part,0)=IFNULL(q.film_part,0) AND o.body=q.body "
        "  AND o.options=q.options AND o.correct_index=q.correct_index) AS keep "
        "FROM questions q WHERE q.qkey IS NULL").fetchall()
    n = 0
    for p in pairs:
        dup, keep = p["dup"], p["keep"]
        if dup == keep:
            continue
        for table in ("answers", "question_assignments"):
            conn.execute("UPDATE OR IGNORE %s SET question_id=? WHERE question_id=?" % table, (keep, dup))
            conn.execute("DELETE FROM %s WHERE question_id=?" % table, (dup,))
        conn.execute("UPDATE daily_schedule SET question_id=? WHERE question_id=?", (keep, dup))
        conn.execute("DELETE FROM questions WHERE id=?", (dup,))
        n += 1
    if n:
        logging.info("Savollar: %d ta takror nusxa birlashtirildi", n)
    return n


def _sync_questions(questions_dir=None):
    """Fayldagi savollarni bazaga moslaydi: yangisini qo'shadi, o'zgarganini
    yangilaydi, fayldan olib tashlanganini o'chiradi (is_active=0).
    Savol raqami (id) saqlanadi - javoblar va biriktirishlar buzilmaydi.
    Kalitsiz eski savollar o'zbekcha matni (yoki "was") bo'yicha topiladi."""
    questions_dir = questions_dir or _questions_dir()
    if not questions_dir:
        return None
    items = _read_question_files(questions_dir)
    if not items:
        return None
    conn = _connect()
    try:
        _dedupe_questions(conn)
        by_key = {r["qkey"]: r["id"] for r in conn.execute(
            "SELECT id, qkey FROM questions WHERE qkey IS NOT NULL")}
        legacy = {}
        for r in conn.execute("SELECT id, kind, film_part, body FROM questions WHERE qkey IS NULL"):
            legacy.setdefault((r["kind"], r["film_part"], r["body"]), r["id"])
        added = matched = 0
        for q in items:
            part = q.get("film_part") if q["kind"] == "film" else None
            tr = {l: q[l] for l in ("ru", "en") if q.get(l)}
            vals = (q["kind"], part, q["uz"]["q"], json.dumps(q["uz"]["a"], ensure_ascii=False),
                    q["correct"], json.dumps(tr, ensure_ascii=False) if tr else None)
            qid = by_key.get(q["key"])
            if qid is None:
                was = q.get("was") or []
                for body in [q["uz"]["q"]] + (was if isinstance(was, list) else [was]):
                    qid = legacy.pop((q["kind"], part, body), None)
                    if qid is not None:
                        matched += 1
                        break
            if qid is None:
                conn.execute(
                    "INSERT INTO questions (kind, film_part, lang, body, options, correct_index, "
                    "tr, qkey, is_active) VALUES (?,?,'uz',?,?,?,?,?,1)", vals + (q["key"],))
                added += 1
            else:
                conn.execute(
                    "UPDATE questions SET kind=?, film_part=?, body=?, options=?, correct_index=?, "
                    "tr=?, qkey=?, is_active=1 WHERE id=?", vals + (q["key"], qid))
        keys = [q["key"] for q in items]
        off = conn.execute(
            "UPDATE questions SET is_active=0 WHERE is_active=1 AND (qkey IS NULL OR qkey NOT IN (%s))"
            % ",".join("?" * len(keys)), keys).rowcount
        conn.commit()
        res = {"total": len(items), "added": added, "matched": matched, "off": off}
        logging.info("Savollar: %(total)d ta faylda, %(added)d yangi, %(matched)d eskisiga "
                     "bog'landi, %(off)d o'chirildi", res)
        return res
    finally:
        conn.close()


def _init(users_json):
    conn = _connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn, users_json)
        conn.commit()
        _takror_mavsumlar(conn)
        _ensure_season(conn)
    finally:
        conn.close()
        _hovuz_yop()
    try:
        _sync_questions()
    except Exception as e:
        logging.error("Savollarni avtomatik yuklashda xato: %s", e)


async def init(users_json="/app/users_db.json"):
    """Bazani yaratadi, 1.0 dan ko'chiradi, joriy mavsumni ta'minlaydi."""
    await asyncio.to_thread(_init, users_json)
    logging.info("Xogvarts kubogi bazasi tayyor: %s", DB_PATH)


# ---------------------------------------------------------------- foydalanuvchi

def _toza_nom(first_name=None, username=None):
    """Telegram ismi va username -> bazadagi ko'rinishi (yo'q bo'lsa None)."""
    clean_name = first_name.strip()[:32].split()[0] if first_name else None

    clean_uname = None
    if username:
        clean_uname = username.replace("@", "").strip()
        if clean_uname.lower() in ("yo'q", "none", ""):
            clean_uname = None
    return clean_name, clean_uname


def _touch_kerakmi(conn, user_id, first_name=None, username=None):
    """_touch_user bazada biror narsani o'zgartiradimi (faqat o'qiydi). Aksariyat so'rovda - yo'q: ism o'sha-o'sha."""
    r = conn.execute("SELECT first_name, username, house FROM users WHERE user_id=?", (int(user_id),)).fetchone()
    if not r:
        return True
    nom, uname = _toza_nom(first_name, username)
    return bool((nom and nom != r["first_name"] and r["house"] != DIREKTOR) or (uname and uname != r["username"]))


def _touch_user(conn, user_id, first_name=None, username=None):
    """DIQQAT: bu yozuv chaqiruvchining tranzaksiyasini ham ochadi (xarid, ball chegarasi shunga tayanadi -
    ikki so'rov bir vaqtda kelsa navbatda turadi), shuning uchun bu yerda "o'zgarmagan" deb o'tkazib yuborilmaydi."""
    stamp = _utc_iso(now_tk())
    clean_name, clean_uname = _toza_nom(first_name, username)

    if clean_name or clean_uname:
        conn.execute(
            "INSERT INTO users (user_id, first_name, username, house, sorted_at, created_at) "
            "VALUES (?,?,?,NULL,NULL,?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "first_name=CASE WHEN users.house=? THEN users.first_name "
            "ELSE COALESCE(excluded.first_name, users.first_name) END, "
            "username=COALESCE(excluded.username, users.username)",
            (int(user_id), clean_name, clean_uname, stamp, DIREKTOR))
    else:
        conn.execute(
            "INSERT OR IGNORE INTO users (user_id, first_name, username, house, sorted_at, created_at) "
            "VALUES (?,NULL,NULL,NULL,NULL,?)", (int(user_id), stamp))


def _tanish(user_id, first_name=None, username=None, conn=None):
    with _ulanish(conn) as conn:
        if _touch_kerakmi(conn, user_id, first_name, username):
            _touch_user(conn, user_id, first_name, username)
            conn.commit()


async def touch_user(user_id, first_name=None, username=None):
    """Foydalanuvchini ro'yxatga oladi yoki ismini yangilaydi."""
    return await asyncio.to_thread(_tanish, user_id, first_name, username)


def _set_lang(user_id, lang):
    conn = _connect()
    try:
        _touch_user(conn, user_id)
        conn.execute("UPDATE users SET lang=? WHERE user_id=?", (lang, int(user_id)))
        conn.commit()
    finally:
        conn.close()


async def set_lang(user_id, lang):
    """Botdagi tilni saqlaydi."""
    await asyncio.to_thread(_set_lang, user_id, lang)


def _get_lang(user_id):
    conn = _connect()
    try:
        row = conn.execute("SELECT lang FROM users WHERE user_id=?",
                           (int(user_id),)).fetchone()
        return row["lang"] if row and row["lang"] else None
    finally:
        conn.close()


async def get_lang(user_id):
    """Tanlangan til yoki None (hali tanlamagan)."""
    return await asyncio.to_thread(_get_lang, user_id)


def _get_house(user_id):
    conn = _connect()
    try:
        row = conn.execute("SELECT house FROM users WHERE user_id=?",
                           (int(user_id),)).fetchone()
        return row["house"] if row else None
    finally:
        conn.close()


UY_KESH = 60               # soniya: alohida jarayondagi skript fakultetni o'zgartirsa ham shuncha vaqtda ko'rinadi
_uy_kesh = {}              # uid -> (fakultet, time.monotonic())
_uy_avlod = [0]            # fakultet yozilganda oshadi: yozishdan oldin o'qilgan eski qiymat keshga tushmasin


def _uy_ozgardi(user_id):
    """Fakultet yozilib, commit qilingandan KEYIN chaqiriladi."""
    _uy_avlod[0] += 1
    _uy_kesh.pop(int(user_id), None)
    _joriy_eskirdi()


async def get_house(user_id):
    """Foydalanuvchi fakulteti yoki None. Fakultet umrbod — o'zgarmaydi.
    "Shu yerdaman" belgisi va chat har safar so'raydi - xotiradan beriladi. Ball va xarid tekshiruvi uchun EMAS
    (u yerda _get_house). None eslanmaydi: hozirgina saralangan odam kutib qolmasin."""
    uid = int(user_id)
    bor = _uy_kesh.get(uid)
    if bor and time.monotonic() - bor[1] < UY_KESH:
        return bor[0]
    avlod = _uy_avlod[0]
    house = await asyncio.to_thread(_get_house, uid)
    if house and avlod == _uy_avlod[0]:
        _uy_kesh[uid] = (house, time.monotonic())
    return house


# ---------------------------------------------------------------- referal
# Ikki bosqich (Marvel botidagidek):
#   1. Havola bosilganda - faqat KIM taklif qilgani yoziladi, ball yo'q.
#   2. Do'st kanalga obuna bo'lganda - taklif qilganga +1.
# Havolani bosib, obuna bo'lmay ketganlar sanalmaydi - ball qadrsizlanmasin.

def _remember_inviter(user_id, inviter_id):
    user_id, inviter_id = int(user_id), int(inviter_id)
    if user_id == inviter_id:                 # o'zini o'zi taklif qila olmaydi
        return False
    conn = _connect()
    try:
        # Taklif qilgan bazada bo'lishi SHART - aks holda istalgan raqam
        # bilan qalbaki havola yasab, begona id ga ball yig'ish mumkin edi.
        if not conn.execute("SELECT 1 FROM users WHERE user_id=?",
                            (inviter_id,)).fetchone():
            return False
        _touch_user(conn, user_id)
        # Birinchi taklif qilgan yutadi: invited_by faqat bo'sh bo'lsa yoziladi.
        cur = conn.execute(
            "UPDATE users SET invited_by=?, invited_at=? "
            "WHERE user_id=? AND invited_by IS NULL AND ref_awarded_at IS NULL",
            (inviter_id, _utc_iso(now_tk()), user_id))
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


async def remember_inviter(user_id, inviter_id):
    """Yangi odamni taklif qilganga biriktiradi. Yozildimi - True/False."""
    return await asyncio.to_thread(_remember_inviter, user_id, inviter_id)


def _award_referral(user_id):
    conn = _connect()
    try:
        # Mavsum ENG AVVAL: yangi hafta boshlangan bo'lsa _ensure_season o'zi
        # commit qiladi - bu pastdagi tranzaksiyani yarmida saqlab qo'ymasin.
        season = _ensure_season(conn)
        # Bitta UPDATE - ikki so'rov bir vaqtda kelsa ham ball bir marta
        # beriladi (SQLite yozishni navbat bilan bajaradi).
        cur = conn.execute(
            "UPDATE users SET ref_awarded_at=? "
            "WHERE user_id=? AND invited_by IS NOT NULL AND ref_awarded_at IS NULL",
            (_utc_iso(now_tk()), int(user_id)))
        if cur.rowcount != 1:
            conn.rollback()
            return None, 0
        inviter_id = conn.execute("SELECT invited_by FROM users WHERE user_id=?",
                                  (int(user_id),)).fetchone()["invited_by"]
        conn.execute("UPDATE users SET refs = refs + 1 WHERE user_id=?",
                     (inviter_id,))
        # Kubok bali ham - xuddi shu tranzaksiyada: yo ikkalasi, yo hech biri.
        # Fakultet shart emas: reyting users bilan JOIN orqali hisoblanadi,
        # keyinroq saralansa ball fakultetiga qo'shiladi (award() dagidek).
        conn.execute(
            "INSERT OR IGNORE INTO points "
            "(user_id, season_id, source_type, source_ref, points, created_at) "
            "VALUES (?,?,'referral',?,?,?)",
            (inviter_id, season["id"], str(int(user_id)), PTS_REFERRAL,
             _utc_iso(now_tk())))
        refs = conn.execute("SELECT refs FROM users WHERE user_id=?",
                            (inviter_id,)).fetchone()["refs"]
        conn.commit()
        _joriy_eskirdi()
        return inviter_id, refs
    finally:
        conn.close()


async def award_referral(user_id):
    """Obuna tasdiqlanganda chaqiriladi. Qaytaradi: (taklif qilgan id,
    uning yangi bali) yoki (None, 0) - ball berilmadi yoki allaqachon berilgan."""
    return await asyncio.to_thread(_award_referral, user_id)


def _referral_count(user_id):
    conn = _connect()
    try:
        row = conn.execute("SELECT refs FROM users WHERE user_id=?",
                           (int(user_id),)).fetchone()
        return int(row["refs"]) if row else 0
    finally:
        conn.close()


async def referral_count(user_id):
    """Shu odam nechta do'st keltirgan."""
    return await asyncio.to_thread(_referral_count, user_id)


# ---------------------------------------------------------------- manba
# Reklama havolasi: t.me/<bot>?start=src_kanal yoki watch_hp1_uz-skanal.
# Faqat yangi odam uchun va faqat BIRINCHI manba - qaysi reklama odamni
# olib kelganini bilish uchun.

def _remember_source(user_id, code):
    conn = _connect()
    try:
        _touch_user(conn, user_id)
        cur = conn.execute(
            "UPDATE users SET source=?, source_at=? "
            "WHERE user_id=? AND source IS NULL",
            (code, _utc_iso(now_tk()), int(user_id)))
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


async def remember_source(user_id, code):
    return await asyncio.to_thread(_remember_source, user_id, code)


def _source_report():
    conn = _connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        rows = conn.execute(
            "SELECT source, COUNT(*) n FROM users WHERE source IS NOT NULL "
            "GROUP BY source ORDER BY n DESC").fetchall()
        referred = conn.execute(
            "SELECT COUNT(*) FROM users WHERE ref_awarded_at IS NOT NULL").fetchone()[0]
        attached = conn.execute(
            "SELECT COUNT(*) FROM users WHERE invited_by IS NOT NULL").fetchone()[0]
        return {"total": total,
                "sources": [(r["source"], r["n"]) for r in rows],
                "referred": referred, "attached": attached}
    finally:
        conn.close()


async def source_report():
    """Admin hisoboti uchun: jami, manbalar bo'yicha, do'st taklifi bilan."""
    return await asyncio.to_thread(_source_report)


# Darajalar: (kerakli do'stlar soni, kod), kattadan kichikka.
RANKS = [
    (50, "great_wizard"),
    (20, "auror"),
    (10, "quidditch_captain"),
    (5,  "prefect"),
    (1,  "first_year"),
    (0,  "muggle"),
]

# Nomlar shu yerda - bot xabari ham, ilova ham shu yerdan oladi.
RANK_NAMES = {
    "uz": {"great_wizard": "Buyuk sehrgar", "auror": "Auror",
           "quidditch_captain": "Kvidich sardori", "prefect": "Prefekt",
           "first_year": "Birinchi kurs talabasi", "muggle": "Maggl"},
    "ru": {"great_wizard": "Великий волшебник", "auror": "Аврор",
           "quidditch_captain": "Капитан по квиддичу", "prefect": "Староста",
           "first_year": "Первокурсник", "muggle": "Маггл"},
    "en": {"great_wizard": "Great Wizard", "auror": "Auror",
           "quidditch_captain": "Quidditch Captain", "prefect": "Prefect",
           "first_year": "First-year", "muggle": "Muggle"},
}

REF_TOP = 10


def rank_of(refs):
    """Do'stlar soniga qarab daraja kodi."""
    for need, code in RANKS:
        if refs >= need:
            return code
    return RANKS[-1][1]


def rank_name(refs, lang="uz"):
    names = RANK_NAMES.get(lang) or RANK_NAMES["uz"]
    return names[rank_of(refs)]


def _next_rank(refs):
    """Keyingi daraja: (kerakli son, kod) yoki None - eng yuqorisida."""
    for need, code in reversed(RANKS):
        if need > refs:
            return need, code
    return None


def _referral_board(user_id, lang="uz"):
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT user_id, first_name, house, refs FROM users "
            "WHERE refs > 0 AND user_id > 0 "
            "ORDER BY refs DESC, COALESCE(ref_awarded_at, created_at) ASC, "
            "user_id ASC").fetchall()
        mine = conn.execute("SELECT refs FROM users WHERE user_id=?",
                            (int(user_id),)).fetchone()
        my_refs = int(mine["refs"]) if mine else 0

        top, place = [], None
        for i, r in enumerate(rows):
            if r["user_id"] == int(user_id):
                place = i + 1
            if i < REF_TOP:
                top.append({"pos": i + 1, "uid": r["user_id"], "name": r["first_name"] or "Sehrgar",
                            "house": r["house"], "refs": int(r["refs"]),
                            "me": r["user_id"] == int(user_id)})

        names = RANK_NAMES.get(lang) or RANK_NAMES["uz"]
        nxt = _next_rank(my_refs)
        return {
            "top": top,
            "total": len(rows),
            "me": {
                "refs": my_refs,
                "place": place,                   # None - hali do'st yo'q
                "rank": rank_of(my_refs),
                "rank_name": names[rank_of(my_refs)],
                "next_need": nxt[0] if nxt else None,
                "next_name": names[nxt[1]] if nxt else None,
                "cup_points": my_refs * PTS_REFERRAL,
            },
            "ranks": [{"need": need, "code": code, "name": names[code]}
                      for need, code in reversed(RANKS)],
            "pts_per_friend": PTS_REFERRAL,
        }
    finally:
        conn.close()


async def referral_board(user_id, lang="uz"):
    """Ilovadagi reyting bo'limi uchun: TOP 10, o'z o'rni, darajalar."""
    return await asyncio.to_thread(_referral_board, user_id, lang)


def _resort_until(conn):
    row = conn.execute("SELECT value FROM settings WHERE key=?",
                       (RESORT_KEY,)).fetchone()
    return row["value"] if row and row["value"] else None


def _qayta_mumkin(conn, user_id, hozir=None):
    """Testni qayta topshirish mumkinmi: 19-sentabrgacha saralangan, hali qayta topshirmagan, muddat tugamagan."""
    if int(user_id) <= 0:
        return False
    hozir = hozir or datetime.now(timezone.utc)
    if hozir >= _parse_iso(QAYTA_GACHA):
        return False
    row = conn.execute("SELECT house, sorted_at FROM users WHERE user_id=?", (int(user_id),)).fetchone()
    if not row or not row["house"] or not row["sorted_at"]:
        return False
    if str(row["sorted_at"]).replace(" ", "T") >= QAYTA_CUT:
        return False
    return not conn.execute("SELECT 1 FROM qayta_test WHERE user_id=?", (int(user_id),)).fetchone()


def qayta_mumkin(user_id):
    conn = _connect()
    try:
        return _qayta_mumkin(conn, user_id)
    finally:
        conn.close()


def _muhrla(conn):
    """Yopilgan mavsumlarning tarixini (fakultet ballari, uchlik) bazaga muhrlaydi - keyin fakultet almashsa ham o'zgarmaydi."""
    rows = conn.execute("SELECT * FROM seasons ORDER BY starts_at, id").fetchall()
    bor = {r[0] for r in conn.execute("SELECT season_id FROM mavsum_muhr")}
    for number, row in enumerate(rows, 1):
        if row["status"] == "closed" and row["id"] not in bor:
            entry = _season_entry(conn, row, number)
            conn.execute("INSERT OR IGNORE INTO mavsum_muhr (season_id, entry) VALUES (?,?)",
                         (row["id"], json.dumps(entry, ensure_ascii=False)))


def _can_resort(user_id, conn=None):
    with _ulanish(conn) as conn:
        row = conn.execute("SELECT house FROM users WHERE user_id=?",
                           (int(user_id),)).fetchone()
        if not row or not row["house"]:
            return True, None            # hali saralanmagan - har doim mumkin
        if _qayta_mumkin(conn, user_id):
            return True, QAYTA_GACHA
        until = _resort_until(conn)
        if not until:
            return False, None
        end = _parse_iso(until)
        if end and datetime.now(timezone.utc) < end:
            return True, until
        return False, until


async def can_resort(user_id):
    """(mumkinmi, muhlat) — muhlat ichida eski foydalanuvchilar qayta saralanadi."""
    return await asyncio.to_thread(_can_resort, user_id)


def _set_house(user_id, house, first_name=None):
    if house not in HOUSES:
        return False
    conn = _connect()
    try:
        _touch_user(conn, user_id, first_name)
        row = conn.execute("SELECT house FROM users WHERE user_id=?",
                           (int(user_id),)).fetchone()
        old = row["house"] if row else None
        if old and _qayta_mumkin(conn, user_id):
            # Testni qayta topshirish (bir marta): sorted_at o'zgarmaydi - kurs va «eski o'quvchi» qoidalari saqlanadi
            _muhrla(conn)
            conn.execute("INSERT INTO qayta_test (user_id, eski, yangi, vaqt) VALUES (?,?,?,?)",
                         (int(user_id), old, house, _utc_iso(now_tk())))
            conn.execute("UPDATE users SET house=? WHERE user_id=?", (house, int(user_id)))
            conn.commit()
            _uy_ozgardi(user_id)
            return {"changed": old != house, "qayta": True}
        if old:
            # Fakultet allaqachon bor. Faqat muhlat ichida almashtiriladi.
            until = _resort_until(conn)
            end = _parse_iso(until) if until else None
            if not (end and datetime.now(timezone.utc) < end):
                return False
        clean_name = first_name.strip()[:32].split()[0] if first_name else None
        if clean_name:
            conn.execute("UPDATE users SET house=?, sorted_at=?, first_name=? WHERE user_id=?",
                         (house, _utc_iso(now_tk()), clean_name, int(user_id)))
        else:
            conn.execute("UPDATE users SET house=?, sorted_at=? WHERE user_id=?",
                         (house, _utc_iso(now_tk()), int(user_id)))
        conn.commit()
        _uy_ozgardi(user_id)
        return {"changed": old != house}
    finally:
        conn.close()


async def set_house(user_id, house, first_name=None):
    """Fakultetni yozadi. Umrbod: qayta yozish faqat muhlat ichida.
    Rad etilsa - False, aks holda {"changed": fakultet o'zgardimi}."""
    return await asyncio.to_thread(_set_house, user_id, house, first_name)


def _open_resort_window(days):
    conn = _connect()
    try:
        until = _utc_iso(now_tk() + timedelta(days=days))
        conn.execute("INSERT INTO settings (key, value) VALUES (?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (RESORT_KEY, until))
        conn.commit()
        return until
    finally:
        conn.close()


async def open_resort_window(days=7):
    """Qayta saralanish muhlatini ochadi (xabar yuborilgan kunda chaqiriladi)."""
    return await asyncio.to_thread(_open_resort_window, days)


def _sorted_users():
    conn = _connect()
    try:
        return [(r["user_id"], r["house"]) for r in conn.execute(
            "SELECT user_id, house FROM users WHERE house IS NOT NULL "
            "AND user_id > 0 ORDER BY user_id")]
    finally:
        conn.close()


async def sorted_users():
    """Fakulteti bor foydalanuvchilar — muhlat xabari uchun."""
    return await asyncio.to_thread(_sorted_users)


# ---------------------------------------------------------------- mavsum

_mavsum_qulf = threading.RLock()


def _faol_mavsum(conn):
    return conn.execute("SELECT * FROM seasons WHERE status='active' ORDER BY id DESC LIMIT 1").fetchone()


def _takror_mavsumlar(conn):
    """Bir haftaga ochilib qolgan bo'sh takror mavsumlarni olib tashlaydi va qaytarilmasligi uchun indeks qo'yadi.

    Faqat hech qaysi jadvalda izi yo'q VA shu haftaning boshqa mavsumi bor qatorlar olinadi; nusxasi seasons_takror da.
    Shu mavsum haqida ketgan bo'sh kubok xatlari ham yashiriladi (yumshoq o'chirish).
    """
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='idx_seasons_faol'").fetchone():
        return []
    jadval = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
              if r[0] != "seasons_takror" and any(c[1] == "season_id" for c in conn.execute("PRAGMA table_info(%s)" % r[0]))]
    hafta = {}
    for r in conn.execute("SELECT id, starts_at FROM seasons ORDER BY id").fetchall():
        izi = any(conn.execute("SELECT 1 FROM %s WHERE season_id=? LIMIT 1" % t, (r["id"],)).fetchone() for t in jadval)
        hafta.setdefault(r["starts_at"], []).append((r["id"], izi))
    olish = []
    for x in hafta.values():
        if len(x) > 1:
            bosh = [i for i, izi in x if not izi]
            olish += bosh if len(bosh) < len(x) else bosh[:-1]       # hammasi bo'sh bo'lsa - oxirgisi qoladi
    conn.execute("CREATE TABLE IF NOT EXISTS seasons_takror (id INTEGER PRIMARY KEY, starts_at TEXT, ends_at TEXT, "
                 "status TEXT, winner_house TEXT)")
    pochta = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pochta'").fetchone()
    for i in olish:
        conn.execute("INSERT OR IGNORE INTO seasons_takror SELECT id, starts_at, ends_at, status, winner_house FROM seasons WHERE id=?", (i,))
        conn.execute("DELETE FROM seasons WHERE id=?", (i,))
        if pochta:
            conn.execute("UPDATE pochta SET ochirildi=? WHERE tur='kubok' AND qadam=? AND ochirildi IS NULL",
                         (_utc_iso(now_tk()), str(i)))
    try:
        conn.execute("CREATE UNIQUE INDEX idx_seasons_faol ON seasons(starts_at) WHERE status='active'")
    except sqlite3.IntegrityError as e:
        logging.error("Takror faol mavsum qoldi, indeks qo'yilmadi: %s", e)
    conn.commit()
    if olish:
        logging.info("Takror mavsumlar olib tashlandi: %s", olish)
    return olish


def _ensure_season(conn):
    """Joriy haftaga mos faol mavsumni qaytaradi, kerak bo'lsa yaratadi.

    MUHIM: eskirgan mavsumni JIMGINA yopmaydi. 1.0 da shunday qilingan edi
    va natijada birinchi mavsum g'olibsiz, nishonsiz yopilib ketdi —
    ball bergan birinchi foydalanuvchi uni bexosdan yopib yuborgan.
    Endi to'liq yopish jarayoni chaqiriladi.
    """
    row = _faol_mavsum(conn)
    if row and row["starts_at"] == season_bounds()[0]:
        return dict(row)
    # Hafta almashdi. Shu lahzada bir necha so'rov birga keladi: eskisini yopish va yangisini ochish faqat bittasida,
    # qolganlari kutadi va tayyorini oladi (2026-12-31: har hafta bir nechta bo'sh takror hafta ochilib qolgan edi).
    conn.commit()                       # kutish paytida bazaning yozish qulfi ushlab turilmasin
    with _mavsum_qulf:
        row = _faol_mavsum(conn)
        starts, ends = season_bounds()
        if row:
            if row["starts_at"] == starts or _yopilmoqda["bor"]:     # bor - yopish ilgagi ichidan chaqirildi
                return dict(row)
            _finalize(conn, row["id"])      # g'olib + nishonlar
        conn.execute("INSERT OR IGNORE INTO seasons (starts_at, ends_at, status) VALUES (?,?,'active')", (starts, ends))
        conn.commit()
        return dict(_faol_mavsum(conn))


def _current_season():
    conn = _connect()
    try:
        return _ensure_season(conn)
    finally:
        conn.close()


async def current_season():
    return await asyncio.to_thread(_current_season)


_history_cache = {}        # yopilgan mavsum id -> tarix yozuvi (endi o'zgarmaydi)
# Joriy hafta yozuvi qisqa muddat eslanadi. Ball yoki fakultet yozilganda darhol eskiradi; yosh chegarasi - bazani
# alohida jarayondagi skript o'zgartirgan holat uchun.
JORIY_KESH = 15
_joriy_kesh = {}           # mavsum id -> (yozuv, time.monotonic())
_joriy_avlod = [0]


def _joriy_eskirdi():
    """Ball/fakultet yozilib, commit qilingandan KEYIN chaqiriladi."""
    _joriy_avlod[0] += 1
    _joriy_kesh.clear()


def _joriy_yozuv(conn, row, number):
    bor = _joriy_kesh.get(row["id"])
    if bor and time.monotonic() - bor[1] < JORIY_KESH and bor[0]["number"] == number:
        return bor[0]
    avlod = _joriy_avlod[0]
    entry = _season_entry(conn, row, number)
    if avlod == _joriy_avlod[0]:             # hisoblash paytida ball yozilgan bo'lsa eslanmaydi
        _joriy_kesh[row["id"]] = (entry, time.monotonic())
    return entry


def _season_entry(conn, row, number):
    """Bitta mavsum: yakuniy jadval, g'olib va haftaning eng ko'p ball to'plagan sehrgari."""
    table = _leaderboard(row["id"])
    table.sort(key=lambda x: (-(x["total_points"] or 0), HOUSES.index(x["house"])))
    top = conn.execute(
        "SELECT p.user_id, COALESCE(u.first_name, 'Sehrgar') AS name, u.house, "
        "SUM(p.points) AS pts, MIN(p.id) AS first_id "
        "FROM points p JOIN users u ON u.user_id = p.user_id "
        "WHERE p.season_id = ? AND u.house IN " + _UY_SQL + " AND p.user_id > 0 "
        "GROUP BY p.user_id ORDER BY pts DESC, first_id ASC LIMIT 3",
        (row["id"],)).fetchall()
    # Eng yaxshi uchlik (egasi, 2026-10-05); "best" - birinchisi, eski ilova nusxalari uchun qoldi
    uchlik = []
    for r in top:
        raw = (r["name"] or "Sehrgar").strip()
        uchlik.append({"uid": r["user_id"], "name": (raw.split()[0] if raw else "Sehrgar")[:20],
                       "house": r["house"], "points": r["pts"]})
    best = uchlik[0] if uchlik else None
    return {
        "id": row["id"], "number": number,
        "starts_at": row["starts_at"], "ends_at": row["ends_at"],
        "status": row["status"], "winner": row["winner_house"],
        "houses": [{"house": x["house"], "total_points": x["total_points"],
                    "active_members": x["active_members"], "by": x["by"]} for x in table],
        "best": best,
        "top": uchlik,
    }


def _cup_history():
    conn = _connect()
    try:
        _ensure_season(conn)
        rows = conn.execute("SELECT * FROM seasons ORDER BY starts_at, id").fetchall()
        seasons = []
        wins = {h: 0 for h in HOUSES}
        for number, row in enumerate(rows, 1):
            if row["status"] == "closed":
                entry = _history_cache.get(row["id"])
                if entry is None:
                    m = conn.execute("SELECT entry FROM mavsum_muhr WHERE season_id=?", (row["id"],)).fetchone()
                    if m:
                        entry = json.loads(m["entry"])
                        entry["number"] = number
                    else:
                        entry = _season_entry(conn, row, number)
                    _history_cache[row["id"]] = entry
                if row["winner_house"] in wins:
                    wins[row["winner_house"]] += 1
            else:
                entry = _joriy_yozuv(conn, row, number)
            seasons.append(entry)
        seasons.reverse()               # yangisi tepada
        return {"seasons": seasons, "wins": wins}
    finally:
        conn.close()


def kubok_men(uid):
    """Kubok marosimi uchun: o'quvchining har yopilgan haftadagi bali va galleon mukofoti {season_id: {ball, gal}}."""
    conn = _connect()
    try:
        out = {}
        for r in conn.execute("SELECT p.season_id, SUM(p.points) AS pts FROM points p JOIN seasons s ON s.id = p.season_id "
                              "WHERE p.user_id=? AND s.status='closed' GROUP BY p.season_id", (int(uid),)):
            out[str(r["season_id"])] = {"ball": r["pts"] or 0, "gal": 0}
        for r in conn.execute("SELECT season_id, jami FROM galleon_mukofot WHERE user_id=?", (int(uid),)):
            out.setdefault(str(r["season_id"]), {"ball": 0, "gal": 0})["gal"] = r["jami"] or 0
        return out
    finally:
        conn.close()


async def cup_history():
    """Barcha haftalar: g'olib, yakuniy ballar, haftaning sehrgari + kuboklar soni."""
    return await asyncio.to_thread(_cup_history)


def _last_winner(conn=None):
    with _ulanish(conn) as conn:
        row = conn.execute(
            "SELECT winner_house FROM seasons WHERE status='closed' "
            "ORDER BY id DESC LIMIT 1").fetchone()
        return row["winner_house"] if row else None


async def last_winner():
    """O'tgan (yopilgan) mavsum g'olibi yoki None."""
    return await asyncio.to_thread(_last_winner)


# ---------------------------------------------------------------- ball

# Hafta yopilishidan OLDIN chaqiriladigan ilgaklar: fn(bugun) - bugun = yopilayotgan haftadan keyingi kun (Toshkent).
# Kunlik bellashuv/rekord sovrinlari kun tugagach hisoblanadi; yakshanbaniki shu yerda - hafta yopilmasdan oldin - beriladi
# (2026-10-12 xatosi: yakshanba sovrinlari dushanba hisoblanib, yangi hafta kubogiga tushgan). hpdars ro'yxatdan o'tkazadi.
YOPISH_ILGAKLARI = []
_yopilmoqda = {"bor": False}


def _kun_mavsumi(conn, kun):
    """Toshkent kuni 'YYYY-MM-DD' tushadigan mavsum (yopilgan bo'lsa ham) yoki None."""
    y, m, d = (int(x) for x in kun.split("-"))
    payt = _utc_iso(datetime(y, m, d, 12, 0, tzinfo=TASHKENT))
    row = conn.execute("SELECT * FROM seasons WHERE starts_at <= ? AND ends_at >= ? ORDER BY id DESC LIMIT 1",
                       (payt, payt)).fetchone()
    return dict(row) if row else None


def _award(user_id, source_type, source_ref, pts, kun=None):
    """Ball yozadi. kun berilsa (kunlik bellashuv/rekord sovrini) - o'sha kun tushgan haftaga, aks holda joriy haftaga."""
    conn = _connect()
    try:
        _touch_user(conn, user_id)
        season = _kun_mavsumi(conn, kun) if kun else None
        if season and season["status"] != "active":
            logging.warning("Ball yopilgan haftaga yozildi: %s %s %s", user_id, source_ref, season["id"])
        if not season:
            season = _ensure_season(conn)
        cur = conn.execute(
            "INSERT OR IGNORE INTO points "
            "(user_id, season_id, source_type, source_ref, points, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (int(user_id), season["id"], source_type, str(source_ref),
             int(pts), _utc_iso(now_tk())))
        conn.commit()
        _joriy_eskirdi()
        # rowcount 0 -> UNIQUE cheklovi ushladi, ya'ni ball avval berilgan
        return cur.rowcount > 0
    finally:
        conn.close()


async def award(user_id, source_type, source_ref, pts):
    """Ball beradi. Takroriy urinish bo'lsa False qaytaradi.

    Takrorlanishni baza o'zi to'sadi (UNIQUE), kodda tekshirish shart emas.
    Fakultet bu yerda talab qilinmaydi: reyting `users` bilan JOIN orqali
    hisoblanadi, ya'ni keyinroq saralangan odamning oldingi ballari ham
    fakultetiga qo'shiladi.
    """
    return await asyncio.to_thread(_award, user_id, source_type, source_ref, pts)


def _award_chess(user_id, game_id, result):
    """Jonli shaxmat natijasi uchun ball. `result`: "win" yoki "draw"."""
    if result == "win":
        source_type, pts = "chess_win", PTS_CHESS_WIN
    elif result == "draw":
        source_type, pts = "chess_draw", PTS_CHESS_DRAW
    else:
        return {"ok": False, "error": "bad_result", "points": 0}

    conn = _connect()
    try:
        _touch_user(conn, user_id)
        season = _ensure_season(conn)

        # Mavsumdagi cheklov. Ayni o'yin uchun ball avval berilgan bo'lsa
        # ham shu son ichida turadi - pastdagi UNIQUE uni ikkinchi marta
        # o'tkazmaydi.
        used = conn.execute(
            "SELECT COUNT(*) FROM points WHERE user_id=? AND season_id=? "
            "AND source_type IN ('chess_win','chess_draw')",
            (int(user_id), season["id"])).fetchone()[0]
        if used >= CHESS_MAX_PER_SEASON:
            return {"ok": False, "error": "limit", "points": 0,
                    "used": used, "limit": CHESS_MAX_PER_SEASON}

        cur = conn.execute(
            "INSERT OR IGNORE INTO points "
            "(user_id, season_id, source_type, source_ref, points, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (int(user_id), season["id"], source_type, str(game_id), int(pts),
             _utc_iso(now_tk())))
        conn.commit()
        _joriy_eskirdi()
        if cur.rowcount == 0:
            # Shu o'yin uchun ball allaqachon berilgan
            return {"ok": False, "error": "already", "points": 0,
                    "used": used, "limit": CHESS_MAX_PER_SEASON}
        return {"ok": True, "points": pts,
                "used": used + 1, "limit": CHESS_MAX_PER_SEASON}
    finally:
        conn.close()


async def award_chess(user_id, game_id, result):
    """Shaxmat balli. Mavsumdagi cheklovni ham tekshiradi."""
    return await asyncio.to_thread(_award_chess, user_id, game_id, result)


# ---------------------------------------------------------------- reyting

_ACTIVE_SQL = """
WITH active AS (
    SELECT p.user_id, u.house, SUM(p.points) AS pts
    FROM points p
    JOIN users u ON u.user_id = p.user_id
    WHERE p.season_id = ? AND u.house IN %s AND p.user_id > 0
    GROUP BY p.user_id, u.house
    HAVING SUM(p.points) >= ?
)
SELECT house,
       COUNT(*)                          AS active_members,
       SUM(pts)                          AS total_points,
       CAST(SUM(pts) AS REAL) / COUNT(*) AS avg_points
FROM active
GROUP BY house
ORDER BY total_points DESC
""" % _UY_SQL


def _empty_by():
    return {k: 0 for k in SOURCE_KEYS}


def _by_source(conn, season_id, key_sql, where_sql, args):
    """{kalit: {manba: ball}} - kalit fakultet yoki odam bo'yicha."""
    out = {}
    for r in conn.execute(
            "SELECT " + key_sql + " AS k, p.source_type AS st, " + _DARS_TURI + " AS dt, SUM(p.points) AS pts "
            "FROM points p JOIN users u ON u.user_id = p.user_id "
            "WHERE p.season_id = ? AND " + where_sql + " GROUP BY 1, 2, 3",
            [season_id] + list(args)):
        group = r["dt"] or SOURCE_GROUP.get(r["st"])
        if group:
            by = out.setdefault(r["k"], _empty_by())
            by[group] += r["pts"] or 0
    return out


def _leaderboard(season_id, conn=None):
    with _ulanish(conn) as conn:
        rows = conn.execute(_ACTIVE_SQL, (season_id, ACTIVE_MIN_POINTS)).fetchall()
        # Fakultet jami ballari qayerdan kelgan - faqat hisobga kirgan (faol)
        # a'zolar ballari, shunda qismlar yig'indisi jami ballga teng bo'ladi.
        by_house = _by_source(
            conn, season_id, "u.house",
            "u.house IN " + _UY_SQL + " AND p.user_id > 0 AND p.user_id IN ("
            "  SELECT user_id FROM points WHERE season_id = ? "
            "  GROUP BY user_id HAVING SUM(points) >= ?)",
            (season_id, ACTIVE_MIN_POINTS))
        seen = {}
        out = []
        for r in rows:
            active = r["active_members"]
            item = {
                "house": r["house"],
                "total_points": r["total_points"],
                "active_members": active,
                "avg_points": round(r["avg_points"], 1),
                "qualified": True,
                "by": by_house.get(r["house"], _empty_by()),
            }
            out.append(item)
            seen[r["house"]] = True

        for h in HOUSES:
            if h not in seen:
                out.append({"house": h, "total_points": 0, "active_members": 0,
                            "avg_points": 0.0, "qualified": True, "by": _empty_by()})
        return out


async def leaderboard(season_id):
    """Fakultetlar reytingi — o'rtacha ball bo'yicha (umumiy ball emas)."""
    return await asyncio.to_thread(_leaderboard, season_id)


def _remaining_today(conn, user_id, season_id):
    """Foydalanuvchi bugun yana qancha ball ola olishi mumkin."""
    total = 0

    # 1. Kunlik savol
    today = today_tk()
    row = conn.execute(
        "SELECT q.id FROM daily_schedule d JOIN questions q ON q.id=d.question_id "
        "WHERE d.date=?", (today,)).fetchone()
    if row:
        done = conn.execute(
            "SELECT 1 FROM answers WHERE user_id=? AND season_id=? AND question_id=?",
            (int(user_id), season_id, row["id"])).fetchone()
        if not done:
            total += PTS_DAILY
    else:
        # Savol hali tanlanmagan, lekin bazada bor bo'lsa - olinishi mumkin
        any_daily = conn.execute(
            "SELECT 1 FROM questions WHERE kind='daily' AND is_active=1").fetchone()
        if any_daily:
            total += PTS_DAILY

    # 2. Imtihon savollari (o'chirilgan - EXAM_ON)
    for part in (range(1, FILM_PARTS + 1) if EXAM_ON else ()):
        has_qs = conn.execute(
            "SELECT 1 FROM questions WHERE kind='film' AND film_part=? AND is_active=1 LIMIT 1",
            (part,)).fetchone()
        if has_qs:
            ans_count = conn.execute(
                "SELECT COUNT(DISTINCT a.question_id) FROM answers a "
                "JOIN questions q ON q.id=a.question_id "
                "WHERE a.user_id=? AND a.season_id=? AND q.kind='film' AND q.film_part=?",
                (int(user_id), season_id, part)).fetchone()[0]
            left_for_part = max(0, QUIZ_PER_FILM - ans_count)
            total += left_for_part * PTS_FILM_QUIZ

    return total


def _exam_pending(conn, user_id, season_id):
    """Joriy mavsumda imtihoni topshirilmagan qism raqamlari (1..8)."""
    pending = []
    if not EXAM_ON:
        return pending
    for part in range(1, FILM_PARTS + 1):
        has_qs = conn.execute(
            "SELECT 1 FROM questions WHERE kind='film' AND film_part=? AND is_active=1 LIMIT 1",
            (part,)).fetchone()
        if not has_qs:
            continue

        ans_count = conn.execute(
            "SELECT COUNT(DISTINCT a.question_id) FROM answers a "
            "JOIN questions q ON q.id=a.question_id "
            "WHERE a.user_id=? AND a.season_id=? AND q.kind='film' AND q.film_part=?",
            (int(user_id), season_id, part)).fetchone()[0]

        if ans_count < QUIZ_PER_FILM:
            pending.append(part)
    return pending


async def exam_pending(user_id, season_id):
    """Joriy mavsumda imtihoni topshirilmagan qismlar ro'yxati."""
    def _do():
        conn = _connect()
        try:
            return _exam_pending(conn, user_id, season_id)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _hall(conn, house, user_id, season_id, faqat_balli=False):
    """Fakultet zali: total, active, va a'zolar ro'yxati (kamayish tartibida).
    faqat_balli - ro'yxatda faqat shu hafta bali borlar (total va active baribir to'liq hisobdan)."""
    if not house or house not in HOUSES:
        return None

    total = conn.execute(
        "SELECT COUNT(*) FROM users WHERE house=? AND (user_id > 0 OR user_id = ?)",
        (house, int(user_id))).fetchone()[0]

    rows = conn.execute(
        "SELECT u.user_id, u.username, COALESCE(u.first_name, 'Sehrgar') AS name, COALESCE(SUM(p.points), 0) AS pts "
        "FROM users u "
        "LEFT JOIN points p ON u.user_id=p.user_id AND p.season_id=? "
        "WHERE u.house=? AND (u.user_id > 0 OR u.user_id = ?) "
        "GROUP BY u.user_id "
        "ORDER BY pts DESC, u.user_id ASC",
        (season_id, house, int(user_id))).fetchall()

    sar, sho = belgilar()
    active_count = sum(1 for r in rows if r["pts"] >= ACTIVE_MIN_POINTS)
    by_user = _by_source(conn, season_id, "p.user_id", "u.house = ?", (house,))
    members = []
    for r in rows:
        if faqat_balli and r["pts"] <= 0:
            continue
        raw_name = (r["name"] or "Sehrgar").strip()
        first_word = raw_name.split()[0] if raw_name else "Sehrgar"
        members.append({
            "uid": r["user_id"],
            "username": r["username"],
            "name": first_word[:20],
            "points": r["pts"],
            "me": (r["user_id"] == int(user_id)),
            "sardor": r["user_id"] in sar,
            "shogird": sho.get(r["user_id"], []),
            "active": r["pts"] >= ACTIVE_MIN_POINTS,
            "by": by_user.get(r["user_id"], _empty_by()),
        })

    return {
        "house": house,
        "total": total,
        "active": active_count,
        "members": members
    }


def _house_board(house, user_id):
    with _ulanish() as conn:
        season = _ensure_season(conn)
        board = _hall(conn, house, user_id, season["id"])
        for m in board["members"]:
            m.pop("username", None)     # boshqa fakultetlarga kerak emas
        return board


async def house_board(house, user_id):
    """Istalgan fakultet zali (fakultet sahifasi uchun): a'zolar va manbalar."""
    return await asyncio.to_thread(_house_board, house, user_id)


def reyting(user_id, first_name=None, username=None, zal=True):
    """/api/leaderboard javobi - hammasi bitta ulanishda va bitta navbatda (ilgari 10 ta alohida edi).
    zal - o'z fakulteti a'zolari ham (faqat bali borlar: ilova boshqasini ko'rsatmaydi)."""
    with _ulanish() as conn:
        if first_name or username:
            try:
                _tanish(user_id, first_name, username, conn)
            except Exception:
                conn.rollback()
        season = _ensure_season(conn)
        sid = season["id"]
        table = _leaderboard(sid, conn)
        stats = _user_stats(user_id, sid, conn)
        gap = compute_gap(table, stats)
        allowed, until = _can_resort(user_id, conn)
        me = {
            "house": stats["house"],
            "points": stats["points"],
            "by": stats["by"],
            "caps": stats["caps"],
            "max_points": stats["max_points"],
            "is_active": stats["is_active"],
            "to_active": stats["to_active"],
            "house_rank": stats["house_rank"],
            "badges": stats["badges"],
            # Spetsifikatsiyada bu ikkisi /api/profile da, lekin shu yerga ham
            # qo'shildi: WebApp qayta saralanish tugmasini ko'rsatish uchun
            # ikkinchi so'rov yubormasin.
            "can_resort": allowed,
            "resort_until": until,
            "qayta": bool(allowed and until == QAYTA_GACHA),     # testni qayta topshirish (19-sentabrgacha saralanganlar)
            "exam_pending": _exam_pending(conn, user_id, sid),
            "sardor": sardormi(user_id),
            "shogird": shogird_fanlari(user_id),
        }
        if gap:
            me["gap"] = gap
        resp = {
            "season": {"id": sid, "ends_at": season["ends_at"], "prev_winner": _last_winner(conn)},
            "houses": table,
            "me": me,
            "sardors": sardorlar(),
        }
        hall = _hall(conn, stats["house"], user_id, sid, faqat_balli=True) if zal else None
        if hall:
            resp["hall"] = hall
        feed = _feed(conn, 50)
        if feed:
            resp["feed"] = feed
        return resp


# ---------------------------------------------------------------- onlayn
# Ilova ochiq turgan har odam bir necha soniyada "shu yerdaman" deb yuboradi
# (/api/presence). Bazaga yozilmaydi - faqat xotirada. Chatdagi va shaxmat
# jadvalidagi "onlayn" belgisi shunga qaraydi: odam chatga kirmagan bo'lsa ham
# ilovada bo'lsa - onlayn.
PRESENCE_TTL = 50          # so'nggi shuncha soniyada ko'rilgan - onlayn
SEEN_SAVE_EVERY = 60       # "oxirgi marta ko'ringan" bazaga shuncha soniyada bir, hammasi birga yoziladi
_presence = {}             # uid -> (monotonic vaqt, fakultet)
_seen_wall = {}            # uid -> oxirgi ko'ringan vaqt (time.time()) - jonli, xotirada
_seen_kir = set()          # bazaga hali yozilmaganlar
_seen_taymer = {"loop": None}       # yozish rejalashtirilgan sikl (None - rejalashtirilmagan)


def _seen_yoz(uidlar):
    """Bitta tranzaksiyada yozadi (har odamga alohida commit yozish navbatini band qilardi)."""
    try:
        conn = _connect()
        try:
            conn.executemany("UPDATE users SET last_seen_at=? WHERE user_id=?",
                             [(_utc_iso(datetime.fromtimestamp(_seen_wall[u], timezone.utc)), u) for u in uidlar])
            conn.commit()
        finally:
            conn.close()
    except Exception:
        _seen_kir.update(uidlar)             # keyingi safar yoziladi
        logging.exception("last_seen_at yozilmadi")


def _seen_ol():
    uidlar = list(_seen_kir)
    _seen_kir.difference_update(uidlar)
    return uidlar


def _seen_flush(uid):
    """Yozish uchun belgilaydi; SEEN_SAVE_EVERY soniyadan keyin yig'ilganlari birga yoziladi."""
    if uid <= 0:
        return
    _seen_kir.add(uid)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _seen_taymer["loop"] is loop:
        return                               # allaqachon rejalashtirilgan

    def _vaqti():
        _seen_taymer["loop"] = None
        uidlar = _seen_ol()
        if uidlar:
            loop.run_in_executor(None, _seen_yoz, uidlar)
    _seen_taymer["loop"] = loop
    loop.call_later(SEEN_SAVE_EVERY, _vaqti)


async def seen_yozib_bol():
    """Bot to'xtashidan oldin: xotirada qolgan "oxirgi marta ko'ringan" vaqtlar bazaga yoziladi."""
    uidlar = _seen_ol()
    if uidlar:
        await asyncio.to_thread(_seen_yoz, uidlar)


def presence_mark(user_id, house=None):
    """house berilmasa (shaxmat so'rovi) - avval ma'lum bo'lgani saqlanadi."""
    uid = int(user_id)
    if house is None and uid in _presence:
        house = _presence[uid][1]
    _presence[uid] = (time.monotonic(), house)
    _seen_wall[uid] = time.time()
    _seen_flush(uid)


def presence_leave(user_id):
    uid = int(user_id)
    _presence.pop(uid, None)
    _seen_wall[uid] = time.time()
    _seen_flush(uid)


def presence_seen(user_id, db_value=None):
    """Oxirgi marta ko'ringan vaqt (UTC ISO) yoki None. Xotiradagi (jonli) qiymat
    bazadagidan yangiroq bo'ladi; ikkalasi ham bo'lmasa - hech qachon ko'rilmagan."""
    ts = _seen_wall.get(int(user_id))
    if ts is not None:
        return _utc_iso(datetime.fromtimestamp(ts, timezone.utc))
    return db_value or None


def presence_online(user_id):
    if user_id is None:
        return False
    seen = _presence.get(int(user_id))
    return bool(seen) and time.monotonic() - seen[0] < PRESENCE_TTL


_chat_wall = {}            # uid -> chatni oxirgi ochib turgan vaqt (time.time)


def chat_seen_mark(user_id):
    uid = int(user_id)
    if uid > 0:
        _chat_wall[uid] = time.time()


def chat_seen_count(seconds):
    """So'nggi `seconds` soniyada chatni ochib turganlar soni (eskilari tozalanadi)."""
    now = time.time()
    for k in [k for k, ts in _chat_wall.items() if now - ts > 3600]:
        del _chat_wall[k]
    return sum(1 for ts in _chat_wall.values() if now - ts <= seconds)


def presence_count(house=None):
    """Hozir ilovada turganlar soni (house berilsa - shu fakultetdan)."""
    now = time.monotonic()
    for k in [k for k, v in _presence.items() if now - v[0] >= PRESENCE_TTL]:
        del _presence[k]
    if house is None:
        return sum(1 for k in _presence if k > 0)
    return sum(1 for k, v in _presence.items() if k > 0 and v[1] == house)


async def hall(house, user_id, season_id):
    """Fakultet zali ma'lumotlari."""
    def _do():
        conn = _connect()
        try:
            return _hall(conn, house, user_id, season_id)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _feed(conn, limit=50):
    """So'nggi saralanishlar tasmasi (5 tagacha, yangisidan eskisiga)."""
    rows = conn.execute(
        "SELECT user_id, COALESCE(first_name, 'Sehrgar') AS name, house, sorted_at "
        "FROM users "
        "WHERE house IS NOT NULL AND sorted_at IS NOT NULL AND +user_id > 0 "      # "+": idx_users_sorted ishlasin
        "ORDER BY sorted_at DESC, user_id ASC "      # bir vaqtda saralanganlar tartibi indeksga bog'liq bo'lmasin
        "LIMIT ?", (limit,)).fetchall()

    now = datetime.now(timezone.utc)
    feed_list = []
    for r in rows:
        when = _parse_iso(r["sorted_at"])
        if when:
            ago_min = max(1, int((now - when).total_seconds() / 60))
        else:
            ago_min = 60
        raw_name = (r["name"] or "Sehrgar").strip()
        first_word = ism(raw_name)
        feed_list.append({
            "uid": r["user_id"],             # ilovada ism bosilganda profil ochiladi
            "name": first_word[:20],
            "house": r["house"],
            "ago_minutes": ago_min
        })
    return feed_list


async def feed(limit=50):
    """Jonli tasma (so'nggi saralanishlar)."""
    def _do():
        conn = _connect()
        try:
            return _feed(conn, limit)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _user_stats(user_id, season_id, conn=None):
    with _ulanish(conn) as conn:
        row = conn.execute("SELECT house FROM users WHERE user_id=?",
                           (int(user_id),)).fetchone()
        house = row["house"] if row else None

        pts = conn.execute(
            "SELECT COALESCE(SUM(points),0) FROM points "
            "WHERE user_id=? AND season_id=?",
            (int(user_id), season_id)).fetchone()[0]

        is_active = pts >= ACTIVE_MIN_POINTS
        to_active = max(0, ACTIVE_MIN_POINTS - pts)

        rank = None
        if house and is_active:
            rank = conn.execute(
                "SELECT COUNT(*)+1 FROM ("
                "  SELECT p.user_id, SUM(p.points) s FROM points p "
                "  JOIN users u ON u.user_id=p.user_id "
                "  WHERE p.season_id=? AND u.house=? "
                "  GROUP BY p.user_id HAVING s > ?"
                ")", (season_id, house, pts)).fetchone()[0]

        codes = [r["code"] for r in conn.execute(
            "SELECT DISTINCT code FROM badges WHERE user_id=?",
            (int(user_id),))]

        by = _by_source(conn, season_id, "p.user_id", "p.user_id = ?",
                        (int(user_id),)).get(int(user_id), _empty_by())

        return {
            "house": house,
            "points": pts,
            "by": by,
            "caps": SOURCE_CAPS,
            "max_points": MAX_POINTS,
            "is_active": is_active,
            "to_active": to_active,
            "house_rank": rank,
            "badges": codes,
            "remaining_today": _remaining_today(conn, user_id, season_id),
        }


async def user_stats(user_id, season_id):
    return await asyncio.to_thread(_user_stats, user_id, season_id)


def compute_gap(table, stats):
    """Taranglik bloki uchun: eng yaqin raqib va farq.

    `closable` — bugun olinadigan ballar fakultet O'RTACHASIGA qancha
    qo'shishi. O'rtacha = jami / faol a'zolar, shuning uchun bitta odamning
    ballari a'zolar soniga bo'linadi.
    """
    house = stats.get("house")
    if not house or not stats.get("is_active"):
        return None

    mine = next((x for x in table if x["house"] == house), None)
    if not mine or not mine["qualified"]:
        return None

    rivals = [x for x in table if x["qualified"] and x["house"] != house]
    if not rivals:
        return None

    ahead_of_me = [x for x in rivals if x["avg_points"] > mine["avg_points"]]
    if ahead_of_me:
        # Ortdamiz: eng yaqin oldindagi raqib
        rival = min(ahead_of_me, key=lambda x: x["avg_points"] - mine["avg_points"])
        ahead = False
    else:
        # Yetakchimiz: eng yaqin orqadagi raqib
        rival = max(rivals, key=lambda x: x["avg_points"])
        ahead = True

    diff = round(abs(rival["avg_points"] - mine["avg_points"]), 1)
    members = max(1, mine["active_members"])
    closable = round(stats.get("remaining_today", 0) / members, 1)

    return {"house": rival["house"], "diff": diff, "ahead": ahead,
            "closable": closable}


# ---------------------------------------------------------------- savollar

def _pick_film_questions(user_id, season_id, film_part, lang="uz"):
    if not EXAM_ON:
        return []            # imtihon o'chirilgan - savol berilmaydi
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT q.* FROM question_assignments a JOIN questions q ON q.id=a.question_id "
            "WHERE a.user_id=? AND a.season_id=? AND a.film_part=? ORDER BY q.id",
            (int(user_id), season_id, film_part)).fetchall()

        if not rows:
            # Oldingi haftalarda shu odamga necha marta berilgan - avval
            # hali ko'rmaganlari, ular tugasa eng kam ko'rganlari.
            pool = conn.execute(
                "SELECT q.*, (SELECT COUNT(*) FROM question_assignments a "
                "             WHERE a.user_id=? AND a.question_id=q.id) AS seen "
                "FROM questions q WHERE q.kind='film' AND q.film_part=? AND q.is_active=1",
                (int(user_id), film_part)).fetchall()
            if not pool:
                return []            # savollar hali yuklanmagan - jim o'tamiz
            pool = list(pool)
            random.shuffle(pool)
            pool.sort(key=lambda r: r["seen"])
            # Tasodif - QAYSI savollar tanlanishida. Ko'rsatish tartibi esa
            # barqaror bo'lishi kerak: foydalanuvchi yarmida to'xtab, keyin
            # qaytsa, savollar o'sha tartibda davom etsin.
            chosen = sorted(pool[:QUIZ_PER_FILM], key=lambda r: r["id"])
            conn.executemany(
                "INSERT OR IGNORE INTO question_assignments "
                "(user_id, season_id, film_part, question_id) VALUES (?,?,?,?)",
                [(int(user_id), season_id, film_part, q["id"]) for q in chosen])
            conn.commit()
            rows = chosen

        answered = {r["question_id"] for r in conn.execute(
            "SELECT question_id FROM answers WHERE user_id=? AND season_id=?",
            (int(user_id), season_id))}

        return [_row_to_question(r, lang) for r in rows if r["id"] not in answered]
    finally:
        conn.close()


async def film_questions(user_id, season_id, film_part, lang="uz"):
    """Shu qism uchun biriktirilgan, hali javob berilmagan savollar."""
    return await asyncio.to_thread(
        _pick_film_questions, user_id, season_id, film_part, lang)


def _public_question(q):
    """Ilovaga yuboriladigan savol: to'g'ri javob raqamisiz (javob faqat
    yuborilgandan keyin, /api/tasks/submit javobida qaytadi)."""
    if not q:
        return q
    return {k: v for k, v in q.items() if k != "correct_index"}


def _row_to_question(r, lang="uz"):
    """Savol so'ralgan tilda; tarjima bo'lmasa - o'zbekcha."""
    try:
        options = json.loads(r["options"])
    except (TypeError, ValueError):
        options = []
    body = r["body"]
    if lang and lang != "uz" and "tr" in r.keys() and r["tr"]:
        try:
            t = (json.loads(r["tr"]) or {}).get(lang) or {}
            if t.get("q") and len(t.get("a") or []) == len(options):
                body, options = t["q"], t["a"]
        except (TypeError, ValueError):
            pass
    return {"id": r["id"], "body": body, "options": options,
            "correct_index": r["correct_index"]}


def _daily_question(date_str, lang="uz"):
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT q.* FROM daily_schedule d JOIN questions q ON q.id=d.question_id "
            "WHERE d.date=?", (date_str,)).fetchone()
        if row:
            return _row_to_question(row, lang)

        row = conn.execute(
            "SELECT q.*, ("
            "  SELECT COUNT(*) FROM daily_schedule d WHERE d.question_id=q.id"
            ") AS used FROM questions q "
            "WHERE q.kind='daily' AND q.is_active=1 "
            "ORDER BY used ASC, RANDOM() LIMIT 1").fetchone()
        if not row:
            return None              # savollar hali yuklanmagan

        conn.execute(
            "INSERT OR IGNORE INTO daily_schedule (date, question_id) VALUES (?,?)",
            (date_str, row["id"]))
        conn.commit()
        return _row_to_question(row, lang)
    finally:
        conn.close()


async def daily_question(date_str=None, lang="uz"):
    """Shu kunning savoli. Belgilanmagan bo'lsa tanlab, jadvalga yozadi."""
    return await asyncio.to_thread(_daily_question, date_str or today_tk(), lang)


def _record_answer(user_id, season_id, question_id, is_correct):
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO answers "
            "(user_id, season_id, question_id, is_correct, answered_at) "
            "VALUES (?,?,?,?,?)",
            (int(user_id), season_id, int(question_id),
             1 if is_correct else 0, _utc_iso(now_tk())))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


async def record_answer(user_id, season_id, question_id, is_correct):
    """Javobni yozadi. Noto'g'ri javob ham yoziladi — qayta urinib bo'lmaydi."""
    return await asyncio.to_thread(
        _record_answer, user_id, season_id, question_id, is_correct)


def _already_answered(user_id, season_id, question_id):
    conn = _connect()
    try:
        return conn.execute(
            "SELECT 1 FROM answers WHERE user_id=? AND season_id=? AND question_id=?",
            (int(user_id), season_id, int(question_id))).fetchone() is not None
    finally:
        conn.close()


async def already_answered(user_id, season_id, question_id):
    return await asyncio.to_thread(
        _already_answered, user_id, season_id, question_id)


# ---------------------------------------------------------------- nishonlar

def _earned_badges(conn, season_id):
    found = []

    for r in conn.execute(
            "SELECT user_id FROM points WHERE season_id=? AND source_type='film_open' "
            "GROUP BY user_id HAVING COUNT(DISTINCT source_ref) >= ?",
            (season_id, FILM_PARTS)):
        found.append((r["user_id"], "all_films"))

    # "flawless_exam" nishoni endi berilmaydi (imtihon o'chirilgan); eski nishonlar qoladi.

    for r in conn.execute(
            "SELECT a.user_id FROM answers a JOIN questions q ON q.id=a.question_id "
            "WHERE a.season_id=? AND q.kind='daily' GROUP BY a.user_id "
            "HAVING COUNT(*) >= ? AND SUM(a.is_correct) = COUNT(*)",
            (season_id, DAILY_PER_WEEK)):
        found.append((r["user_id"], "perfect_week"))

    for r in conn.execute(
            "SELECT user_id, COUNT(DISTINCT DATE(created_at)) AS days FROM points "
            "WHERE season_id=? GROUP BY user_id HAVING days >= 7", (season_id,)):
        found.append((r["user_id"], "streak_7"))

    return found


def _galleon_hisob(rows, winner):
    """rows: [(user_id, house, ball)] ball kamayish tartibida -> [(uid, ball, asos, golib, top, jami)]."""
    out = []
    for i, (uid, house, pts) in enumerate(rows):
        asos = int(pts) // GAL_PER_POINTS
        golib = bool(winner) and house == winner
        top = GAL_TOP[i] if i < len(GAL_TOP) else 0
        jami = asos * (GAL_WIN_MULT if golib else 1) + top
        if jami > 0:
            out.append((uid, int(pts), asos, 1 if golib else 0, top, jami))
    return out


def _galleon_mukofot(conn, season_id, winner, stamp):
    """Hafta yakunida saralangan o'quvchilarga galleon beradi. Bir mavsum uchun bir marta
    (galleon_mukofot jadvalidagi (user_id, season_id) kaliti takrorni to'sadi - _finalize
    qayta chaqirilsa ham ikki marta berilmaydi). {user_id: jami} qaytaradi."""
    rows = [(r["user_id"], r["house"], r["pts"]) for r in conn.execute(
        "SELECT p.user_id, u.house, SUM(p.points) AS pts, MAX(p.created_at) AS oxir "
        "FROM points p JOIN users u ON u.user_id = p.user_id "
        "WHERE p.season_id = ? AND p.user_id > 0 AND u.house IN " + _UY_SQL + " "
        "GROUP BY p.user_id HAVING pts > 0 ORDER BY pts DESC, oxir ASC, p.user_id ASC", (season_id,))]
    berildi = {}
    for uid, pts, asos, golib, top, jami in _galleon_hisob(rows, winner):
        cur = conn.execute(
            "INSERT OR IGNORE INTO galleon_mukofot (user_id, season_id, ball, asos, golib, top, jami, vaqt) "
            "VALUES (?,?,?,?,?,?,?,?)", (uid, season_id, pts, asos, golib, top, jami, stamp))
        if cur.rowcount > 0:
            conn.execute("UPDATE users SET galleons = galleons + ? WHERE user_id = ?", (jami, uid))
            berildi[uid] = jami
    return berildi


def _finalize(conn, season_id):
    """Mavsumni yopadi: g'olib + nishonlar. Natijani qaytaradi."""
    # Avval shu haftaning oxirgi kuni (yakshanba) sovrinlari - ular ham shu hafta kubogiga kirsin
    if not _yopilmoqda["bor"]:
        _yopilmoqda["bor"] = True
        try:
            row = conn.execute("SELECT ends_at FROM seasons WHERE id=?", (season_id,)).fetchone()
            end = _parse_iso(row["ends_at"]) if row else None
            if end:
                bugun = (end + timedelta(minutes=1)).astimezone(TASHKENT).strftime("%Y-%m-%d")
                for fn in YOPISH_ILGAKLARI:
                    try:
                        fn(bugun)
                    except Exception as e:
                        logging.error("Hafta yopilish ilgagida xato: %s", e)
        finally:
            _yopilmoqda["bor"] = False
    # Ball to'plamagan fakultet g'olib bo'lmaydi: hech kim hisobga kirmagan
    # haftada ro'yxat nollar bilan to'ladi va birinchisi "g'olib" chiqib qolardi.
    winner = None
    for item in _leaderboard(season_id):
        if item["qualified"] and item["total_points"] > 0:
            winner = item["house"]
            break

    stamp = _utc_iso(now_tk())
    badges = _earned_badges(conn, season_id)
    conn.executemany(
        "INSERT OR IGNORE INTO badges (user_id, code, season_id, earned_at) "
        "VALUES (?,?,?,?)",
        [(uid, code, season_id, stamp) for uid, code in badges])

    galleons = _galleon_mukofot(conn, season_id, winner, stamp)

    conn.execute("UPDATE seasons SET status='closed', winner_house=? WHERE id=?",
                 (winner, season_id))
    _history_cache.pop(season_id, None)
    conn.commit()
    _joriy_eskirdi()
    return {"closed_id": season_id, "winner_house": winner,
            "badges": badges, "galleons": galleons, "table": _leaderboard(season_id)}


def _close_season(season_id=None):
    conn = _connect()
    try:
        if season_id is None:
            row = conn.execute(
                "SELECT * FROM seasons WHERE status='active' "
                "ORDER BY id DESC LIMIT 1").fetchone()
            if not row:
                return None
            season_id = row["id"]

        with _mavsum_qulf:
            result = _finalize(conn, season_id)
            result["new_season_id"] = _ensure_season(conn)["id"]
        return result
    finally:
        conn.close()


async def close_season(season_id=None):
    """Mavsumni yopadi, g'olibni aniqlaydi, nishon beradi, yangisini ochadi."""
    return await asyncio.to_thread(_close_season, season_id)


def _recount(season_id):
    """Yopilgan mavsumni qayta hisoblaydi (1.0 xatosidan keyin tiklash uchun)."""
    conn = _connect()
    try:
        with _mavsum_qulf:
            return _finalize(conn, season_id)
    finally:
        conn.close()


async def recount_season(season_id):
    return await asyncio.to_thread(_recount, season_id)


def _counts():
    conn = _connect()
    try:
        out = {}
        for name in ("users", "seasons", "points", "questions", "answers",
                     "question_assignments", "daily_schedule", "badges"):
            out[name] = conn.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
        out["sorted_users"] = conn.execute(
            "SELECT COUNT(*) FROM users WHERE house IS NOT NULL "
            "AND user_id > 0").fetchone()[0]
        out["named_users"] = conn.execute(
            "SELECT COUNT(*) FROM users WHERE first_name IS NOT NULL").fetchone()[0]
        out["resort_until"] = _resort_until(conn)
        return out
    finally:
        conn.close()


async def counts():
    """Diagnostika uchun jadval hajmlari."""
    return await asyncio.to_thread(_counts)


TASK_TITLES = {
    "daily": {"uz": "Kunlik savol", "ru": "Вопрос дня", "en": "Question of the day"},
    "film": {"uz": "Garri Potter %d-qismi bo'yicha imtihon",
             "ru": "Экзамен по %d-й части Гарри Поттера",
             "en": "Harry Potter part %d exam"},
}


async def get_user_tasks(user_id, lang="uz"):
    lang = lang if lang in ("uz", "ru", "en") else "uz"
    season = await current_season()
    if not season:
        return {"tasks": []}
        
    today_str = today_tk()
    
    def _fetch():
        res = []
        conn = _connect()
        try:
            ans = conn.execute(
                "SELECT 1 FROM answers WHERE user_id=? AND season_id=? AND question_id IN (SELECT question_id FROM daily_schedule WHERE date=?)",
                (int(user_id), season["id"], today_str)).fetchone()
            has_daily = not ans
            
            opened_films = conn.execute(
                "SELECT source_ref FROM points WHERE user_id=? AND season_id=? AND source_type='film_open'",
                (int(user_id), season["id"])).fetchall()
            opened_refs = [row["source_ref"] for row in opened_films]
        finally:
            conn.close()
            
        if has_daily:
            dq = _public_question(_daily_question(today_str, lang))
            if dq:
                res.append({
                    "id": "daily",
                    "type": "daily",
                    "title": TASK_TITLES["daily"][lang],
                    "questions": [dq]
                })
                
        # Kino bali "1".."8" ko'rinishida yoziladi (hpbot.award_film_open); juda eski
        # yozuvlar "hp1" bo'lishi mumkin. Ilgari faqat "hp1" tanilardi - natijada
        # film imtihonlari ilovada UMUMAN chiqmasdi.
        parts = set()
        for mov_id in opened_refs:
            ref = str(mov_id)
            ref = ref[2:] if ref.startswith("hp") else ref
            if ref.isdigit() and 1 <= int(ref) <= FILM_PARTS:
                parts.add(int(ref))
        for film_part in sorted(parts):
            mov_id = "hp%d" % film_part
            if film_part:
                qs = [_public_question(q) for q in _pick_film_questions(user_id, season["id"], film_part, lang)]
                if qs:
                    res.append({
                        "id": f"quiz_{mov_id}",
                        "type": "film_quiz",
                        "film_id": mov_id,
                        "title": TASK_TITLES["film"][lang] % film_part,
                        "questions": qs
                    })
        return res

    tasks = await asyncio.to_thread(_fetch)
    return {"tasks": tasks}


async def submit_task_answer(user_id, task_type, question_id, selected_index):
    season = await current_season()
    if not season:
        return {"ok": False, "error": "No active season"}
        
    def _check():
        conn = _connect()
        try:
            q = conn.execute("SELECT kind, correct_index FROM questions WHERE id=?", (int(question_id),)).fetchone()
            if not q:
                return {"ok": False, "error": "Question not found"}
            # Faqat shu odamga HOZIR berilgan savolga javob qabul qilinadi:
            # kunlik - bugungi savol, imtihon - shu mavsumda unga biriktirilgan savol
            # (biriktirish faqat ochilgan filmlar uchun bo'ladi). Ilgari istalgan
            # savol raqamini yuborib, film ko'rmasdan haftasiga 1080 ball olish mumkin edi.
            if task_type == "daily":
                allowed = q["kind"] == "daily" and conn.execute(
                    "SELECT 1 FROM daily_schedule WHERE date=? AND question_id=?",
                    (today_tk(), int(question_id))).fetchone()
            elif task_type == "film_quiz":
                allowed = EXAM_ON and q["kind"] == "film" and conn.execute(
                    "SELECT 1 FROM question_assignments WHERE user_id=? AND season_id=? AND question_id=?",
                    (int(user_id), season["id"], int(question_id))).fetchone()
            else:
                allowed = False
            if not allowed:
                return {"ok": False, "error": "not_assigned"}
                
            ans = conn.execute("SELECT 1 FROM answers WHERE user_id=? AND season_id=? AND question_id=?", 
                               (int(user_id), season["id"], int(question_id))).fetchone()
            if ans:
                return {"ok": False, "error": "Already answered"}
                
            is_correct = (int(selected_index) == q["correct_index"])
            return {"ok": True, "correct": is_correct, "correct_index": q["correct_index"]}
        finally:
            conn.close()

    res = await asyncio.to_thread(_check)
    if not res["ok"]:
        return res
        
    fresh = await record_answer(user_id, season["id"], question_id, res["correct"])
    pts = 0
    if res["correct"] and fresh:
        if task_type == "daily":
            pts = PTS_DAILY
        elif task_type == "film_quiz":
            pts = PTS_FILM_QUIZ
            
        if pts > 0:
            # Kunlik savol kuniga bir marta - bot yo'li bilan bir xil kalit (sana)
            ref = today_tk() if task_type == "daily" else str(question_id)
            await award(user_id, task_type, ref, pts)
            
    res["points"] = pts
    return res

DUEL_MATCH_DDL = ("CREATE TABLE IF NOT EXISTS duel_match ("
                  " id INTEGER PRIMARY KEY AUTOINCREMENT, hafta TEXT NOT NULL, bosqich INTEGER NOT NULL, joy INTEGER NOT NULL,"
                  " a INTEGER, b INTEGER, a_seed INTEGER, b_seed INTEGER, bosh REAL NOT NULL, holat TEXT NOT NULL DEFAULT 'kutmoqda',"
                  " golib INTEGER, sabab TEXT, a_jon INTEGER NOT NULL DEFAULT 3, b_jon INTEGER NOT NULL DEFAULT 3,"
                  " raund INTEGER NOT NULL DEFAULT 0, r_bosh REAL, a_yur TEXT, a_acc INTEGER, b_yur TEXT, b_acc INTEGER,"
                  " a_sum INTEGER NOT NULL DEFAULT 0, b_sum INTEGER NOT NULL DEFAULT 0, a_keldi REAL, b_keldi REAL, oxirgi TEXT,"
                  " UNIQUE (hafta, bosqich, joy))")

TOSH_MATCH_DDL = ("CREATE TABLE IF NOT EXISTS tosh_match ("
                     " id INTEGER PRIMARY KEY AUTOINCREMENT, tur TEXT NOT NULL, hafta TEXT, bosqich INTEGER, joy INTEGER,"
                     " a INTEGER, b INTEGER, a_seed INTEGER, b_seed INTEGER, daraja INTEGER, bosh REAL,"
                     " holat TEXT NOT NULL DEFAULT 'kutmoqda', golib INTEGER, sabab TEXT,"
                     " toshlar TEXT, navbat TEXT, zarba INTEGER NOT NULL DEFAULT 0, a_ball INTEGER NOT NULL DEFAULT 0, b_ball INTEGER NOT NULL DEFAULT 0,"
                     " a_skip INTEGER NOT NULL DEFAULT 0, b_skip INTEGER NOT NULL DEFAULT 0, navbat_bosh REAL, oxirgi TEXT,"
                     " qoida INTEGER NOT NULL DEFAULT 1, raund INTEGER NOT NULL DEFAULT 0, rz INTEGER NOT NULL DEFAULT 0,"
                     " a_seen REAL, b_seen REAL, vaqt TEXT)")
MJ_MATCH_DDL = ("CREATE TABLE IF NOT EXISTS mj_match ("
                     " id INTEGER PRIMARY KEY AUTOINCREMENT, tur TEXT NOT NULL, hafta TEXT, bosqich INTEGER, joy INTEGER,"
                     " a INTEGER, b INTEGER, a_seed INTEGER, b_seed INTEGER, daraja INTEGER, bosh REAL,"
                     " holat TEXT NOT NULL DEFAULT 'kutmoqda', golib INTEGER, sabab TEXT,"
                     " a_qol TEXT, b_qol TEXT, navbat TEXT, hujum TEXT, faza_bosh REAL, tarix TEXT,"
                     " a_win INTEGER NOT NULL DEFAULT 0, b_win INTEGER NOT NULL DEFAULT 0,"
                     " a_skip INTEGER NOT NULL DEFAULT 0, b_skip INTEGER NOT NULL DEFAULT 0, a_seen REAL, b_seen REAL, vaqt TEXT)")
# Do'st bilan supurgi poygasi (hppoyga): a_ms/b_ms - marraga yetish vaqti, a_pos/b_pos - o'tilgan halqalar
PG_DOST_DDL = ("CREATE TABLE IF NOT EXISTS pg_dost (id INTEGER PRIMARY KEY AUTOINCREMENT, a INTEGER, b INTEGER, holat TEXT NOT NULL DEFAULT 'kutmoqda',"
               " bosh REAL, urug INTEGER, a_pos REAL NOT NULL DEFAULT 0, b_pos REAL NOT NULL DEFAULT 0, a_ms INTEGER, b_ms INTEGER,"
               " a_fin REAL, b_fin REAL, golib INTEGER, sabab TEXT, vaqt TEXT)")

_CHAT_SELECT = (
    "SELECT c.id, c.user_id, COALESCE(u.first_name, 'Sehrgar') AS name, u.house AS user_house, "
    "c.message, c.created_at, c.reply_to, c.edited_at, c.deleted, c.rev, c.kind, "
    "r.user_id AS r_uid, COALESCE(ru.first_name, 'Sehrgar') AS r_name, ru.house AS r_house, r.message AS r_text, r.deleted AS r_deleted, r.kind AS r_kind, "
    "c.chess, g.status AS g_status, g.base AS g_base, g.inc AS g_inc, g.white_uid AS g_w, g.black_uid AS g_b, "
    "g.winner_uid AS g_win, COALESCE(gw.first_name, 'Sehrgar') AS g_wn, COALESCE(gb.first_name, 'Sehrgar') AS g_bn, "
    "c.duel, d.holat AS d_h, d.a AS d_a, d.b AS d_b, d.golib AS d_g, d.sabab AS d_s, d.bosh AS d_bosh, d.a_jon AS d_aj, d.b_jon AS d_bj, "
    "COALESCE(da.first_name, 'Sehrgar') AS d_an, COALESCE(db.first_name, 'Sehrgar') AS d_bn, "
    "c.tosh, t.holat AS t_h, t.a AS t_a, t.b AS t_b, t.golib AS t_g, t.sabab AS t_s, t.bosh AS t_bosh, t.a_ball AS t_as, t.b_ball AS t_bs, "
    "COALESCE(ta.first_name, 'Sehrgar') AS t_an, COALESCE(tb.first_name, 'Sehrgar') AS t_bn, "
    "c.mjang, j.holat AS j_h, j.a AS j_a, j.b AS j_b, j.golib AS j_g, j.sabab AS j_s, j.bosh AS j_bosh, j.a_win AS j_as, j.b_win AS j_bs, "
    "COALESCE(ja.first_name, 'Sehrgar') AS j_an, COALESCE(jb.first_name, 'Sehrgar') AS j_bn, "
    "c.poyga, p.holat AS p_h, p.a AS p_a, p.b AS p_b, p.golib AS p_g, p.sabab AS p_s, p.bosh AS p_bosh, p.a_ms AS p_as, p.b_ms AS p_bs, "
    "COALESCE(pa.first_name, 'Sehrgar') AS p_an, COALESCE(pb.first_name, 'Sehrgar') AS p_bn "
    "FROM chat_messages c "
    "LEFT JOIN users u ON u.user_id = c.user_id "
    "LEFT JOIN chat_messages r ON r.id = c.reply_to "
    "LEFT JOIN users ru ON ru.user_id = r.user_id "
    "LEFT JOIN chess_games g ON g.id = c.chess "
    "LEFT JOIN users gw ON gw.user_id = g.white_uid "
    "LEFT JOIN users gb ON gb.user_id = g.black_uid "
    "LEFT JOIN duel_match d ON d.id = c.duel "
    "LEFT JOIN users da ON da.user_id = d.a "
    "LEFT JOIN users db ON db.user_id = d.b "
    "LEFT JOIN tosh_match t ON t.id = c.tosh "
    "LEFT JOIN users ta ON ta.user_id = t.a "
    "LEFT JOIN users tb ON tb.user_id = t.b "
    "LEFT JOIN mj_match j ON j.id = c.mjang "
    "LEFT JOIN users ja ON ja.user_id = j.a "
    "LEFT JOIN users jb ON jb.user_id = j.b "
    "LEFT JOIN pg_dost p ON p.id = c.poyga "
    "LEFT JOIN users pa ON pa.user_id = p.a "
    "LEFT JOIN users pb ON pb.user_id = p.b ")

_NEXT_REV = "(SELECT COALESCE(MAX(rev), 0) + 1 FROM chat_messages)"

CHAT_EDIT_HOURS = 48
CHAT_REACTIONS = ("👍", "❤️", "😂", "🔥", "😮", "⚡")


def _hide_test(viewer):
    """Sinov o'quvchisi (manfiy raqam) yozganini faqat o'zi ko'radi."""
    try:
        return "" if int(viewer or 0) < 0 else " AND c.user_id > 0"
    except Exception:
        return " AND c.user_id > 0"


def _chat_row(r):
    if r["deleted"]:
        return {"id": r["id"], "rev": r["rev"], "deleted": True}
    m = {
        "id": r["id"],
        "uid": r["user_id"],
        "name": r["name"],
        "house": r["user_house"],
        "text": r["message"],
        "time": r["created_at"],
        "rev": r["rev"],
    }
    if sardormi(r["user_id"]):
        m["sardor"] = True
    fanlar = shogird_fanlari(r["user_id"])
    if fanlar:
        m["shogird"] = fanlar
    if r["edited_at"]:
        m["edited"] = True
    if r["kind"]:
        m["kind"] = r["kind"]
    if r["chess"] and r["g_status"]:
        # Shaxmat taklifi: ilova matn o'rniga karta chizadi (holati jonli yangilanadi).
        m["chess"] = {"id": r["chess"], "status": r["g_status"], "base": r["g_base"], "inc": r["g_inc"],
                      "white": {"uid": r["g_w"], "name": r["g_wn"]},
                      "black": {"uid": r["g_b"], "name": r["g_bn"]} if r["g_b"] else None,
                      "winner": r["g_win"]}
    if r["duel"] and r["d_h"]:
        # Duel taklifi: holat - waiting (kutmoqda) / active (ketmoqda) / finished / expired (muddati o'tgan yoki bekor)
        if r["d_b"] is None:
            st = "waiting" if (r["d_h"] == "kutmoqda" and r["d_bosh"] > now_tk().timestamp()) else "expired"
        else:
            st = "finished" if r["d_h"] == "tugadi" else "active"
        m["duel"] = {"id": r["duel"], "status": st, "a": {"uid": r["d_a"], "name": r["d_an"]},
                     "b": {"uid": r["d_b"], "name": r["d_bn"]} if r["d_b"] else None,
                     "winner": r["d_g"], "lives": [r["d_aj"], r["d_bj"]], "why": r["d_s"]}
    for kol, p in (("tosh", "t"), ("mjang", "j"), ("poyga", "p")):
        # Toshchalar / Maxluqlar jangi taklifi (do'stona o'yin) - duel kartasi qolipida; hisob: chiqargan toshchalar / yutgan raundlar
        if r[kol] and r[p + "_h"]:
            if r[p + "_b"] is None:
                st = "waiting" if (r[p + "_h"] == "kutmoqda" and (r[p + "_bosh"] or 0) > now_tk().timestamp()) else "expired"
            else:
                st = "finished" if r[p + "_h"] == "tugadi" else "active"
            m[kol] = {"id": r[kol], "status": st, "a": {"uid": r[p + "_a"], "name": r[p + "_an"]},
                      "b": {"uid": r[p + "_b"], "name": r[p + "_bn"]} if r[p + "_b"] else None,
                      "winner": r[p + "_g"], "score": [r[p + "_as"], r[p + "_bs"]], "why": r[p + "_s"]}
    if r["reply_to"]:
        if r["r_uid"] is None or r["r_deleted"]:
            m["reply"] = {"id": r["reply_to"], "deleted": True}
        else:
            m["reply"] = {"id": r["reply_to"], "uid": r["r_uid"], "name": r["r_name"],
                          "house": r["r_house"], "text": (r["r_text"] or "")[:120]}
            if r["r_kind"]:
                m["reply"]["kind"] = r["r_kind"]
    return m


def _chat_reactions(conn, messages, viewer):
    """Har xabarga [{"e": emoji, "n": soni, "me": bosganmi}] qo'shadi."""
    ids = [m["id"] for m in messages if not m.get("deleted")]
    if not ids:
        return messages
    rows = conn.execute(
        "SELECT message_id, emoji, COUNT(*) AS n, MAX(user_id = ?) AS mine "
        "FROM chat_reactions WHERE message_id IN (%s) "
        "GROUP BY message_id, emoji ORDER BY MIN(rowid)" % ",".join("?" * len(ids)),
        [int(viewer or 0)] + ids).fetchall()
    by_id = {}
    for r in rows:
        by_id.setdefault(r["message_id"], []).append(
            {"e": r["emoji"], "n": r["n"], "me": bool(r["mine"])})
    for m in messages:
        if m["id"] in by_id:
            m["reactions"] = by_id[m["id"]]
    return messages


def _chat_one(conn, msg_id, viewer):
    row = conn.execute(_CHAT_SELECT + "WHERE c.id=?", (msg_id,)).fetchone()
    return _chat_reactions(conn, [_chat_row(row)], viewer)[0] if row else None


def _xabarlar(conn, house, limit=50, after=None, before=None, since=None, viewer=0):
    if since is not None:
        rows = conn.execute(
            _CHAT_SELECT + "WHERE c.house=? AND c.rev>?" + _hide_test(viewer) +
            " ORDER BY c.rev ASC LIMIT ?",
            (house, int(since), limit)).fetchall()
        return _chat_reactions(conn, [_chat_row(r) for r in rows], viewer)
    if after is not None:
        rows = conn.execute(
            _CHAT_SELECT + "WHERE c.house=? AND c.id>? AND c.deleted=0" + _hide_test(viewer) +
            " ORDER BY c.id ASC LIMIT ?",
            (house, int(after), limit)).fetchall()
        return _chat_reactions(conn, [_chat_row(r) for r in rows], viewer)
    if before is not None:
        rows = conn.execute(
            _CHAT_SELECT + "WHERE c.house=? AND c.id<? AND c.deleted=0" + _hide_test(viewer) +
            " ORDER BY c.id DESC LIMIT ?",
            (house, int(before), limit)).fetchall()
    else:
        rows = conn.execute(
            _CHAT_SELECT + "WHERE c.house=? AND c.deleted=0" + _hide_test(viewer) +
            " ORDER BY c.id DESC LIMIT ?",
            (house, limit)).fetchall()
    return _chat_reactions(conn, [_chat_row(r) for r in reversed(rows)], viewer)


async def get_chat_messages(house, limit=50, after=None, before=None, since=None, viewer=0):
    """Xona xabarlari, eskisidan yangisiga.

    since  - shu o'zgarish raqamidan keyin nima o'zgardi (yangi, tahrirlangan,
             o'chirilgan, reaksiya olgan xabarlar) - jonli yangilanish uchun;
    after  - shu id dan KEYINGI xabarlar (eski ilova shunday so'raydi);
    before - shu id dan OLDINGI xabarlar (yuqoriga surilganda eski sahifa).
    Hech biri berilmasa - oxirgi `limit` ta xabar.
    """
    def _do():
        conn = _connect()
        try:
            return _xabarlar(conn, house, limit, after, before, since, viewer)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _read_state(conn, house, user_id):
    row = conn.execute("SELECT last_id FROM chat_reads WHERE user_id=? AND room=?",
                       (int(user_id), house)).fetchone()
    if row is None and house.startswith("dm:"):
        # Shaxsiy suhbat: hali ochilmagan bo'lsa - undagi hamma xabar o'qilmagan.
        row = {"last_id": 0}
    elif row is None:
        # Birinchi marta: hammasi o'qilgan hisoblanadi - yangi odam (yoki shu
        # imkoniyat qo'shilgan kun hamma) yuzlab eski xabarni "yangi" deb ko'rmasin.
        top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM chat_messages WHERE house=?",
                           (house,)).fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO chat_reads (user_id, room, last_id) VALUES (?,?,?)",
                     (int(user_id), house, top))
        conn.commit()
        return top, 0
    hide = "" if int(user_id) < 0 else " AND user_id > 0"
    unread = conn.execute(
        "SELECT COUNT(*) FROM chat_messages WHERE house=? AND id>? AND deleted=0 "
        "AND user_id<>?" + hide,
        (house, row["last_id"], int(user_id))).fetchone()[0]
    return row["last_id"], unread


async def chat_read_state(house, user_id):
    """(o'qilgan oxirgi xabar id si, o'qilmaganlar soni)."""
    def _do():
        conn = _connect()
        try:
            return _read_state(conn, house, user_id)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_unread_counts(user_id, rooms):
    """{xona: o'qilmaganlar soni, "dm": hamma shaxsiy suhbatlarda jami} - kubok oynasidagi tugma va chat yorliqlari uchun."""
    def _do():
        conn = _connect()
        try:
            out = {room: _read_state(conn, house, user_id)[1] for room, house in rooms.items()}
            out["dm"] = _dm_unread(conn, user_id)
            return out
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def mark_chat_read(house, user_id, msg_id):
    """O'qilgan joyni faqat oldinga suradi (eski qurilma orqaga qaytara olmaydi)."""
    def _do():
        conn = _connect()
        try:
            bor = conn.execute("SELECT last_id FROM chat_reads WHERE user_id=? AND room=?",
                               (int(user_id), house)).fetchone()
            if bor and bor["last_id"] >= int(msg_id):
                return                       # joy oldinga surilmaydi - yozish kerak emas
            top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM chat_messages WHERE house=?",
                               (house,)).fetchone()[0]
            last = min(int(msg_id), top)
            if bor and bor["last_id"] >= last:
                return
            conn.execute(
                "INSERT INTO chat_reads (user_id, room, last_id) VALUES (?,?,?) "
                "ON CONFLICT(user_id, room) DO UPDATE SET last_id=MAX(last_id, excluded.last_id)",
                (int(user_id), house, last))
            conn.commit()
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _xabar_atrofi(conn, house, read_id, viewer, before=15, after=100):
    old = conn.execute(
        _CHAT_SELECT + "WHERE c.house=? AND c.id<=? AND c.deleted=0 ORDER BY c.id DESC LIMIT ?",
        (house, int(read_id), before + 1)).fetchall()
    new = conn.execute(
        _CHAT_SELECT + "WHERE c.house=? AND c.id>? AND c.deleted=0 ORDER BY c.id ASC LIMIT ?",
        (house, int(read_id), after + 1)).fetchall()
    more, more_new = len(old) > before, len(new) > after
    rows = list(reversed(old[:before])) + new[:after]
    return _chat_reactions(conn, [_chat_row(r) for r in rows], viewer), more, more_new


async def get_chat_around(house, read_id, viewer, before=15, after=100):
    """Birinchi o'qilmagan xabar atrofi: o'qilganlardan `before` tasi (tushunish uchun)
    va o'qilmaganlardan `after` tasi. (xabarlar, tepada yana bormi, pastda yana bormi)."""
    def _do():
        conn = _connect()
        try:
            return _xabar_atrofi(conn, house, read_id, viewer, before, after)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_bans():
    """{user_id: until} - amaldagi bloklar (until None - butunlay). Muddati o'tganlar o'chiriladi."""
    def _do():
        conn = _connect()
        try:
            conn.execute("DELETE FROM chat_bans WHERE until IS NOT NULL AND until < ?",
                         (_utc_iso(now_tk()),))
            conn.commit()
            return {r["user_id"]: r["until"] for r in conn.execute("SELECT user_id, until FROM chat_bans")}
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_ban(user_id, by, hours=None):
    """Bloklaydi va muddatini qaytaradi (None - butunlay)."""
    def _do():
        conn = _connect()
        try:
            until = _utc_iso(now_tk() + timedelta(hours=hours)) if hours else None
            conn.execute(
                "INSERT OR REPLACE INTO chat_bans (user_id, banned_by, banned_at, until) VALUES (?,?,?,?)",
                (int(user_id), int(by), _utc_iso(now_tk()), until))
            conn.commit()
            return until
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_unban(user_id):
    def _do():
        conn = _connect()
        try:
            conn.execute("DELETE FROM chat_bans WHERE user_id=?", (int(user_id),))
            conn.commit()
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _dm_peer(room, user_id):
    """ "dm:5:12" va 5 -> 12."""
    try:
        a, b = (int(x) for x in room[3:].split(":"))
    except ValueError:
        return None
    return b if a == int(user_id) else a if b == int(user_id) else None


def _chat_user(conn, user_id):
    r = conn.execute("SELECT user_id, COALESCE(first_name, 'Sehrgar') AS name, house, last_seen_at "
                     "FROM users WHERE user_id=?", (int(user_id),)).fetchone()
    return {"uid": r["user_id"], "name": r["name"], "house": r["house"],
            "seen": presence_seen(r["user_id"], r["last_seen_at"])} if r else None


async def chat_user(user_id):
    """Chat uchun odam: {uid, name, house} yoki None."""
    def _do():
        conn = _connect()
        try:
            return _chat_user(conn, user_id)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _chat_members(conn, house, season_id, viewer=0):
    where, args = "u.house IN (%s)" % ",".join("?" * len(UYLAR)), list(UYLAR)
    if house:
        where, args = "u.house=?", [house]
    rows = conn.execute(
        "SELECT u.user_id, COALESCE(u.first_name, 'Sehrgar') AS name, u.house, u.last_seen_at, "
        "COALESCE(SUM(p.points), 0) AS pts FROM users u "
        "LEFT JOIN points p ON p.user_id=u.user_id AND p.season_id=? "
        "WHERE " + where + " AND (u.user_id > 0 OR u.user_id = ?) "
        "GROUP BY u.user_id ORDER BY pts DESC, u.user_id ASC",
        [season_id] + args + [int(viewer or 0)]).fetchall()
    sar, sho = belgilar()
    return [{"uid": r["user_id"], "name": (r["name"] or "Sehrgar").strip()[:40],
             "house": r["house"], "points": r["pts"], "sardor": r["user_id"] in sar,
             "shogird": sho.get(r["user_id"], []),
             "seen": presence_seen(r["user_id"], r["last_seen_at"])} for r in rows]


def chat_members_hozir(house, viewer=0):
    """chat_members - joriy mavsum bo'yicha, bitta ulanishda (chaqiruvchi o'zi oqimda turibdi)."""
    conn = _connect()
    try:
        return _chat_members(conn, house, _ensure_season(conn)["id"], viewer)
    finally:
        conn.close()


async def chat_members(house, season_id, viewer=0):
    """Fakultetga kirganlar (house None - hamma fakultet), shu mavsum ballari bo'yicha."""
    def _do():
        conn = _connect()
        try:
            return _chat_members(conn, house, season_id, viewer)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


# Odamning shaxsiy suhbatlari (oxirgi 100 tasi): ro'yxat ham, o'qilmaganlar soni ham aynan shu xonalardan
_DM_XONALAR = (
    "SELECT room, MAX(id) AS last_id FROM ("
    " SELECT house AS room, id, deleted FROM chat_messages WHERE house >= ? AND house < ? "
    " UNION ALL "
    " SELECT house AS room, id, deleted FROM chat_messages INDEXED BY idx_chat_dm2 "
    " WHERE house >= 'dm:' AND house < 'dm;' AND " + _DM2 + " = ?"
    ") WHERE deleted=0 GROUP BY room ORDER BY last_id DESC LIMIT 100")


def _dm_args(uid):
    return ("dm:%d:" % uid, "dm:%d;" % uid, str(uid))


def _dm_unread(conn, user_id):
    """Hamma shaxsiy suhbatlardagi o'qilmaganlar yig'indisi - chat_dm_list dagi unread lar bilan bir xil, bitta so'rovda."""
    uid = int(user_id)
    hide = "" if uid < 0 else " AND m.user_id > 0"
    return conn.execute(
        "WITH x AS (" + _DM_XONALAR + ") SELECT COALESCE(SUM((SELECT COUNT(*) FROM chat_messages m "
        "WHERE m.house=x.room AND m.id>COALESCE(d.last_id, 0) AND m.deleted=0 AND m.user_id<>?" + hide + ")), 0) "
        "FROM x LEFT JOIN chat_reads d ON d.user_id=? AND d.room=x.room",
        _dm_args(uid) + (uid, uid)).fetchone()[0]


async def chat_dm_list(user_id):
    """Shaxsiy suhbatlar: oxirgi xabari bo'yicha, yangisi tepada."""
    def _do():
        conn = _connect()
        try:
            uid = int(user_id)
            rooms = conn.execute(_DM_XONALAR, _dm_args(uid)).fetchall()
            out = []
            for r in rooms:
                peer = _dm_peer(r["room"], uid)
                if peer is None:
                    continue
                p = conn.execute("SELECT COALESCE(first_name, 'Sehrgar') AS name, house, last_seen_at FROM users "
                                 "WHERE user_id=?", (peer,)).fetchone()
                m = conn.execute("SELECT user_id, message, created_at FROM chat_messages WHERE id=?",
                                 (r["last_id"],)).fetchone()
                out.append({
                    "room": "dm:%d" % peer,
                    "peer": {"uid": peer, "name": p["name"] if p else "Sehrgar", "house": p["house"] if p else None,
                             "seen": presence_seen(peer, p["last_seen_at"] if p else None)},
                    "last": {"uid": m["user_id"], "text": (m["message"] or "")[:120], "time": m["created_at"]},
                    "unread": _read_state(conn, r["room"], uid)[1],
                })
            return out
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


DM_PRIVACY = ("all", "house", "none")


def _dm_state(conn, sender, peer, room):
    s, p = int(sender), int(peer)
    if conn.execute("SELECT 1 FROM chat_blocks WHERE user_id=? AND blocked_id=?", (s, p)).fetchone():
        return "blocked_by_me"
    if conn.execute("SELECT 1 FROM chat_blocks WHERE user_id=? AND blocked_id=?", (p, s)).fetchone():
        return "closed"
    row = conn.execute("SELECT dm_privacy, house FROM users WHERE user_id=?", (p,)).fetchone()
    privacy = (row["dm_privacy"] if row else None) or "all"
    if privacy == "all":
        return "ok"
    if privacy == "house":
        mine = conn.execute("SELECT house FROM users WHERE user_id=?", (s,)).fetchone()
        if mine and row and mine["house"] and mine["house"] == row["house"]:
            return "ok"
    if conn.execute("SELECT 1 FROM chat_messages WHERE house=? AND user_id=? LIMIT 1",
                    (room, p)).fetchone():
        return "ok"
    return "closed"


async def dm_state(sender, peer, room):
    """sender peer ga shu shaxsiy suhbatda yoza oladimi:
    "ok"; "blocked_by_me" - sender uni bloklagan; "closed" - peer bloklagan yoki
    uning sozlamasi ruxsat bermaydi. peer shu suhbatda o'zi yozgan bo'lsa - sozlama
    to'siq emas (o'zi boshlagan suhbatga javob olsin), blok esa baribir to'siq."""
    def _do():
        conn = _connect()
        try:
            return _dm_state(conn, sender, peer, room)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def dm_settings(user_id):
    """{"privacy": ..., "blocked": [{uid, name, house}]}"""
    def _do():
        conn = _connect()
        try:
            row = conn.execute("SELECT dm_privacy FROM users WHERE user_id=?", (int(user_id),)).fetchone()
            blocked = conn.execute(
                "SELECT b.blocked_id AS uid, COALESCE(u.first_name, 'Sehrgar') AS name, u.house "
                "FROM chat_blocks b LEFT JOIN users u ON u.user_id=b.blocked_id "
                "WHERE b.user_id=? ORDER BY b.created_at DESC", (int(user_id),)).fetchall()
            return {"privacy": (row["dm_privacy"] if row else None) or "all",
                    "blocked": [{"uid": r["uid"], "name": r["name"], "house": r["house"]} for r in blocked]}
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def set_dm_privacy(user_id, value):
    def _do():
        conn = _connect()
        try:
            conn.execute("UPDATE users SET dm_privacy=? WHERE user_id=?", (value, int(user_id)))
            conn.commit()
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def dm_block(user_id, other, on=True):
    def _do():
        conn = _connect()
        try:
            if on:
                conn.execute("INSERT OR IGNORE INTO chat_blocks (user_id, blocked_id, created_at) VALUES (?,?,?)",
                             (int(user_id), int(other), _utc_iso(now_tk())))
            else:
                conn.execute("DELETE FROM chat_blocks WHERE user_id=? AND blocked_id=?",
                             (int(user_id), int(other)))
            conn.commit()
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _max_rev(conn, house):
    return conn.execute("SELECT COALESCE(MAX(rev), 0) FROM chat_messages WHERE house=?",
                        (house,)).fetchone()[0]


async def chat_ochish(house, viewer, peer_id=None, oqilmagandan=False):
    """Xonani ochish - hammasi bitta ulanishda va bitta navbatda (ilgari 4-6 ta alohida). Tartibi muhim: raqam (rev)
    ro'yxatdan OLDIN olinadi - oradagi o'zgarish keyingi so'rovda takror kelsa ham ilova uni taniydi, yo'qolmaydi.
    peer_id - shaxsiy suhbatdosh (bunday odam yo'q bo'lsa None qaytadi); oqilmagandan - birinchi o'qilmagan xabardan."""
    def _do():
        conn = _connect()
        try:
            out = {}
            if peer_id is not None:
                out["peer"] = _chat_user(conn, peer_id)
                if not out["peer"]:
                    return None
            out["rev"] = _max_rev(conn, house)
            out["read"], out["unread"] = _read_state(conn, house, viewer)
            if peer_id is not None:
                out["dm_state"] = _dm_state(conn, viewer, peer_id, house)
            if out["unread"] and oqilmagandan:
                out["messages"], out["more"], out["more_new"] = _xabar_atrofi(conn, house, out["read"], viewer)
            else:
                out["messages"] = _xabarlar(conn, house, 50, viewer=viewer)
                out["more"] = len(out["messages"]) == 50
            return out
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_max_rev(house):
    def _do():
        conn = _connect()
        try:
            return _max_rev(conn, house)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def post_chat_message(house, user_id, message, reply_to=None, chess=None, duel=None, tosh=None, mjang=None, poyga=None):
    """Xabarni saqlaydi va uni ro'yxatdagi ko'rinishida qaytaradi.

    reply_to boshqa xonadagi yoki o'chirilgan xabarga ishora qilsa - e'tiborsiz qoldiriladi.
    """
    def _do():
        conn = _connect()
        try:
            target = None
            if reply_to:
                ok = conn.execute(
                    "SELECT 1 FROM chat_messages WHERE id=? AND house=? AND deleted=0",
                    (int(reply_to), house)).fetchone()
                target = int(reply_to) if ok else None
            stamp = _utc_iso(now_tk())
            cur = conn.execute(
                "INSERT INTO chat_messages (house, user_id, message, created_at, reply_to, chess, duel, tosh, mjang, poyga, rev) "
                "VALUES (?,?,?,?,?,?,?,?,?,?," + _NEXT_REV + ")",
                (house, int(user_id), message.strip(), stamp, target, chess, duel, tosh, mjang, poyga)
            )
            conn.commit()
            return _chat_one(conn, cur.lastrowid, user_id)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _qabulsiz_taklif(m):
    """Chat kartasi - hech kim qabul qilmagan va endi ochiq emas (muddati o'tgan / bekor qilingan) o'yin taklifi."""
    c = m.get("chess")
    if c and c["status"] in ("aborted", "expired") and not (c.get("black") and c.get("white", {}).get("uid")):
        return True
    return any(m.get(k) and m[k]["status"] == "expired" for k in ("duel", "tosh", "mjang", "poyga"))


async def eski_takliflarni_ochir(house, user_id, yangi_id):
    """Yangi o'yin taklifi tashlanganda shu odamning shu xonadagi qabul qilinmay qolgan eski kartalari chatdan o'chadi
    (chat tahlili 2026-10-23: «Katta zalda o'yin taklifi kartalari ketma-ket ko'p tashlanadi» - 16-oktabrda Katta zaldagi
    71 xabardan 38 tasi taklif edi). O'ynalgan / ketayotgan o'yin kartalari qoladi. O'chirilganlar soni."""
    def _do():
        conn = _connect()
        try:
            rows = conn.execute(_CHAT_SELECT + "WHERE c.house=? AND c.user_id=? AND c.deleted=0 AND c.id<>? AND "
                                "(c.chess IS NOT NULL OR c.duel IS NOT NULL OR c.tosh IS NOT NULL OR c.mjang IS NOT NULL OR c.poyga IS NOT NULL) "
                                "ORDER BY c.id DESC LIMIT 60", (house, int(user_id), int(yangi_id))).fetchall()
            n = 0
            for r in rows:
                if _qabulsiz_taklif(_chat_row(r)):
                    conn.execute("UPDATE chat_messages SET message='', deleted=1, rev=" + _NEXT_REV + " WHERE id=?", (r["id"],))
                    n += 1
            conn.commit()
            return n
        finally:
            conn.close()
    try:
        return await asyncio.to_thread(_do)
    except Exception as e:
        logging.warning("Eski takliflar o'chirilmadi (%s): %s", user_id, e)
        return 0


JOIN_TEXT = "🎩 Saralash qalpog'i meni shu fakultetga yubordi!"


async def post_join(house, user_id):
    """Fakultet chatiga "xush kelibsiz" xabari (bir odamga bir fakultetda bir marta).
    Ilova uni karta qilib chizadi; eski ilova JOIN_TEXT ni oddiy xabar sifatida ko'radi."""
    def _do():
        conn = _connect()
        try:
            if conn.execute("SELECT 1 FROM chat_messages WHERE house=? AND user_id=? AND kind='join'",
                            (house, int(user_id))).fetchone():
                return None
            cur = conn.execute(
                "INSERT INTO chat_messages (house, user_id, message, created_at, kind, rev) "
                "VALUES (?,?,?,?,'join'," + _NEXT_REV + ")",
                (house, int(user_id), JOIN_TEXT, _utc_iso(now_tk())))
            conn.commit()
            return _chat_one(conn, cur.lastrowid, user_id)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


def _own_live_message(conn, house, msg_id):
    return conn.execute(
        "SELECT id, user_id, created_at FROM chat_messages WHERE id=? AND house=? AND deleted=0",
        (int(msg_id), house)).fetchone()


async def edit_chat_message(house, user_id, msg_id, text):
    """O'z xabarini tahrirlash (CHAT_EDIT_HOURS soat ichida). Xato bo'lsa - matn kodi."""
    def _do():
        conn = _connect()
        try:
            row = _own_live_message(conn, house, msg_id)
            if not row or row["user_id"] != int(user_id):
                return "not_found"
            special = conn.execute("SELECT chess, kind, duel, tosh, mjang, poyga FROM chat_messages WHERE id=?", (row["id"],)).fetchone()
            if any(special):
                return "not_editable"       # shaxmat kartasi va xush kelibsiz tahrirlanmaydi
            made = _parse_iso(row["created_at"])
            if made and (now_tk() - made).total_seconds() > CHAT_EDIT_HOURS * 3600:
                return "too_old"
            conn.execute(
                "UPDATE chat_messages SET message=?, edited_at=?, rev=" + _NEXT_REV + " WHERE id=?",
                (text.strip(), _utc_iso(now_tk()), row["id"]))
            conn.commit()
            return _chat_one(conn, row["id"], user_id)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_bump_chess(game_id):
    """Shaxmat o'yini holati o'zgardi - unga bog'langan kartalar jonli yangilansin.
    Qaysi xonalar o'zgargani qaytadi (ularni kutib turganlar uyg'otiladi)."""
    def _do():
        conn = _connect()
        try:
            rooms = [r[0] for r in conn.execute(
                "SELECT DISTINCT house FROM chat_messages WHERE chess=? AND deleted=0", (str(game_id),))]
            if rooms:
                conn.execute("UPDATE chat_messages SET rev=" + _NEXT_REV + " WHERE chess=? AND deleted=0",
                             (str(game_id),))
                conn.commit()
            return rooms
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_bump_duel(match_id):
    """Do'stona duel holati o'zgardi - chatdagi kartasi jonli yangilansin. Qaysi xonalar o'zgargani qaytadi."""
    def _do():
        conn = _connect()
        try:
            rooms = [r[0] for r in conn.execute("SELECT DISTINCT house FROM chat_messages WHERE duel=? AND deleted=0", (int(match_id),))]
            if rooms:
                conn.execute("UPDATE chat_messages SET rev=" + _NEXT_REV + " WHERE duel=? AND deleted=0", (int(match_id),))
                conn.commit()
            return rooms
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_bump_oyin(kol, match_id):
    """Toshchalar ("tosh") / Maxluqlar jangi ("mjang") do'stona o'yini holati o'zgardi - chatdagi kartasi jonli yangilansin."""
    assert kol in ("tosh", "mjang", "poyga")

    def _do():
        conn = _connect()
        try:
            rooms = [r[0] for r in conn.execute("SELECT DISTINCT house FROM chat_messages WHERE %s=? AND deleted=0" % kol, (int(match_id),))]
            if rooms:
                conn.execute("UPDATE chat_messages SET rev=" + _NEXT_REV + " WHERE %s=? AND deleted=0" % kol, (int(match_id),))
                conn.commit()
            return rooms
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def delete_chat_message(house, user_id, msg_id, admin=False):
    """O'z xabarini (admin - istalganini) o'chiradi. Qator qoladi, matn tozalanadi:
    boshqa ilovalar o'zgarish raqami orqali "o'chirildi" deb bilib oladi."""
    def _do():
        conn = _connect()
        try:
            row = _own_live_message(conn, house, msg_id)
            if not row or (row["user_id"] != int(user_id) and not admin):
                return False
            conn.execute(
                "UPDATE chat_messages SET message='', deleted=1, rev=" + _NEXT_REV + " WHERE id=?",
                (row["id"],))
            conn.execute("DELETE FROM chat_reactions WHERE message_id=?", (row["id"],))
            conn.commit()
            return True
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def chat_message_info(house, msg_id, viewer=0, admin=False):
    """Xabar haqida: kim reaksiya bosgan va kim o'qigan (egasi, 2026-10-10).
    O'QIGANLAR faqat xabar egasiga va adminga beriladi (egasi, 2026-10-10); reaksiyalar - hammaga.
    O'qigan = shu xonada o'qilgan joyi (chat_reads.last_id) shu xabarga yetgan yoki o'tgan odam; muallifning o'zi kirmaydi.
    Sinov o'quvchilari (manfiy raqam) faqat sinov o'quvchisiga ko'rinadi."""
    def _do():
        conn = _connect()
        try:
            row = _own_live_message(conn, house, msg_id)
            if not row:
                return None
            sinov = "" if int(viewer or 0) < 0 else " AND x.user_id > 0"
            reak = [{"e": r["emoji"], "uid": r["user_id"], "name": (r["first_name"] or "").strip()[:40] or "Sehrgar", "house": r["house"]}
                    for r in conn.execute(
                        "SELECT x.emoji, x.user_id, u.first_name, u.house FROM chat_reactions x "
                        "LEFT JOIN users u ON u.user_id = x.user_id WHERE x.message_id=?" + sinov + " ORDER BY x.rowid",
                        (row["id"],))]
            if not (admin or int(viewer or 0) == int(row["user_id"])):
                return {"reactions": reak, "can_read": False, "readers_n": 0, "readers": []}
            oq = conn.execute(
                "SELECT x.user_id, u.first_name, u.house FROM chat_reads x LEFT JOIN users u ON u.user_id = x.user_id "
                "WHERE x.room=? AND x.last_id>=? AND x.user_id<>?" + sinov + " ORDER BY u.last_seen_at DESC",
                (house, row["id"], row["user_id"])).fetchall()
            return {"reactions": reak, "can_read": True, "readers_n": len(oq),
                    "readers": [{"uid": r["user_id"], "name": (r["first_name"] or "").strip()[:40] or "Sehrgar", "house": r["house"]}
                                for r in oq[:200]]}
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def react_chat_message(house, user_id, msg_id, emoji):
    """Reaksiya: bir odam - bir xabarga bitta. Xuddi shu belgini qayta bosish uni olib tashlaydi."""
    def _do():
        conn = _connect()
        try:
            row = _own_live_message(conn, house, msg_id)
            if not row:
                return None
            old = conn.execute(
                "SELECT emoji FROM chat_reactions WHERE message_id=? AND user_id=?",
                (row["id"], int(user_id))).fetchone()
            if old and old["emoji"] == emoji:
                conn.execute("DELETE FROM chat_reactions WHERE message_id=? AND user_id=?",
                             (row["id"], int(user_id)))
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO chat_reactions (message_id, user_id, emoji) VALUES (?,?,?)",
                    (row["id"], int(user_id), emoji))
            conn.execute("UPDATE chat_messages SET rev=" + _NEXT_REV + " WHERE id=?", (row["id"],))
            conn.commit()
            return _chat_one(conn, row["id"], user_id)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


# ---------------------------------------------------------------- sinov hisobi

async def test_reset(user_id, bosqich=None):
    """Sinov o'quvchisining (manfiy raqamli hisob) hamma izini o'chiradi.

    bosqich="kurs1" (egasi, 2026-10-11): o'chirilgach o'quvchi SARALANGAN va 1-KURSNI ENDIGINA TUGATGAN holda qayta
    yaratiladi - fakulteti (avvalgisi yoki tasodifiy), har fandan hpdars.KURS_2 tadan dars (bahosi 4). Qaytaradi: fakultet.
    bosqich="nol" - CHINAKAM NOLDAN: Gringotts, tayoqcha, bilet ham yo'q (birinchi marta kirgan odamdek).
    Bo'lmasa - saralanish boshi (fakulteti yo'q; Gringotts, tayoqcha, bilet olingan), qaytaradi: None.

    Admin ilovadagi "Noldan boshlash" tugmasini bosganda chaqiriladi: shundan
    keyin u ilovaga xuddi birinchi marta kirgan odamdek tushadi. Manfiy bo'lmagan
    raqam kelsa hech narsa qilmaydi - asl hisoblar himoyalangan.
    """
    uid = int(user_id)
    if uid >= 0:
        raise ValueError("test_reset faqat manfiy (sinov) raqam uchun")

    def _do():
        conn = _connect()
        try:
            eski = conn.execute("SELECT house FROM users WHERE user_id=?", (uid,)).fetchone()
            eski_uy = eski["house"] if eski and eski["house"] in HOUSES else None
            conn.execute(
                "DELETE FROM chat_reactions WHERE user_id=? OR message_id IN "
                "(SELECT id FROM chat_messages WHERE user_id=?)", (uid, uid))
            # Sinov o'quvchisining xabariga javob bo'lgan qatorlar osilib qolmasin
            conn.execute(
                "UPDATE chat_messages SET reply_to=NULL WHERE reply_to IN "
                "(SELECT id FROM chat_messages WHERE user_id=?)", (uid,))
            for sql in (
                    "DELETE FROM chat_messages WHERE user_id=?",
                    "DELETE FROM chat_reads WHERE user_id=?",
                    "DELETE FROM chat_bans WHERE user_id=?",
                    "DELETE FROM chat_blocks WHERE user_id=? OR blocked_id=?",
                    "DELETE FROM points WHERE user_id=?",
                    "DELETE FROM answers WHERE user_id=?",
                    "DELETE FROM question_assignments WHERE user_id=?",
                    "DELETE FROM badges WHERE user_id=?",
                    "DELETE FROM nishon WHERE user_id=?",
                    "DELETE FROM sandiq WHERE user_id=?",
                    "DELETE FROM qurbaqa WHERE user_id=?",
                    "DELETE FROM chess_games WHERE white_uid=? OR black_uid=?",
                    "DELETE FROM chess_ratings WHERE user_id=?",
                    "DELETE FROM chess_bot_results WHERE user_id=?",
                    "DELETE FROM dars_daraja WHERE user_id=?",
                    "DELETE FROM dars_baho WHERE user_id=?",
                    "DELETE FROM dars_bellashuv WHERE user_id=?",
                    "DELETE FROM dars_rekord WHERE user_id=?",
                    "UPDATE qahramon_suhbat SET user_id=0, savol='', javob='' WHERE user_id=?",
                    "DELETE FROM issiq WHERE user_id=?",
                    "DELETE FROM issiq_hosil WHERE user_id=?",
                    "DELETE FROM qoriq WHERE user_id=?",
                    "DELETE FROM duel_oyin WHERE user_id=?",
                    "DELETE FROM duel_saral WHERE user_id=?",
                    "DELETE FROM duel_reyting WHERE user_id=?",
                    "DELETE FROM duel_qatnash WHERE user_id=?",
                    "DELETE FROM sh_qatnash WHERE user_id=?",
                    "DELETE FROM vk_qatnash WHERE user_id=?",
                    "DELETE FROM pg_qatnash WHERE user_id=?",
                    "DELETE FROM sorov_ovoz WHERE user_id=?",
                    "DELETE FROM dokon_jihoz WHERE user_id=?",
                    "DELETE FROM dokon_damlama WHERE user_id=?",
                    "DELETE FROM dokon_ishlatildi WHERE user_id=?",
                    "DELETE FROM tosh_qatnash WHERE user_id=?",
                    "DELETE FROM mj_qatnash WHERE user_id=?",
                    "DELETE FROM mj_toplam WHERE user_id=?",
                    "DELETE FROM pochta WHERE user_id=?",
                    "UPDATE users SET invited_by=NULL, ref_awarded_at=NULL WHERE invited_by=?",
                    "DELETE FROM users WHERE user_id=?"):
                try:
                    conn.execute(sql, (uid, uid) if sql.count("?") == 2 else (uid,))
                except sqlite3.OperationalError:
                    # Jadval hali yaratilmagan bo'lsa (masalan shaxmat) - o'tamiz
                    pass
            # Boshlanish nuqtasi - SARALANISH (egasi, 2026-10-11): Gringotts, tayoqcha va bilet olingan holda
            _touch_user(conn, uid)
            hozir = _utc_iso(now_tk())
            if bosqich != "nol":
                conn.execute("UPDATE users SET galleons=?, vault_at=?, wand_at=?, ticket_at=? WHERE user_id=?",
                             (START_GALLEONS - WAND_PRICE, hozir, hozir, hozir, uid))
            uy = None
            if bosqich == "kurs1":
                import hpdars                                     # hpdars hpcup ni import qiladi - shu yerda
                uy = eski_uy or random.choice(list(HOUSES))
                conn.execute("UPDATE users SET house=?, sorted_at=? WHERE user_id=?", (uy, hozir, uid))
                kun = now_tk().strftime("%Y-%m-%d")
                for f in hpdars.DARSLAR:
                    conn.execute("INSERT OR REPLACE INTO dars_daraja (user_id, dars, daraja, kun) VALUES (?,?,?,?)", (uid, f, hpdars.KURS_2, kun))
                    for d in range(1, hpdars.KURS_2 + 1):
                        try:
                            conn.execute("INSERT OR REPLACE INTO dars_baho (user_id, dars, daraja, baho) VALUES (?,?,?,4)", (uid, f, d))
                        except sqlite3.OperationalError:
                            pass
            conn.commit()
            _uy_ozgardi(uid)
            return uy
        finally:
            conn.close()

    return await asyncio.to_thread(_do)


# ---------------------------------------------------------------- Gringotts hamyoni

# Onboarding iqtisodi. Asardagi narx: tayoqcha 7 galleon. Boshlang'ich puldan
# tayoqchadan keyin ham ortib qoladi.
START_GALLEONS = 25
WAND_PRICE = 7


def _wallet_row(conn, user_id):
    return conn.execute(
        "SELECT galleons, vault_at, wand_at, ticket_at FROM users WHERE user_id=?",
        (int(user_id),)).fetchone()


def _wallet_out(row):
    if not row:
        return {"galleons": 0, "vault": False, "wand": False, "ticket": False}
    return {
        "galleons": int(row["galleons"] or 0),
        "vault": bool(row["vault_at"]),
        "wand": bool(row["wand_at"]),
        "ticket": bool(row["ticket_at"]),
        "prices": {"wand": WAND_PRICE},
    }


async def wallet(user_id):
    """Hamyon holati: qoldiq, xona ochilganmi, tayoqcha, bilet."""
    def _do():
        conn = _connect()
        try:
            row = _wallet_row(conn, user_id)
            if not row:                      # yangi odam: standart qiymatlar uchun (saqlanmaydi)
                _touch_user(conn, user_id)
                row = _wallet_row(conn, user_id)
            return _wallet_out(row)
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def open_vault(user_id):
    """Gringottsdagi xonani ochadi - boshlang'ich pul BIR MARTA beriladi."""
    def _do():
        conn = _connect()
        try:
            _touch_user(conn, user_id)
            row = _wallet_row(conn, user_id)
            if row and row["vault_at"]:
                return _wallet_out(row), False        # allaqachon ochilgan
            conn.execute(
                "UPDATE users SET galleons = galleons + ?, vault_at = ? WHERE user_id = ?",
                (START_GALLEONS, _utc_iso(now_tk()), int(user_id)))
            conn.commit()
            return _wallet_out(_wallet_row(conn, user_id)), True
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def buy(user_id, item):
    """Xarid: hozircha faqat item = "wand". (holat, xato) qaytaradi.

    Xatolar: "yoq" (noma'lum narsa), "vault" (xona ochilmagan),
    "pul" (yetmaydi), "bor" (allaqachon olingan).
    """
    def _do():
        conn = _connect()
        try:
            _touch_user(conn, user_id)
            row = _wallet_row(conn, user_id)
            if not row or not row["vault_at"]:
                return _wallet_out(row), "vault"

            if item == "wand":
                if row["wand_at"]:
                    return _wallet_out(row), "bor"
                narx, ustun, qiymat = WAND_PRICE, "wand_at", _utc_iso(now_tk())
            else:
                return _wallet_out(row), "yoq"

            if int(row["galleons"] or 0) < narx:
                return _wallet_out(row), "pul"

            conn.execute(
                "UPDATE users SET galleons = galleons - ?, " + ustun + " = ? WHERE user_id = ?",
                (narx, qiymat, int(user_id)))
            conn.commit()
            return _wallet_out(_wallet_row(conn, user_id)), None
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


async def give_ticket(user_id, qolida=False):
    """Hagrid biletni beradi (bepul). Xaridlar tugagan bo'lishi kerak.

    Tayoqcha tanlanganda ilova xaridni bir marta yuboradi. O'sha so'rov yo'lda yo'qolsa (yoki
    tayoqcha Gringottsdan oldin olingan bo'lsa) wand_at bo'sh qolib, odam platformada to'xtab
    qolardi (2026-12-26: 18 kishi). Tayoqchasi borligi ma'lum bo'lsa - ilova aytsa (`qolida`)
    yoki hodisasi yozilgan bo'lsa - xarid shu yerda yozib qo'yiladi."""
    def _do():
        conn = _connect()
        try:
            _touch_user(conn, user_id)
            row = _wallet_row(conn, user_id)
            if row and not row["wand_at"]:
                if not (qolida or conn.execute(
                        "SELECT 1 FROM events WHERE user_id=? AND payload LIKE 'wand_%' LIMIT 1",
                        (int(user_id),)).fetchone()):
                    return _wallet_out(row), "tayoqcha"
                t = _utc_iso(now_tk())
                pul = int(row["galleons"] or 0) + (0 if row["vault_at"] else START_GALLEONS)
                conn.execute(
                    "UPDATE users SET galleons=?, vault_at=COALESCE(vault_at, ?), wand_at=? WHERE user_id=?",
                    (max(0, pul - WAND_PRICE), t, t, int(user_id)))
                conn.commit()
                row = _wallet_row(conn, user_id)
            if not row:
                return _wallet_out(row), "tayoqcha"
            if row["ticket_at"]:
                return _wallet_out(row), None
            conn.execute("UPDATE users SET ticket_at = ? WHERE user_id = ?",
                         (_utc_iso(now_tk()), int(user_id)))
            conn.commit()
            return _wallet_out(_wallet_row(conn, user_id)), None
        finally:
            conn.close()
    return await asyncio.to_thread(_do)


# ---------------------------------------------------------------- direktor (egasi, 2026-10-24)

def ism(raw):
    """Ro'yxatlar uchun qisqa ism - birinchi so'z; direktor ismi to'liq qoladi."""
    raw = (raw or "").strip()
    if raw == DIREKTOR_ISM:
        return raw
    return raw.split()[0] if raw else "Sehrgar"


def direktor_qil(user_id):
    """Hisobni Xogvarts direktori qiladi (ism «Albus Dambldor», fakultet DIREKTOR).
    Avval yopilgan haftalar tarixi muhrlanadi (o'tgan haftalar raqami o'zgarmasin).
    Avvalgi fakultet saqlanmaydi - qaytarish kerak bo'lsa qo'lda yoziladi."""
    conn = _connect()
    try:
        _muhrla(conn)
        conn.execute("UPDATE users SET house=?, first_name=? WHERE user_id=?",
                     (DIREKTOR, DIREKTOR_ISM, int(user_id)))
        conn.commit()
        _uy_ozgardi(user_id)
        return conn.execute("SELECT changes()").fetchone()[0]
    finally:
        conn.close()


# ---------------------------------------------------------------- hafta sardori (egasi, 2026-10-25)
# O'quvchi taklifi (chat, 22-okt): «har fakultetga sardor, natijaga qarab, haftalik». Egasi qarorlari: tanlov avtomatik (ovoz
# berish yo'q), takrorlanishi mumkin, nomi «Hafta sardori» (yo'riqnomadagi Persi Uizli kabi sardorlar bilan chalkashmasin).
# Har hafta yopilgach har fakultetda o'sha hafta eng ko'p ball to'plagan o'quvchi keyingi haftaga sardor. Faqat obro': belgi
# (chat, profil, a'zolar ro'yxati), kubok sahifasidagi «Hafta sardorlari», «Sardor» nishoni, kubok xatida. Ball/galleon yo'q.
SARDOR_DDL = ("CREATE TABLE IF NOT EXISTS sardor (season_id INTEGER NOT NULL, house TEXT NOT NULL, user_id INTEGER NOT NULL, "
              "ball INTEGER NOT NULL, PRIMARY KEY (season_id, house))")
SARDOR_KESH = 60
SARDOR_DAN = "2026-10-25"     # birinchi sardorlar - 25-oktabrda yopilgan haftadan (oldingi haftalar uchun sardor/nishon yo'q)
_sardor_kesh = {"t": 0.0, "d": {}}


def _sardor_hafta(conn, season_id):
    """Yopilgan hafta sardorlari {fakultet: (uid, ball)}; birinchi so'ralganda hisoblanib yoziladi (keyin o'zgarmaydi).
    Teng ballda - balni oldinroq to'plagan (haftaning eng yaxshi uchligidagi tartib)."""
    conn.execute(SARDOR_DDL)
    rows = conn.execute("SELECT house, user_id, ball FROM sardor WHERE season_id=?", (season_id,)).fetchall()
    if not rows:
        st = conn.execute("SELECT status, ends_at FROM seasons WHERE id=?", (season_id,)).fetchone()
        if not st or st["status"] != "closed" or str(st["ends_at"])[:10] < SARDOR_DAN:
            return {}
        for r in conn.execute(
                "SELECT p.user_id, u.house, SUM(p.points) AS pts, MIN(p.id) AS f FROM points p JOIN users u ON u.user_id = p.user_id "
                "WHERE p.season_id = ? AND p.user_id > 0 AND u.house IN " + _UY_SQL + " "
                "GROUP BY p.user_id HAVING pts > 0 ORDER BY pts DESC, f ASC", (season_id,)).fetchall():
            conn.execute("INSERT OR IGNORE INTO sardor (season_id, house, user_id, ball) VALUES (?,?,?,?)",
                         (season_id, r["house"], r["user_id"], r["pts"]))
        conn.commit()
        rows = conn.execute("SELECT house, user_id, ball FROM sardor WHERE season_id=?", (season_id,)).fetchall()
    return {r["house"]: (r["user_id"], r["ball"]) for r in rows}


def _sardorlar(conn):
    """Hozirgi hafta sardorlari - oxirgi yopilgan haftadan: {fakultet: {uid, name, ball}}."""
    s = conn.execute("SELECT id FROM seasons WHERE status='closed' ORDER BY starts_at DESC, id DESC LIMIT 1").fetchone()
    if not s:
        return {}
    out = {}
    for h, (uid, ball) in _sardor_hafta(conn, s["id"]).items():
        r = conn.execute("SELECT COALESCE(first_name, 'Sehrgar') AS name FROM users WHERE user_id=?", (uid,)).fetchone()
        out[h] = {"uid": uid, "name": ism(r["name"] if r else "Sehrgar")[:20], "ball": ball}
    return out


def sardorlar():
    """Keshlangan (daqiqada bir hisoblanadi) - chat har xabarda so'raydi."""
    hozir = time.time()
    if hozir - _sardor_kesh["t"] > SARDOR_KESH:
        conn = _connect()
        try:
            _sardor_kesh["d"] = _sardorlar(conn)
        finally:
            conn.close()
        _sardor_kesh["t"] = hozir
    return _sardor_kesh["d"]


def sardormi(uid):
    try:
        return any(x["uid"] == int(uid) for x in sardorlar().values())
    except Exception:
        return False


# PROFESSOR SHOGIRDI (o'quvchi taklifi, egasi 2026-10-31): har hafta yopilgach har fan bellashuvida o'sha hafta eng ko'p
# ball olgan o'quvchi (ref m:<fan>:<kun>) keyingi haftaga shu fan professorining shogirdi. Faqat obro': belgi, nishon,
# kubok xati. Ball/galleon yo'q. Takrorlanishi va bir odamda bir nechta fan bo'lishi mumkin.
SHOGIRD_DDL = ("CREATE TABLE IF NOT EXISTS shogird (season_id INTEGER NOT NULL, dars TEXT NOT NULL, user_id INTEGER NOT NULL, "
               "ball INTEGER NOT NULL, PRIMARY KEY (season_id, dars))")
SHOGIRD_DAN = "2026-11-01"    # birinchi shogirdlar - 1-noyabrda yopiladigan haftadan
_shogird_kesh = {"t": 0.0, "d": {}}


def _shogird_hafta(conn, season_id):
    """Yopilgan hafta shogirdlari {fan: (uid, ball)}; birinchi so'ralganda yoziladi. Teng ballda - oldinroq olgan."""
    conn.execute(SHOGIRD_DDL)
    rows = conn.execute("SELECT dars, user_id, ball FROM shogird WHERE season_id=?", (season_id,)).fetchall()
    if not rows:
        st = conn.execute("SELECT status, ends_at FROM seasons WHERE id=?", (season_id,)).fetchone()
        if not st or st["status"] != "closed" or str(st["ends_at"])[:10] < SHOGIRD_DAN:
            return {}
        jami = {}
        for r in conn.execute("SELECT p.id, p.user_id, p.source_ref, p.points FROM points p JOIN users u ON u.user_id = p.user_id "
                              "WHERE p.season_id = ? AND p.source_ref LIKE 'm:%' AND p.user_id > 0 AND u.house IN " + _UY_SQL +
                              " ORDER BY p.id", (season_id,)).fetchall():
            q = str(r["source_ref"]).split(":")
            if len(q) == 3:
                o = jami.setdefault(q[1], {}).setdefault(r["user_id"], [0, r["id"]])
                o[0] += r["points"]
        for dars, odam in jami.items():
            uid, (ball, _f) = min(odam.items(), key=lambda x: (-x[1][0], x[1][1]))
            conn.execute("INSERT OR IGNORE INTO shogird (season_id, dars, user_id, ball) VALUES (?,?,?,?)", (season_id, dars, uid, ball))
        conn.commit()
        rows = conn.execute("SELECT dars, user_id, ball FROM shogird WHERE season_id=?", (season_id,)).fetchall()
    return {r["dars"]: (r["user_id"], r["ball"]) for r in rows}


def _shogirdlar(conn):
    """Hozirgi shogirdlar - oxirgi yopilgan haftadan: {fan: {uid, name, house, ball}}."""
    s = conn.execute("SELECT id FROM seasons WHERE status='closed' ORDER BY starts_at DESC, id DESC LIMIT 1").fetchone()
    if not s:
        return {}
    out = {}
    for dars, (uid, ball) in _shogird_hafta(conn, s["id"]).items():
        r = conn.execute("SELECT COALESCE(first_name, 'Sehrgar') AS name, house FROM users WHERE user_id=?", (uid,)).fetchone()
        out[dars] = {"uid": uid, "name": ism(r["name"] if r else "Sehrgar")[:20], "house": r["house"] if r else None, "ball": ball}
    return out


def shogirdlar():
    """Keshlangan (daqiqada bir hisoblanadi) - chat har xabarda so'raydi."""
    hozir = time.time()
    if hozir - _shogird_kesh["t"] > SARDOR_KESH:
        conn = _connect()
        try:
            _shogird_kesh["d"] = _shogirdlar(conn)
        finally:
            conn.close()
        _shogird_kesh["t"] = hozir
    return _shogird_kesh["d"]


def belgilar():
    """({sardor uid lari}, {uid: [fanlar]}) - uzun a'zolar ro'yxati uchun: har a'zoda sardormi/shogird_fanlari chaqirmaslik."""
    try:
        sar = {x["uid"] for x in sardorlar().values()}
    except Exception:
        sar = set()
    sho = {}
    try:
        for fan, x in sorted(shogirdlar().items()):
            sho.setdefault(x["uid"], []).append(fan)
    except Exception:
        sho = {}
    return sar, sho


def shogird_fanlari(uid):
    """Shu odam qaysi fanlarda shogird (saralangan ro'yxat)."""
    try:
        return sorted(k for k, x in shogirdlar().items() if x["uid"] == int(uid))
    except Exception:
        return []
