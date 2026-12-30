import os, json, time, asyncio, logging
import gspread
import hphovuz
from google.oauth2.service_account import Credentials

SHEET_ID = os.getenv("SHEET_ID", "")
KEY_PATH = os.getenv("GOOGLE_KEY_PATH", "google_key.json")
_ws = None
_last_try = 0.0
RETRY_SECONDS = 300   # ulanish bo'lmasa, shuncha vaqtdan keyin qayta urinish
KUTISH = (10, 120)    # soniya: ulanish va javob. gspread o'zi cheksiz kutadi - osilgan so'rov oqimni band qilib qo'yardi


def _configured():
    return bool(SHEET_ID) and os.path.exists(KEY_PATH)


def _connect():
    """Jadvalga ulanadi. Ilgari bu faqat import paytida bir marta bo'lardi:
    ishga tushish lahzasida tarmoq uzilsa, Sheets keyingi qayta ishga
    tushishgacha butunlay o'chib qolardi (2026-09-10 da shunday bo'ldi)."""
    global _ws, _last_try
    _last_try = time.time()
    try:
        scopes = ["https://www.googleapis.com/auth/spreadsheets",
                  "https://www.googleapis.com/auth/drive"]
        creds = Credentials.from_service_account_file(KEY_PATH, scopes=scopes)
        gc = gspread.authorize(creds)
        if hasattr(gc, "set_timeout"):        # gspread versiyasi qotirilmagan, eskisida bo'lmasligi mumkin
            gc.set_timeout(KUTISH)
        _ws = gc.open_by_key(SHEET_ID).worksheet("Logs")
        logging.info("Google Sheets ulandi!")
    except Exception as e:
        logging.error(f"Sheets ulanishida xato: {e}")


if _configured():
    _connect()
else:
    logging.warning("Sheets sozlanmagan (kalit yoki SHEET_ID yo'q).")

# --- YOZISH: ORQA FONDA, NAVBAT BILAN (2026-12-22) ---
# Jadval 290 ming qatordan oshgach bitta qator yozish ~6 soniya oladigan bo'ldi va bot shuncha vaqt
# odamga javob bermay turardi: /start dan keyingi birinchi xabar, «Yuklab olish», dars natijasi...
# Endi append_click faqat navbatga qo'yadi, jadvalga alohida vazifa yozadi - tartib bilan, yig'ilganini
# bittada. Asosiy yozuv baribir hp.db da (hpevents) - u darhol yoziladi.
TOPLASH = 1.0        # soniya: birinchi yozuvdan keyin shuncha kutib, yig'ilganini birga yozamiz
BIR_MARTA = 200      # bir so'rovda eng ko'pi
NAVBAT_MAX = 5000    # jadval uzoq ishlamasa xotira to'lmasin (eng eskilari tashlanadi - hp.db da bor)
URINISH = 3
_navbat = []
_yozuvchi = None     # navbatni bo'shatayotgan vazifa


async def append_click(user_id, nickname, username, payload, timestamp):
    """Yozuvni navbatga qo'yadi va darhol qaytadi."""
    global _yozuvchi
    if not _ws and not _configured():
        return
    _navbat.append([str(user_id), nickname, username, payload, timestamp])
    if len(_navbat) > NAVBAT_MAX:
        logging.error("Sheets navbati to'ldi, %d ta eski yozuv tashlandi", len(_navbat) - NAVBAT_MAX)
        del _navbat[:len(_navbat) - NAVBAT_MAX]
    if _yozuvchi is None or _yozuvchi.done():
        _yozuvchi = asyncio.create_task(_boshat())


async def _boshat(toplash=None):
    """Navbatni oxirigacha jadvalga yozadi."""
    global _last_try
    xato = 0
    while _navbat:
        await asyncio.sleep(TOPLASH if toplash is None else toplash)
        if not _ws and time.time() - _last_try > RETRY_SECONDS:
            _last_try = time.time()
            await hphovuz.ishga(hphovuz.SHEETS_YOZ, _connect)
        if not _ws:
            return                    # keyingi yozuvda yana urinadi, navbat saqlanib turadi
        qism = _navbat[:BIR_MARTA]
        del _navbat[:len(qism)]
        try:
            await hphovuz.ishga(hphovuz.SHEETS_YOZ, _ws.append_rows, qism, value_input_option="USER_ENTERED")
            xato = 0
        except Exception as e:
            xato += 1
            logging.error("Sheetsga yozishda xato (%d ta yozuv, %d-urinish): %s", len(qism), xato, e)
            if xato >= URINISH:
                return                # shu qism tashlandi (hp.db da bor); qolgani keyingi yozuv bilan ketadi
            _navbat[:0] = qism
            await asyncio.sleep(5 * xato)


async def yozib_bol(kutish=6):
    """Bot to'xtayotganda: navbatda qolganini yozib ulguramiz."""
    v = _yozuvchi
    if v is None or v.done():
        if not _navbat:
            return
        v = asyncio.ensure_future(_boshat(0))
    try:
        await asyncio.wait_for(asyncio.shield(v), kutish)
    except Exception as e:
        logging.warning("Sheets navbati yozib bo'linmadi (%d ta qoldi): %s", len(_navbat), type(e).__name__)


# --- KUZATUV PANELI UCHUN O'QISH ---
# Panel (dashboard) butun jadvalni bir marta oladi va hisoblashni o'zi bajaradi.
#
# 2026-12-10: jadval 289 ming qatorga (CSV 28 MB) yetgach, har 5 daqiqada
# get_all_values() bilan BUTUN jadvalni qayta olish (Google javobi + Python
# ro'yxati — yuzlab MB) bot konteynerini 384 MB chegarasidan oshirib, har
# ~10 daqiqada o'ldirardi (OOM, 13 kunda 260 dan ortiq qayta ishga tushish).
# Endi:
#   * kesh faqat DISKDA (CACHE_FILE) turadi, xotirada uning gzip nusxasi (~4 MB);
#   * har yangilashda jadvaldan faqat YANGI qatorlar olinadi (jadvalga faqat
#     qator qo'shiladi); keshdagi oxirgi qator jadvaldagisi bilan solishtiriladi —
#     farq qilsa (jadval qo'lda o'zgartirilgan) kesh qaytadan quriladi;
#   * qaytadan qurish ham bo'laklab (PAGE qatordan) — xotira kichik qoladi.
CACHE_SECONDS = 300
PAGE = 20000
# MUTLAQ yo'l va aynan /data: docker-compose faqat shu papkani hostga ulaydi
# (./data:/data). Nisbiy "data/..." konteynerning ICHIDAGI nusxaga yozilardi va
# konteyner qayta qurilganda yo'qolardi - hp.db ham shu sababdan /data/hp.db.
CACHE_FILE = os.getenv("SHEETS_CACHE", "/data/logs_cache.csv")
WIDTH = 7          # ustunlar: User ID, Nickname, Username, Payload, vaqt (UTC), vaqt (Toshkent), kun
_cache = {"at": 0.0, "gz": None, "n": None, "last": None}
# Davomli siqish holati: co - siqish oqimi, joy - faylning shu baytigacha siqilgan, uz - gz ning tugallanmagan (davom
# ettirsa bo'ladigan) qismi uzunligi. Shu tufayli yangilashda 40 MB emas, faqat yangi qatorlar siqiladi.
_siq = {"co": None, "joy": 0, "uz": 0}
_read_lock = asyncio.Lock()


def _harf(n):
    """1 -> A, 7 -> G, 27 -> AA."""
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _norm(row):
    row = ["" if v is None else str(v) for v in (row or [])][:WIDTH]
    return row + [""] * (WIDTH - len(row))


def _sana():
    """Kesh faylidagi qatorlar soni va oxirgi qator (faylni oqim bilan o'qiydi)."""
    import csv
    n, last = 0, None
    try:
        with open(CACHE_FILE, encoding="utf-8", newline="") as f:
            for r in csv.reader(f):
                n, last = n + 1, r
    except FileNotFoundError:
        return 0, None
    return n, last


def _gzip():
    """Kesh faylining gzip nusxasi (fayl bo'laklab o'qiladi). Oldingi nusxa bo'lsa faqat qo'shilgan baytlar siqiladi.
    Har safar BITTA oddiy gzip chiqadi: alohida gzip bo'laklarini ulab bo'lmaydi - Chrome faqat birinchisini ochadi."""
    import zlib
    if not os.path.exists(CACHE_FILE):
        return None
    eski, co = _cache["gz"], _siq["co"]
    hajm = os.path.getsize(CACHE_FILE)
    if eski is None or co is None or hajm < _siq["joy"]:
        eski, co, joy, uz = b"", zlib.compressobj(6, zlib.DEFLATED, 31), 0, 0
    elif hajm == _siq["joy"]:
        return eski                       # yangi qator yo'q
    else:
        joy, uz = _siq["joy"], _siq["uz"]
    _siq["co"] = None                     # o'rtada xato chiqsa keyingi safar noldan
    parts = [memoryview(eski)[:uz]]
    with open(CACHE_FILE, "rb") as f:
        f.seek(joy)
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            joy += len(b)
            parts.append(co.compress(b))
    parts.append(co.flush(zlib.Z_SYNC_FLUSH))
    uz = sum(len(p) for p in parts)
    parts.append(co.copy().flush())       # yakuni nusxadan: asosiy oqim keyin davom etadi
    gz = b"".join(parts)
    _siq.update(co=co, joy=joy, uz=uz)
    return gz


def _ol(a, b=None):
    """Jadvaldan a..b qatorlar (b=None - oxirigacha). Jadval chegarasidan oshsa - oxirigacha."""
    oxir = _harf(WIDTH)
    rng = "A%d:%s%s" % (a, oxir, "" if b is None else b)
    try:
        return list(_ws.get(rng))
    except Exception as e:
        if b is not None and "grid limits" in str(e):
            return list(_ws.get("A%d:%s" % (a, oxir)))
        raise


def _yoz(f, rows):
    import csv
    w = csv.writer(f)
    for r in rows:
        w.writerow(_norm(r))


def _qayta_qur():
    """Butun jadvalni bo'laklab yangi faylga yozadi. Qatorlar soni va oxirgisini qaytaradi."""
    tmp = CACHE_FILE + ".tmp"
    n, last, a = 0, None, 1
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        while True:
            rows = _ol(a, a + PAGE - 1)
            if rows:
                _yoz(f, rows)
                n += len(rows)
                last = _norm(rows[-1])
            if len(rows) < PAGE:
                break
            a += PAGE
    if n == 0:
        os.remove(tmp)
        raise RuntimeError("jadval bo'sh keldi")
    os.replace(tmp, CACHE_FILE)
    _siq["co"] = None                     # fayl boshqa - siqish noldan
    return n, last


def _sinxron():
    """Keshni jadval bilan tenglaydi (oqimda ishlaydi). Natija: (qatorlar, oxirgi, nima qilindi)."""
    n, last = _cache["n"], _cache["last"]
    if n is None:
        n, last = _sana()
    if n:
        tek = _ol(n, n)
        if tek and _norm(tek[0]) == _norm(last):
            qoshildi = 0
            a = n + 1
            with open(CACHE_FILE, "a", encoding="utf-8", newline="") as f:
                while True:
                    rows = _ol(a, a + PAGE - 1)
                    if rows:
                        _yoz(f, rows)
                        qoshildi += len(rows)
                        last = _norm(rows[-1])
                    if len(rows) < PAGE:
                        break
                    a += PAGE
            return n + qoshildi, last, "qo'shildi %d" % qoshildi
        logging.warning("Sheets keshi jadvalga mos emas (%d-qator) - qaytadan quriladi", n)
    n, last = _qayta_qur()
    return n, last, "qayta qurildi"


async def _refresh():
    """Keshni yangilaydi va gzip nusxasini qaytaradi. Xato bo'lsa eski nusxa qoladi."""
    global _ws
    async with _read_lock:
        if not _ws and _configured():
            await hphovuz.ishga(hphovuz.SHEETS_OQI, _connect)
        if _ws:
            try:
                n, last, nima = await hphovuz.ishga(hphovuz.SHEETS_OQI, _sinxron)
                _cache["n"], _cache["last"] = n, last
                _cache["gz"] = await hphovuz.ishga(hphovuz.SHEETS_OQI, _gzip)
                _cache["at"] = time.time()
                logging.info("Sheets keshi: %d qator (%s)", n, nima)
            except Exception as e:
                logging.error("Sheetsni o'qishda xato: %s", e)
                _ws = None   # ulanish uzilgan bo'lishi mumkin - keyingi safar qaytadan
            await hphovuz.ishga(hphovuz.SHEETS_OQI, hphovuz.xotirani_qaytar)
        if _cache["gz"] is None:
            _cache["gz"] = await hphovuz.ishga(hphovuz.SHEETS_OQI, _gzip)
        return _cache["gz"]


async def read_gz():
    """Panel uchun: Logs varag'ining CSV nusxasi gzip ko'rinishida (bytes) yoki None.
    Eskirgan bo'lsa eski nusxa DARHOL beriladi, yangisi fonda olinadi."""
    if _cache["gz"] is None:
        _cache["gz"] = await hphovuz.ishga(hphovuz.SHEETS_OQI, _gzip)
    if _cache["gz"] is None:
        return await _refresh()      # kesh fayli ham yo'q - kutishdan boshqa chora yo'q
    if time.time() - _cache["at"] > CACHE_SECONDS and not _read_lock.locked():
        asyncio.create_task(_refresh())
    return _cache["gz"]


async def read_csv():
    """CSV matni (faqat kamdan-kam ishlatiladi: pochta tarixini bir marta to'ldirish)."""
    await read_gz()
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None
