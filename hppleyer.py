# -*- coding: utf-8 -*-
"""Ilova ichidagi pleyer - film Telegram'dan server orqali OQIM bilan (egasi, 2026-10-17).

Maqsad: bitta film - ichida til (uz/ru/en), dublyaj (MY5 TV / ZO'R TV) va sifat
(Full HD / HD / SD) tugma bilan almashadi; odam 16 ta faylni yuklab olmaydi.
G'oya TelePlay ilovasidan olingan: fayllar Telegram'da qoladi (baza guruhida,
hpfilms.py jadvali), server ularni SAQLAMAYDI - Telegram'dan bo'lakma-bo'lak olib,
shu zahoti pleyerga uzatadi ("ko'prik").

NEGA ALOHIDA ULANISH: Bot API (aiogram) 20 MB dan katta faylni bermaydi. Shuning
uchun bot Telegram'ga ikkinchi marta - MTProto orqali (Telethon kutubxonasi) - O'SHA
bot tokeni bilan ulanadi. Buning uchun Telegram "ilova kaliti" kerak (api_id va
api_hash, my.telegram.org dan). Repolar ochiq - kalit kodga yozilmaydi: admin uni
botning shaxsiy chatida beradi va u /data/pleyer.json da turadi:

    /pleyer                         - holat (ulanish, rejim, trafik)
    /pleyer kalit 1234567 abcdef... - ilova kalitini saqlash (xabar darhol o'chiriladi)
    /pleyer sinov                   - pleyer FAQAT adminlarga (boshlang'ich holat)
    /pleyer ochiq                   - hammaga

Ilova uchun:
    POST /api/pleyer {film}         - shu filmning hamma nusxalari + imzoli kalit
    GET  /api/pleyer/v/<nusxa>?k=   - video oqimi (Range bilan; <video> sarlavha yubora olmaydi -
                                      imzo manzilda, faqat raqam/muddat/imzo, 6 soat)

TEZ BOSHLANISH (2026-12-22): fayllarning mundarijasi (moov, ~8 MB) fayl OXIRIDA. Film boshlanishidan oldin
pleyer uni to'liq olishi shart, Telegram'dan esa bu 20-40 soniya olardi - ko'p odam kutmay ketardi. Endi har nusxaning
boshi va mundarijasi serverda turadi (/data/pleyer_kesh, 52 nusxa ~0,5 GB), qolgani avvalgidek Telegram'dan.

TRAFIK: har tomosha serverdan o'tadi - kunlik hisob /data/pleyer_stat.json da (/pleyer ko'rsatadi).
"""

import asyncio
import copy
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import struct
import threading
import time

from aiohttp import web
from aiogram import types
from aiogram.filters import Command

import hpfilms
import hphovuz
import hpserial          # serial qismlari ham shu pleyerda (egasi, 2026-12-23)

STORE = "/data/pleyer.json"
STAT = "/data/pleyer_stat.json"
META = "/data/pleyer_meta.json"     # har nusxaning video turi (fayl ichidan bir marta o'qiladi)
KESH = "/data/pleyer_kesh"         # fayllarning boshi va mundarijasi (tez boshlanish uchun)
SESSION = "/data/pleyer"          # Telethon o'zi ".session" qo'shadi
KEY_TTL = 24 * 3600               # 6 soat edi: pleyerni ochiq qoldirib keyin qaytganda film to'xtab qolardi (2026-12-22)
REQ = 512 * 1024                  # Telegram'dan bir so'rovda olinadigan bo'lak (eng ko'pi 512 KB)
MSG_TTL = 20 * 60                 # xabar (fayl havolasi) shuncha vaqt eslab qolinadi
STAT_KUN = 30                     # statistika necha kun saqlanadi
YUK = 8                           # Telegram'dan BIR VAQTDA olinadigan bo'laklar (hamma tomoshabinga umumiy navbat). 2026-12-25:
                                  # chegara yo'q edi - serial kuni 100 dan ortiq so'rov birdan ketib, Telegram ulanishni har
                                  # 20 soniyada uzgan, yuklangani behuda ketib, HAMMA film qotgan
YOLLAR = 3                        # video uchun Telegram'ga nechta alohida ulanish (_Yol). 2026-12-26: hammasi bittasidan o'tardi, u
                                  # "yomon yo'l"ga tushib 0,6 MB/s ga tushgan (yangi ochilgani 3,3 berdi) - hamma film qotgan
YOL_OYNA = 8                      # ulanish tezligi shuncha band soniyada yoki
YOL_HAJM = 12 * 1024 * 1024       # shuncha hajmdan keyin baholanadi
DISK_BOLAK = 512 * 1024           # diskdagi nusxadan bir marta o'qiladigan bo'lak (kattaroq qilmang: har oqimda xotira oladi)
KUT_T = 25                        # soniya: bo'lak shuncha vaqtda kelmasa qayta so'raladi
MAX_TG = 20                       # Telegram'dan olayotgan oqimlar shundan oshsa yangi tomosha "band" (diskdagilar kirmaydi)
MAX_DISK = 110                    # to'liq saqlangan (diskdagi) nusxa uchun jami oqimlar chegarasi
TOLA = tuple(f + "_uz@hd" for f in ("hp1", "hp2", "hp3", "hp4", "hp5", "hp6", "hp7", "hp8", "fb1", "fb2", "fb3"))
                                  # serial qismlaridan (MP4) tashqari serverda TO'LIQ saqlanadigan nusxalar: eng ko'p
                                  # ko'riladigan o'zbekcha HD (jami ~10,4 GB). 2026-12-31: disk 40 GB bo'ldi
TOLA_SOAT = (2, 9)                # filmlar faqat shu soatlarda (Toshkent) olinadi - tomoshabinlar navbatini band qilmasin
TOLA_FILM_ZAXIRA = 6 * 1024 ** 3  # filmlar uchun: diskda shuncha joy yangi serial qismlariga qolsin
TOLA_QISM = 64 * 1024 * 1024      # to'liq saqlash shunday bo'laklarda: tayyor bo'lagi darrov ishlatiladi
TOLA_ZAXIRA = 1300 * 1024 * 1024  # (2026-12-26 gacha 2,5 GB edi - o'zbekcha Full HD sig'masdi) diskda kamida shuncha bo'sh joy qolsin

KESH_BOSH = 2 * 1024 * 1024       # har fayl boshidan shuncha saqlanadi
KESH_MOOV_MAX = 40 * 1024 * 1024  # bundan katta mundarija saqlanmaydi
ERKIN = 16 * 1024 * 1024          # oqimning shuncha qismi cheklovsiz, keyin tezlik film tezligidan SUR baravar -
SUR = 3.0                         # bir kishi oldindan ko'p yuklab, yangi kelganlarning navbatini band qilmasin
SUR_MIN = 400 * 1024              # (bayt/soniya) - davomiyligi noma'lum yoki kichik fayllar uchun eng past chegara
KOR_T = 100                       # soniya: shu vaqt ichida belgi bergan odam "hozir ko'ryapti" deb sanaladi

_cfg = {}
_data = {"api_id": 0, "api_hash": "", "ochiq": False}
_client = None
_client_lock = asyncio.Lock()
_client_err = ""                  # oxirgi ulanish xatosi (holatda ko'rsatiladi)
_peer = None
_msgs = {}                        # mid -> (xabar, vaqt)
_stat = {}                        # "2026-10-17" -> {"b": bayt, "n": tomosha, "u": [odamlar]}
_stat_dirty = False
_yuk = None                       # Semaphore(YUK): navbat bilan (kim oldin so'rasa) - bitta odam hammasini band qilmaydi
_tg_oqim = 0                      # shulardan hozir Telegram'dan olayotganlari
_ochiq_oqim = 0                   # hozir uzatilayotgan oqimlar soni
_korildi = set()                  # (kun, odam, nusxa) - jadvalga bir marta yoziladi
_ismlar = {}                      # odam -> Telegram ma'lumoti (pleyer ochilganda; jurnalga ismi bilan yozilsin)
_meta = {}                        # nusxa -> {"s": hajm, "c": video turi, "p": almashtiriladigan joy}
_meta_locks = {}
_korayotgan = {}                  # odam -> oxirgi belgi vaqti ("hozir N kishi ko'ryapti")


# --- SAQLASH ---

def load():
    global _data, _stat
    try:
        with open(STORE, encoding="utf-8") as f:
            d = json.load(f)
        for k, v in (("api_id", 0), ("api_hash", ""), ("ochiq", False)):
            d.setdefault(k, v)
        _data = d
    except FileNotFoundError:
        pass
    except Exception as e:
        logging.error("pleyer.json o'qilmadi: %s", e)
    try:
        with open(STAT, encoding="utf-8") as f:
            _stat = json.load(f)
    except Exception:
        _stat = {}
    try:
        with open(META, encoding="utf-8") as f:
            _meta.update(json.load(f))
    except Exception:
        pass


def _save():
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_data, f)
    os.replace(tmp, STORE)


def _stat_save():
    global _stat_dirty
    if not _stat_dirty:
        return
    for k in sorted(_stat)[:-STAT_KUN]:
        _stat.pop(k, None)
    tmp = STAT + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_stat, f)
        os.replace(tmp, STAT)
        _stat_dirty = False
    except Exception as e:
        logging.warning("pleyer_stat yozilmadi: %s", e)


def _kun(now=None):
    # Toshkent vaqti (UTC+5) - kun yarim tunda almashadi
    return time.strftime("%Y-%m-%d", time.gmtime((now or time.time()) + 5 * 3600))


def _stat_add(uid=None, nusxa=None, bayt=0):
    global _stat_dirty
    k = _stat.setdefault(_kun(), {"b": 0, "n": 0, "u": []})
    k["b"] += int(bayt)
    if nusxa is not None:
        k["n"] += 1
        if uid is not None and uid not in k["u"]:
            k["u"].append(uid)
    _stat_dirty = True


def _manba_add(nusxa, disk, tg):
    """Kunlik hisob: nusxa bo'yicha diskdan va Telegram'dan uzatilgan baytlar. Telegram'dan olish ancha qimmat (shifr ochish) -
    qaysi nusxani serverda to'liq saqlash foydali ekani shundan ko'rinadi."""
    global _stat_dirty
    if disk or tg:
        v = _stat.setdefault(_kun(), {"b": 0, "n": 0, "u": []}).setdefault("v", {}).setdefault(nusxa, [0, 0])
        v[0] += int(disk)
        v[1] += int(tg)
        _stat_dirty = True


def _korish_belgi(uid, daqiqa=0):
    """Odam hozir film ko'ryapti. daqiqa > 0 - kunlik haqiqiy tomosha hisobiga ham qo'shiladi."""
    global _stat_dirty
    _korayotgan[int(uid)] = time.time()
    if daqiqa:
        t = _stat.setdefault(_kun(), {"b": 0, "n": 0, "u": []}).setdefault("t", {})
        t[str(uid)] = round(t.get(str(uid), 0) + daqiqa, 1)
        _stat_dirty = True


def hozir(now=None):
    """Shu daqiqada film ko'rayotgan odamlar soni."""
    chegara = (now or time.time()) - KOR_T
    for u in [u for u, t in _korayotgan.items() if t < chegara]:
        _korayotgan.pop(u, None)
    return len(_korayotgan)


def ready():
    return bool(_data.get("api_id") and _data.get("api_hash"))


def allowed(uid):
    """Kim pleyerni ko'radi: rejim ochiq bo'lsa hamma, aks holda adminlar (sinov o'quvchisi ham)."""
    if _data.get("ochiq"):
        return True
    try:
        return abs(int(uid)) in _cfg.get("admin_ids", ())
    except Exception:
        return False


# --- IMZOLI KALIT ---

def _secret():
    return hashlib.sha256(b"hp-pleyer|" + (_cfg.get("token") or "").encode()).digest()


def make_key(user_id, now=None):
    exp = int((now or time.time()) + KEY_TTL)
    body = "%d.%d" % (int(user_id), exp)
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:24]
    return "%s.%s" % (body, sig)


def check_key(key, now=None):
    try:
        uid, exp, sig = str(key).split(".")
        body = "%s.%s" % (uid, exp)
        good = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:24]
        if not hmac.compare_digest(good, sig) or int(exp) < (now or time.time()):
            return None
        return int(uid)
    except Exception:
        return None


# --- NUSXALAR (hpfilms jadvalidan) ---

_NUSXA = re.compile(r"^([a-z]+\d+)_(uz|ru|en)(?:~([a-z0-9]+))?(?:@([a-z]+))?$")


_QISM = re.compile(r"^s\d{1,2}e\d{1,3}(?:_|$)")          # serial qismi


def _mime(name):
    n = (name or "").lower()
    if n.endswith(".mkv"):
        return "video/x-matroska"
    if n.endswith(".webm"):
        return "video/webm"
    return "video/mp4"


def nusxa(vkey):
    """Jadvaldagi bitta nusxa: {mid, size, mime} yoki None. Serial qismi: "s1e1_en@hd"."""
    if not hpfilms._data.get("group"):
        return None
    if _QISM.match(vkey or ""):
        it = hpserial.nusxa(vkey)
    elif _NUSXA.match(vkey or ""):
        it = hpfilms._data["map"].get(vkey)
    else:
        return None
    if not it or not it.get("mid"):
        return None
    return {"mid": int(it["mid"]), "size": int(it.get("size") or 0), "mime": _mime(it.get("name")),
            "dur": int(it.get("dur") or 0)}


def versions(film):
    """Filmning hamma nusxalari - pleyerdagi tugmalar uchun."""
    out = []
    for lang in hpfilms.LANGS:
        for dub in (hpfilms.DUBS if lang == "uz" and not _QISM.match(film) else (None,)):
            for q in hpfilms.QUALITIES:
                k = hpfilms._mkey(film, lang, q, dub)
                it = nusxa(k)
                if it:
                    v = {"v": k, "lang": lang, "dub": dub or "", "q": q,
                         "size": it["size"], "dur": it["dur"], "mime": it["mime"]}
                    if _tola(k, it):
                        v["disk"] = True      # serverda to'liq tayyor: tez keladi - ilova birinchi shuni ochadi (plPickQ)
                    m = _meta.get(k)
                    if m and m.get("s") == it["size"]:
                        v["codec"] = m.get("c", "")
                        v["p10"] = m.get("prof") == 110        # 10 bitli H.264 - Android brauzeri o'ynatmaydi
                    out.append(v)
    return out


# --- TELEGRAM BILAN IKKINCHI ULANISH (MTProto) ---

async def _get_client():
    """Telethon mijozi - birinchi kerak bo'lganda ulanadi. Kalit yo'q bo'lsa None."""
    global _client, _client_err, _peer
    if _client is not None and _client.is_connected():
        return _client
    if not ready():
        return None
    async with _client_lock:
        if _client is not None and _client.is_connected():
            return _client
        try:
            from telethon import TelegramClient
            c = TelegramClient(SESSION, int(_data["api_id"]), _data["api_hash"],
                               receive_updates=False,        # yangiliklarni aiogram oladi
                               device_model="HP pleyer", connection_retries=3)
            await c.start(bot_token=_cfg["token"])
            _client, _client_err, _peer = c, "", None
            logging.info("Pleyer: Telegram'ga ulandi")
            return c
        except Exception as e:
            _client_err = "%s: %s" % (type(e).__name__, str(e)[:160])
            logging.error("Pleyer: ulanmadi - %s", _client_err)
            return None


async def _reset_client():
    global _client, _peer
    c, _client, _peer = _client, None, None
    _yollar_yop()
    _msgs.clear()
    if c is not None:
        try:
            await c.disconnect()
        except Exception:
            pass


async def _message(c, mid, fresh=False):
    """Baza guruhidagi xabar (video fayli bilan). Bot guruh a'zosi - access_hash=0 yetadi."""
    global _peer
    hit = _msgs.get(mid)
    if hit and not fresh and time.time() - hit[1] < MSG_TTL:
        return hit[0]
    from telethon import functions, types as tt, utils
    if _peer is None:
        gid = int(hpfilms._data["group"])
        cid = -gid - 1000000000000 if gid < -1000000000000 else abs(gid)
        res = await c(functions.channels.GetChannelsRequest([tt.InputChannel(cid, 0)]))
        _peer = utils.get_input_peer(res.chats[0])
    msg = await c.get_messages(_peer, ids=mid)
    if msg is None or not msg.media or not getattr(msg.media, "document", None):
        return None
    _msgs[mid] = (msg, time.time())
    return msg


BLOK = 1024 * 1024                # bir vazifa oladigan bo'lak (2 ta so'rov)
PING_DAQ = 0.7                    # ilova 40 soniyada bir belgi beradi
PARALLEL = 4                      # bir vaqtda nechta bo'lak so'raladi (2026-10-17: ketma-ket ~0,5 MB/s edi)


def _par():
    """Bir oqim oldindan nechta bo'lak so'raydi: tomoshabin ko'p bo'lsa kamroq - hammaga teng tegsin."""
    n = _tg_oqim
    return PARALLEL if n <= 4 else 2 if n <= 10 else 1


# --- VIDEO UCHUN ALOHIDA ULANISHLAR ---

class _Yol:
    """Telegram'ga bitta ulanish: qancha band va qanchalik tez ekani o'lchab boriladi."""
    def __init__(self, s):
        self.s, self.tur, self.tez = s, 0, None         # ulanish; hozirgi so'rovlar; bayt/soniya (hali noma'lum - None)
        self.bayt, self.band, self.bosh = 0, 0.0, 0.0


_yollar, _yol_c, _yol_qulf, _yol_t = [], None, None, 0.0


async def _yol_och(c):
    """Botning o'sha kaliti bilan yana bitta ulanish (Telegram ilovalari ham fayl uchun shunday qiladi)."""
    from telethon import functions
    from telethon.network import MTProtoSender
    from telethon.tl.alltlobjects import LAYER
    dc = await c._get_dc(c.session.dc_id)
    s = MTProtoSender(c.session.auth_key, loggers=c._log)
    await s.connect(c._connection(dc.ip_address, dc.port, dc.id, loggers=c._log, proxy=c._proxy, local_addr=c._local_addr))
    salom = copy.copy(c._init_request)
    salom.query = functions.help.GetConfigRequest()
    await s.send(functions.InvokeWithLayerRequest(LAYER, salom))
    return s


async def _yol_yop(y):
    """Ro'yxatdan chiqqan ulanish: boshlangan so'rovlari tugagach yopiladi."""
    for _ in range(KUT_T):
        if y.tur <= 0:
            break
        await asyncio.sleep(1)
    try:
        await y.s.disconnect()
    except Exception:
        pass


def _yol_chiqar(y, sabab):
    if y in _yollar:
        _yollar.remove(y)
        logging.info("Pleyer: ulanish almashtirildi (%s)", sabab)
        asyncio.ensure_future(_yol_yop(y))


def _yollar_yop():
    global _yol_c
    _yol_c = None
    for y in list(_yollar):
        _yol_chiqar(y, "qayta ulanish")


async def _yol_ol(c):
    """Eng tez javob beradigan ulanish. Ochib bo'lmasa None (asosiy ulanishdan olinadi)."""
    global _yol_qulf, _yol_c, _yol_t
    if _yol_qulf is None:
        _yol_qulf = asyncio.Lock()
    if _yol_c is not c or len(_yollar) < YOLLAR:
        async with _yol_qulf:
            if _yol_c is not c:
                _yollar_yop()
                _yol_c = c
            if len(_yollar) < YOLLAR and time.time() - _yol_t > 5:       # ochilmasa har so'rovda urinmaymiz
                try:
                    while len(_yollar) < YOLLAR:
                        _yollar.append(_Yol(await asyncio.wait_for(_yol_och(c), 10)))
                except Exception as e:
                    _yol_t = time.time()
                    logging.warning("Pleyer: yangi ulanish ochilmadi: %s: %s", type(e).__name__, e)
    return min(_yollar, key=lambda y: (y.tur + 1) / (y.tez or 1500000), default=None)


def _yol_baho(y):
    """Oyna tugagach: ulanish boshqalaridan ancha sekin (yoki umuman o'lik) bo'lsa - yangisiga almashadi."""
    if (y.band < YOL_OYNA and y.bayt < YOL_HAJM) or y.band <= 0:
        return
    y.tez, y.bayt, y.band = y.bayt / y.band, 0, 0.0
    eng = max(x.tez or 0 for x in _yollar + [y])
    for x in list(_yollar):             # hammasi: sekini kam so'raladi, o'zi qayta baholanguncha uzoq turib qolardi
        if x.tez and x.tez < max(eng * 0.4, 200 * 1024):
            _yol_chiqar(x, "sekin: %d KB/s, eng tezi %d" % (x.tez / 1024, eng / 1024))


async def _yol_sorov(y, req):
    if not y.tur:
        y.bosh = time.monotonic()
    y.tur += 1
    try:
        r = await y.s.send(req)
        y.bayt += len(getattr(r, "bytes", b""))
        return r
    finally:
        y.tur -= 1
        hozirgi = time.monotonic()
        y.band += hozirgi - y.bosh
        y.bosh = hozirgi
        _yol_baho(y)


async def _yoldan(c, doc, off, n):
    """[off, off+n) alohida ulanishdan. None - bu fayl uchun bo'lmaydi (boshqa markazda, notekis joy), avvalgi yo'l ishlatiladi."""
    if off % REQ or not getattr(c, "session", None) or getattr(doc, "dc_id", None) != c.session.dc_id:
        return None
    from telethon import errors, functions, types as tt
    joy = tt.InputDocumentFileLocation(doc.id, doc.access_hash, doc.file_reference, "")
    out, sabr = bytearray(), 1
    while len(out) < n:
        y = await _yol_ol(c)
        if y is None:
            return None
        try:
            r = await _yol_sorov(y, functions.upload.GetFileRequest(joy, offset=off + len(out), limit=REQ))
        except errors.FloodWaitError as e:
            if not sabr or e.seconds > 15:
                raise
            sabr = 0
            await asyncio.sleep(e.seconds)
            continue
        except (ConnectionError, OSError) as e:
            _yol_chiqar(y, type(e).__name__)
            raise
        if not hasattr(r, "bytes"):
            return None
        out += r.bytes
        if len(r.bytes) < REQ:
            break
    return bytes(out[:n])


async def _blok_ol(c, item, off, n, fresh):
    msg = await _message(c, item["mid"], fresh=fresh)
    if msg is None:
        raise LookupError("xabar topilmadi")
    data = await _yoldan(c, msg.media.document, off, n)
    if data is not None:
        return data
    out = bytearray()
    it = c.iter_download(msg.media.document, offset=off, request_size=REQ,
                         limit=(n + REQ - 1) // REQ, file_size=item["size"] or None)
    try:
        async for ch in it:
            out += ch
            if len(out) >= n:
                break
        return bytes(out[:n])
    finally:
        try:
            await it.close()            # boshqa markazdan olingan ulanish qaytariladi
        except Exception:
            pass


async def _blok(c, item, off, n):
    """Fayldan [off, off+n) - bitta mustaqil yuklash. Bir vaqtda hamma tomoshabinga ko'pi bilan YUK tasi ketadi."""
    global _yuk
    if _yuk is None:
        _yuk = asyncio.Semaphore(YUK)
    async with _yuk:
        try:
            return await asyncio.wait_for(_blok_ol(c, item, off, n, False), KUT_T)
        except LookupError:
            raise
        except Exception as e:          # fayl havolasi eskirgan yoki ulanish uzilgan bo'lishi mumkin
            logging.warning("Pleyer: bo'lak olinmadi (%s: %s), qayta urinish", type(e).__name__, e)
        return await asyncio.wait_for(_blok_ol(c, item, off, n, True), KUT_T)


async def _chunks(item, start, end, par=None):
    """Fayl baytlari [start, end] oralig'ida, tartib bilan. Bo'laklar PARALLEL tarzda oldindan so'raladi."""
    c = await _get_client()
    if c is None:
        raise RuntimeError("ulanish yo'q")
    # Birinchi bo'lak kichik (512 KB) va parallel so'rovlar asta ko'payadi (1, 2, 3, 4): birinchi baytlar tez keladi,
    # tomoshabin darhol yopib ketsa behuda yuklangan qism kam bo'ladi (ilgari har so'rovda ~4 MB isrof edi).
    joylar, o = [], start - start % REQ
    while o <= end:
        n = REQ if not joylar else BLOK - o % BLOK
        joylar.append((o, min(n, item["size"] - o)))
        o += n
    navbat = []
    try:
        for i, (off, uz) in enumerate(joylar):
            while len(navbat) < min(par or _par(), i + 1) and len(navbat) + i < len(joylar):
                navbat.append(asyncio.ensure_future(_blok(c, item, *joylar[i + len(navbat)])))
            data = await navbat.pop(0)
            a = max(start, off) - off
            b = min(end, off + uz - 1) - off + 1
            if a < b:
                yield data[a:b]
    finally:
        for t in navbat:
            t.cancel()


# --- TEZ BOSHLANISH: FAYL BOSHI VA MUNDARIJASI SERVERDA ---

def _kesh_nomi(vkey, item, off, n):
    return os.path.join(KESH, "%s.%d.%d.%d" % (re.sub(r"[^a-z0-9_]", "-", vkey), item["size"], off, n))


def _kesh_qismlar(vkey, item):
    """Diskda tayyor turgan qismlar: [(boshi, uzunligi, fayl)]. Fayl almashgan bo'lsa (hajmi boshqa) - eskisi olinmaydi."""
    m = _meta.get(vkey) or {}
    if m.get("s") != item["size"]:
        return []
    return [(off, n, _kesh_nomi(vkey, item, off, n)) for off, n in m.get("k", ())]


class _Fayl:
    """Diskdagi bitta qism: oqim davomida bir marta ochiladi (ilgari har 256 KB uchun ochilib-yopilardi).
    oqi va yop VIDEO oqimlarida ishlaydi; qulf - tomoshabin o'qish paytida yopib ketsa fayl o'qish tugagach yopilsin."""

    def __init__(self, yol):
        self.yol, self.fd, self.yopiq, self.qulf = yol, None, False, threading.Lock()

    def oqi(self, joy, n):
        with self.qulf:
            if self.yopiq:
                return b""
            if self.fd is None:
                self.fd = os.open(self.yol, os.O_RDONLY)
            return os.pread(self.fd, n, joy)

    def yop(self):
        with self.qulf:
            self.yopiq = True
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None


def _fayl_yop(fayl):
    """Kutmasdan yopadi: asosiy sikl diskni kutib qolmasin."""
    if fayl is not None:
        try:
            hphovuz.VIDEO.submit(fayl.yop)
        except RuntimeError:                 # bot to'xtayapti
            fayl.yop()


async def _oqim(vkey, item, start, end, manba=None):
    """[start, end] baytlari: saqlangan qismlar diskdan, qolgani Telegram'dan - tartib bilan.
    manba - [diskdan, Telegram'dan] uzatilgan baytlar shu ro'yxatga qo'shib boriladi."""
    global _tg_oqim
    manba = manba if manba is not None else [0, 0]
    qismlar = _kesh_qismlar(vkey, item)
    pos = start
    fayl = None                              # hozir o'qilayotgan disk qismi
    try:
        while pos <= end:
            q = next((q for q in qismlar if q[0] <= pos < q[0] + q[1]), None)
            if q:
                n = min(end + 1, q[0] + q[1], pos + DISK_BOLAK) - pos
                if fayl is None or fayl.yol != q[2]:
                    _fayl_yop(fayl)
                    fayl = _Fayl(q[2])
                try:
                    data = await hphovuz.ishga(hphovuz.VIDEO, fayl.oqi, pos - q[0], n)
                except OSError:
                    data = b""
                if len(data) == n:
                    yield data
                    pos += n
                    manba[0] += n
                    continue
                qismlar.remove(q)              # fayl yo'q yoki chala - Telegram'dan olamiz
                continue
            keyingi = min([q[0] for q in qismlar if q[0] > pos] + [end + 1])
            gen = _chunks(item, pos, min(end, keyingi - 1))
            _tg_oqim += 1
            try:
                async for ch in gen:
                    yield ch
                    pos += len(ch)
                    manba[1] += len(ch)
                    if pos % TOLA_QISM < BLOK and pos <= end:       # tomosha paytida diskka yangi bo'lak tushgan bo'lishi mumkin
                        yangi = [x for x in _kesh_qismlar(vkey, item) if x not in qismlar]
                        if yangi:
                            qismlar += yangi
                            if any(x[0] <= pos < x[0] + x[1] for x in yangi):
                                break
            finally:
                _tg_oqim -= 1
                await gen.aclose()
            if any(x[0] <= pos < x[0] + x[1] for x in qismlar):
                continue
            if pos < min(end + 1, keyingi):
                raise EOFError("Telegram kam bayt berdi")
    finally:
        _fayl_yop(fayl)


def _tola(vkey, item):
    """Nusxa boshidan oxirigacha diskda bormi."""
    pos = 0
    for off, n, _ in sorted(_kesh_qismlar(vkey, item)):
        if off > pos:
            return False
        pos = max(pos, off + n)
    return 0 < item["size"] <= pos


def _tun():
    """Hozir tinch soatmi (Toshkent)."""
    return TOLA_SOAT[0] <= time.gmtime(time.time() + 5 * 3600).tm_hour < TOLA_SOAT[1]


async def _tola_yasa(vkey, item, zaxira=None):
    """Butun faylni bo'lak-bo'lak diskka oladi (boshi va mundarijasi _kesh_yasa'da). Uzilsa keyingi safar davom etadi."""
    await _kesh_yasa(vkey, item)
    m = _meta.get(vkey) or {}
    if m.get("s") != item["size"] or not m.get("k"):
        return False
    pos = 0
    while pos < item["size"]:
        bor = max([q[0] + q[1] for q in _kesh_qismlar(vkey, item) if q[0] <= pos < q[0] + q[1]], default=0)
        if bor:
            pos = bor
            continue
        n = min(pos - pos % TOLA_QISM + TOLA_QISM, item["size"]) - pos
        if shutil.disk_usage(KESH).free < (TOLA_ZAXIRA if zaxira is None else zaxira) + n:
            logging.warning("Pleyer: diskda joy kam, %s to'liq saqlanmadi", vkey)
            return False
        yol, soni = _kesh_nomi(vkey, item, pos, n), 0
        gen = _chunks(item, pos, pos + n - 1, 3)
        try:
            with open(yol + ".tmp", "wb") as f:
                async for ch in gen:
                    await hphovuz.ishga(hphovuz.VIDEO, f.write, ch)
                    soni += len(ch)
        finally:
            await gen.aclose()
        if soni != n or _meta.get(vkey) is not m or m.get("s") != item["size"]:
            os.remove(yol + ".tmp")          # chala yoki fayl shu orada almashgan
            return False
        os.replace(yol + ".tmp", yol)
        m["k"].insert(-1, [pos, n])          # oxirgisi doim mundarija bo'lib qoladi (tayyorla)
        _meta_save()
    return True


async def _tola_fon():
    """Serial qismlari (MP4) va TOLA navbat bilan to'liq saqlanadi; yangi qism tushsa o'zi qo'shiladi."""
    await asyncio.sleep(15)
    while True:
        for vkey in [v["v"] for f in hpserial.qismlar() for v in versions(f)] + list(TOLA):
            film = vkey in TOLA
            if film and not _tun():
                continue
            it = nusxa(vkey)
            if not ready() or not it or not it["size"] or it["mime"] != "video/mp4" or _tola(vkey, it):
                continue
            try:
                if await _tola_yasa(vkey, it, TOLA_FILM_ZAXIRA if film else None):
                    logging.info("Pleyer: %s to'liq saqlandi", vkey)
            except Exception as e:
                logging.warning("Pleyer: %s to'liq saqlanmadi: %s: %s", vkey, type(e).__name__, e)
        await asyncio.sleep(120)


async def _kesh_yasa(vkey, item):
    """Bitta nusxaning boshi va mundarijasini diskka oladi. True - yangi yozildi."""
    m = await meta(vkey, item)
    if m.get("s") != item["size"] or "k" in m and all(os.path.exists(q[2]) for q in _kesh_qismlar(vkey, item)):
        return False
    joy = await _moov_joyi(item)
    if not joy:
        return False
    kerak = [(0, min(KESH_BOSH, item["size"]))]
    if joy[1] <= KESH_MOOV_MAX:
        kerak.append((joy[0], min(joy[1], item["size"] - joy[0])))
    os.makedirs(KESH, exist_ok=True)
    for off, n in kerak:
        yol = _kesh_nomi(vkey, item, off, n)
        if os.path.exists(yol) and os.path.getsize(yol) == n:
            continue
        data = await _read(item, off, n)
        if len(data) != n:
            return False
        with open(yol + ".tmp", "wb") as f:
            f.write(data)
        os.replace(yol + ".tmp", yol)
    m["k"] = [list(q) for q in kerak]
    _meta_save()
    # Shu nusxaning eski (almashgan) fayllari
    yangi = {os.path.basename(_kesh_nomi(vkey, item, off, n)) for off, n in kerak}
    nom = os.path.basename(_kesh_nomi(vkey, item, 0, 0)).split(".")[0] + "."
    for f in os.listdir(KESH):
        if f.startswith(nom) and f not in yangi:
            os.remove(os.path.join(KESH, f))
    return True


async def _kesh_hammasi():
    """Hamma nusxalar navbat bilan, bittadan (server interneti kichik). Tayyorlari o'tkaziladi."""
    import catalog
    soni = 0
    for film in hpserial.qismlar() + list(catalog.FILMS):
        for v in versions(film):
            it = nusxa(v["v"])
            if not it or not it["size"]:
                continue
            try:
                if await asyncio.wait_for(_kesh_yasa(v["v"], it), 180):
                    soni += 1
                    await asyncio.sleep(2)
            except Exception as e:
                logging.warning("Pleyer: %s boshi saqlanmadi: %s: %s", v["v"], type(e).__name__, e)
    if soni:
        logging.info("Pleyer: %d ta nusxaning boshi va mundarijasi saqlandi", soni)


def _ovozlar(yol):
    """Mundarijadagi hamma yo'laklarning turi (video, ovoz, matn): {"avc1", "mp4a", "ec-3", ...}."""
    with open(yol, "rb") as f:
        d = f.read()
    out, i = set(), d.find(b"stsd")
    while i >= 0:
        if i + 20 <= len(d):
            out.add(d[i + 16:i + 20].decode("latin-1"))
        i = d.find(b"stsd", i + 4)
    return out


async def tayyorla(vkey):
    """Yangi tashlangan fayl: boshi va mundarijasi saqlanadi; ilovada (brauzerda) ochilishiga xalal beradigan
    narsalar ro'yxati qaytadi - admin tilida. Hammasi joyida bo'lsa bo'sh."""
    it = nusxa(vkey)
    if not it or not ready():
        return []
    if it["mime"] != "video/mp4":
        return ["fayl MKV turida — ko'p telefonda ochilmaydi. MP4 qilib tashlash kerak"]
    await asyncio.wait_for(_kesh_yasa(vkey, it), 300)
    m = _meta.get(vkey) or {}
    qismlar = _kesh_qismlar(vkey, it)
    if not m.get("c") or not qismlar:
        return ["fayl ichi o'qilmadi — MP4 emasga o'xshaydi"]
    out = []
    if m["c"] in ("hev1", "hvc1") or m.get("prof") == 110:
        out.append("video turi (%s) Windows va ayrim Android'larda ochilmaydi. H.264 bo'lsa hammada ochiladi"
                   % ("H.265" if m["c"] != "avc1" else "10 bit"))
    if qismlar[-1][0] > 0:
        turlar = await hphovuz.ishga(hphovuz.VIDEO, _ovozlar, qismlar[-1][2])
        if turlar & {"ac-3", "ec-3", "dtsc", "dtse", "mlpa", "ac-4"} and "mp4a" not in turlar:
            out.append("ovoz turi (Dolby) ko'p telefonda eshitilmaydi. Ovozi AAC bo'lishi kerak")
    return out


# --- RANGE ---

_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def parse_range(header, size):
    """'bytes=a-b' -> (start, end) yoki None (butun fayl). Noto'g'ri bo'lsa ValueError."""
    if not header:
        return None
    m = _RANGE.match(header.strip())
    if not m or (not m.group(1) and not m.group(2)):
        raise ValueError(header)
    if m.group(1):
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else size - 1
    else:
        start = max(0, size - int(m.group(2)))
        end = size - 1
    end = min(end, size - 1)
    if start > end or start >= size:
        raise ValueError(header)
    return start, end


# --- MP4 ICHI: APPLE UCHUN HEVC BELGISI (2026-10-17) ---
# Egasining o'zbekcha HD/SD fayllari HEVC, lekin "hev1" belgisi bilan. Safari (iPhone, Mac Telegram)
# "hev1" ni o'ynatmaydi, xuddi shu fayl "hvc1" belgisi bilan o'ynaydi (WebKit'da sinab ko'rildi;
# fayldagi hvcC da VPS/SPS/PPS bor). `ffmpeg -c copy -tag:v hvc1` ham AYNAN shu 4 baytni almashtiradi.
# Shuning uchun server fayl ichidagi video turini bir marta o'qiydi (yuqori qutilar -> moov -> stsd)
# va uzatishda o'sha 4 baytni "hvc1" ga almashtiradi. Hajm o'zgarmaydi, Telegram'dagi fayl o'zgarmaydi.
# 10 bitli H.264 (profil 110) ni almashtirib bo'lmaydi - u faqat belgilanadi (p10).

MOOV_OQ = 256 * 1024              # moov boshidan shuncha o'qiladi (stsd shu yerda turadi)
_VIDEO = (b"avc1", b"avc3", b"hev1", b"hvc1", b"av01", b"vp09", b"mp4v")


async def _read(item, off, n):
    end = min(item["size"] - 1, off + n - 1)
    if off > end:
        return b""
    buf = bytearray()
    gen = _chunks(item, off, end)
    try:
        async for ch in gen:
            buf += ch
    finally:
        await gen.aclose()
    return bytes(buf)


def _stsd(d, base):
    """moov bo'lagidan video namunasi turi; hev1 bo'lsa uning fayldagi mutlaq joyi."""
    out = {"c": "", "p": None}
    i = 0
    while True:
        t = d.find(b"stsd", i)
        if t < 4 or t + 20 > len(d):
            return out
        typ = d[t + 16:t + 20]          # stsd: tur(4) + versiya(4) + soni(4) + yozuv o'lchami(4) + yozuv turi
        if typ in _VIDEO:
            out["c"] = typ.decode()
            if typ == b"hev1":
                out["p"] = base + t + 16
            elif typ in (b"avc1", b"avc3"):
                a = d.find(b"avcC", t, t + 600)
                if 0 < a and a + 6 <= len(d):
                    out["prof"] = d[a + 5]       # avcC: versiya, keyin profil (100 High, 110 High 10)
            return out
        i = t + 4


async def _taxlil(item):
    joy = await _moov_joyi(item)
    if not joy:
        return {"c": "", "p": None}
    return _stsd(await _read(item, joy[0], min(joy[1], MOOV_OQ)), joy[0])


async def _moov_joyi(item):
    """Mundarijaning (moov) fayldagi joyi va hajmi yoki None."""
    size = item["size"]
    off, buf_off, buf = 0, 0, b""
    for _ in range(16):                 # yuqori qutilar: ftyp, free, mdat, moov...
        if off + 8 > size:
            break
        if not (buf_off <= off and off + 16 <= buf_off + len(buf)):
            buf_off, buf = off, await _read(item, off, 65536)
        h = buf[off - buf_off:off - buf_off + 16]
        bsize, typ = struct.unpack(">I4s", h[:8])
        if bsize == 1:
            bsize = struct.unpack(">Q", h[8:16])[0]
        elif bsize == 0:
            bsize = size - off
        if typ == b"moov":
            return off, bsize
        if bsize < 8:
            break
        off += bsize
    return None


def _meta_save():
    tmp = META + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_meta, f)
        os.replace(tmp, META)
    except Exception as e:
        logging.warning("pleyer_meta yozilmadi: %s", e)


async def meta(vkey, item):
    """Nusxaning video turi - bir marta o'qiladi va eslab qolinadi (fayl almashsa - hajmidan bilinadi)."""
    m = _meta.get(vkey)
    if m and m.get("s") == item["size"]:
        return m
    lock = _meta_locks.setdefault(vkey, asyncio.Lock())
    async with lock:
        m = _meta.get(vkey)
        if m and m.get("s") == item["size"]:
            return m
        try:
            m = await asyncio.wait_for(_taxlil(item), 40)
        except Exception as e:
            logging.warning("Pleyer: %s ichi o'qilmadi: %s", vkey, e)
            return {"c": "", "p": None}            # eslab qolinmaydi - keyingi safar yana urinadi
        m["s"] = item["size"]
        _meta[vkey] = m
        _meta_save()
        logging.info("Pleyer: %s - %s%s", vkey, m.get("c") or "?", " (hvc1 ga almashtiriladi)" if m.get("p") else "")
        return m


def _yamoq(chunk, pos, p):
    """chunk fayldagi pos dan boshlanadi; p..p+3 baytlarni "hvc1" ga almashtiradi (qisman bo'lsa ham)."""
    if p is None or pos >= p + 4 or p >= pos + len(chunk):
        return chunk
    b = bytearray(chunk)
    for k in range(4):
        j = p + k - pos
        if 0 <= j < len(b):
            b[j] = b"hvc1"[k]
    return bytes(b)


async def _meta_hammasi():
    """Bot ishga tushganda hamma nusxalarning video turi oldindan aniqlanadi (eslab qolinganlari o'tkaziladi) -
    ilova birinchi ochilishdayoq qaysi nusxa qurilmada o'ynashini biladi."""
    await asyncio.sleep(30)
    if not ready() or not hpfilms._data.get("group"):
        return
    import catalog
    soni = 0
    for film in hpserial.qismlar() + list(catalog.FILMS):
        for v in versions(film):
            if "codec" in v:
                continue
            it = nusxa(v["v"])
            if it:
                await meta(v["v"], it)
                soni += 1
                await asyncio.sleep(1)
    if soni:
        logging.info("Pleyer: %d ta nusxaning video turi aniqlandi", soni)
    await _kesh_hammasi()


async def _meta_fon(vs):
    for v in vs:
        it = nusxa(v["v"])
        if it and "codec" not in v:
            await meta(v["v"], it)


# --- ILOVA UCHUN ---

async def api_info(request):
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
    if not allowed(uid):
        return cors(web.json_response({"ok": False, "error": "yopiq"}))
    if len(_ismlar) > 3000:
        _ismlar.clear()
    _ismlar[uid] = {k: user.get(k) for k in ("id", "first_name", "last_name", "username")}
    # Ilova har 40 soniyada: "ko'ryapman" (oyn: 1) yoki shunchaki sonini so'raydi. Yengil javob, bazasiz.
    if body.get("ping"):
        if body.get("oyn"):
            _korish_belgi(uid, PING_DAQ)
        out = {"ok": True, "kor": hozir()}
        if body.get("v") and body.get("n") and not _osha(str(body["v"])[:40], body["n"]):
            out["almashdi"] = True          # fayl yangisiga almashgan - ilova o'sha joydan qayta ochadi
        return cors(web.json_response(out))
    film = str(body.get("film") or "")[:12]
    if _QISM.match(film) and not hpserial.korinadi(uid):
        return cors(web.json_response({"ok": False, "error": "yopiq"}))
    if not ready():
        return cors(web.json_response({"ok": True, "ready": False, "versions": []}))
    # Bot filmni faqat kanalga a'zolarga beradi - pleyerda ham shu qoida (None - Telegram javob bermadi: o'tkazamiz)
    if abs(uid) not in _cfg.get("admin_ids", ()) and _cfg.get("is_subscribed"):
        try:
            if await _cfg["is_subscribed"](_cfg["tg_chat_id"](uid)) is False:
                return cors(web.json_response({"ok": False, "error": "not_subscribed"}))
        except Exception as e:
            logging.warning("Pleyer: a'zolik tekshirilmadi: %s", e)
    vs = versions(film)
    diskda = any(v.get("disk") for v in vs)
    if _ochiq_oqim >= MAX_DISK or (not diskda and _tg_oqim >= MAX_TG):
        # Nusxalar ro'yxati baribir boradi: shu yerda ko'rib bo'lmasa ham, filmni Telegram'ga olsa bo'ladi
        logging.warning("Pleyer: band (%d oqim, %d Telegram'dan)", _ochiq_oqim, _tg_oqim)
        return cors(web.json_response({"ok": False, "error": "band", "versions": vs, "kor": hozir()}))
    if any("codec" not in v for v in vs):
        asyncio.get_event_loop().create_task(_meta_fon(vs))     # birinchi tomoshagacha tayyor tursin
    return cors(web.json_response({
        "ok": True, "ready": True, "versions": vs, "key": make_key(uid), "kor": hozir(),
        "base": _cfg.get("public_base", "") + "/api/pleyer/v/",
    }))


def _osha(vkey, n):
    """Ilova ochgan fayl (hajmi n) hozir ham o'shami. Qism qayta yuklansa kaliti bir xil, fayli boshqa bo'ladi."""
    it = nusxa(vkey)
    return bool(it) and str(it["size"]) == str(n)


async def api_video(request):
    global _ochiq_oqim
    base = {"Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Range",
            "Access-Control-Expose-Headers": "Accept-Ranges, Content-Range, Content-Length"}
    if request.method == "OPTIONS":
        return web.Response(status=204, headers=base)
    uid = check_key(request.query.get("k", ""))
    if uid is None or not allowed(uid):
        return web.Response(status=403, text="key", headers=base)
    vkey = request.match_info.get("v", "")
    item = nusxa(vkey)
    if not item or not item["size"] or (_QISM.match(vkey) and not hpserial.korinadi(uid)):
        return web.Response(status=404, text="nusxa", headers=base)
    size = item["size"]
    if request.query.get("n") and not _osha(vkey, request.query["n"]):
        return web.Response(status=410, text="almashdi", headers=base)
    try:
        rng = parse_range(request.headers.get("Range"), size)
    except ValueError:
        return web.Response(status=416, headers=dict(base, **{"Content-Range": "bytes */%d" % size}))

    head = dict(base, **{
        "Content-Type": item["mime"],
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=3600",
        "X-Accel-Buffering": "no",          # nginx oqimni o'zida to'plamasin
    })
    if request.method == "HEAD":
        return web.Response(status=200, headers=dict(head, **{"Content-Length": str(size)}))

    start, end = rng if rng else (0, size - 1)
    patch = (await meta(vkey, item)).get("p")
    # Tomosha boshlandi: fayl boshidan katta bo'lak so'ralganda (Safari avval 2 baytni sinaydi)
    if start == 0 and end - start > 1024:
        _stat_add(uid, vkey)
        belgi = (_kun(), uid, vkey)
        if belgi not in _korildi and _cfg.get("log"):
            _korildi.add(belgi)
            if len(_korildi) > 5000:
                _korildi.clear()
            asyncio.get_event_loop().create_task(_jurnal(uid, vkey))

    resp = web.StreamResponse(status=206 if rng else 200, headers=head)
    if rng:
        resp.headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
    resp.content_length = end - start + 1
    await resp.prepare(request)
    _ochiq_oqim += 1
    yuborildi = 0
    tezlik = max(SUR_MIN, SUR * size / item["dur"]) if item.get("dur") else 0
    t0 = None
    manba = [0, 0]                     # diskdan, Telegram'dan
    gen = _oqim(vkey, item, start, end, manba)
    try:
        async for chunk in gen:
            await resp.write(_yamoq(chunk, start + yuborildi, patch))
            yuborildi += len(chunk)
            if yuborildi > ERKIN:
                _korish_belgi(uid)
                if tezlik:
                    t0 = t0 or time.time() - (yuborildi - ERKIN) / tezlik
                    kut = (yuborildi - ERKIN) / tezlik - (time.time() - t0)
                    if kut > 0.05:
                        await asyncio.sleep(min(kut, 5))
        await resp.write_eof()
    except (ConnectionResetError, asyncio.CancelledError):
        pass                       # tomoshabin o'tkazib yubordi yoki yopdi - odatiy hol
    except Exception as e:
        logging.warning("Pleyer: %s oqimi uzildi (%d bayt): %s", vkey, yuborildi, e)
    finally:
        _ochiq_oqim -= 1
        _stat_add(bayt=yuborildi)
        try:
            await gen.aclose()          # Telegram'dan olishni darhol to'xtatadi
        except Exception:
            pass
        _manba_add(vkey, *manba)
    return resp


async def _jurnal(uid, vkey):
    """Foydalanuvchilar jadvaliga: «pleyer_hp1_uz@hd» (kuniga bir marta har nusxa uchun)."""
    try:
        await _cfg["log"](_ismlar.get(uid) or {"id": uid}, "pleyer_" + vkey)
    except Exception as e:
        logging.warning("Pleyer: jurnalga yozilmadi: %s", e)


# --- ADMIN ---

def _gb(b):
    return "%.2f GB" % (b / 1024 ** 3)


def _manba_text(kunlar=7):
    """Oxirgi kunlarda video qayerdan berilgani: jami va Telegram'dan eng ko'p olingan nusxalar."""
    jami = {}
    for k in sorted(_stat)[-kunlar:]:
        for nom, (d, t) in (_stat[k].get("v") or {}).items():
            j = jami.setdefault(nom, [0, 0])
            j[0] += d
            j[1] += t
    if not jami:
        return ""
    kop = sorted((x for x in jami.items() if x[1][1]), key=lambda x: -x[1][1])[:8]
    return "\n\nQayerdan berildi (oxirgi %d kun): diskdan %s, Telegram'dan %s%s" % (
        kunlar, _gb(sum(d for d, _ in jami.values())), _gb(sum(t for _, t in jami.values())),
        "".join("\n• %s — Telegram'dan %s" % (nom, _gb(t)) for nom, (_, t) in kop))


def holat_text():
    if not ready():
        ulanish = "ilova kaliti YO'Q — /pleyer kalit <api_id> <api_hash>"
    elif _client is not None and _client.is_connected():
        ulanish = "ulangan ✅"
    else:
        ulanish = "kalit bor, hali ulanmagan" + (" (xato: %s)" % _client_err if _client_err else "")
    rejim = "OCHIQ (hamma ko'radi)" if _data.get("ochiq") else "SINOV (faqat adminlar)"
    qator = []
    for k in sorted(_stat)[-7:][::-1]:
        s = _stat[k]
        t = s.get("t") or {}
        qator.append("%s: %s, ochgan %d kishi%s" % (
            k, _gb(s.get("b", 0)), len(s.get("u", [])),
            ", 5+ daqiqa ko'rgan %d, 1+ soat %d" % (sum(x >= 5 for x in t.values()), sum(x >= 60 for x in t.values())) if t else ""))
    jami = sum(s.get("b", 0) for s in _stat.values())
    return ("🎬 Pleyer (ilova ichida ko'rish)\nUlanish: %s\nRejim: %s\nHozir ko'ryapti: %d kishi (%d ta oqim, chegara %d)\n\n"
            "Trafik (oxirgi 7 kun):\n%s\nJami %d kunda: %s" % (
                ulanish, rejim, hozir(), _tg_oqim, MAX_TG, "\n".join(qator) or "—", len(_stat), _gb(jami))) + _manba_text()


async def on_pleyer_command(message: types.Message):
    u = message.from_user
    if not u or u.id not in _cfg.get("admin_ids", ()) or message.chat.type != "private":
        return
    bolak = (message.text or "").split()
    sub = bolak[1].lower() if len(bolak) > 1 else ""
    if sub == "kalit":
        try:
            await message.delete()            # kalit chatda qolmasin
        except Exception:
            pass
        if len(bolak) != 4 or not bolak[2].isdigit() or not re.match(r"^[0-9a-f]{32}$", bolak[3].lower()):
            await message.answer("Yozilishi: /pleyer kalit <api_id> <api_hash>\n"
                                 "api_id — raqam, api_hash — 32 belgili qator (my.telegram.org).")
            return
        _data["api_id"], _data["api_hash"] = int(bolak[2]), bolak[3].lower()
        _save()
        await _reset_client()
        c = await _get_client()
        await message.answer(("Kalit saqlandi va Telegram'ga ulandi ✅" if c else
                              "Kalit saqlandi, lekin ulanmadi ❌\n%s" % _client_err) + "\n\n" + holat_text())
        return
    if sub in ("ochiq", "sinov"):
        _data["ochiq"] = sub == "ochiq"
        _save()
    await message.answer(holat_text() + "\n\nBuyruqlar: /pleyer kalit <api_id> <api_hash>  |  "
                                        "/pleyer sinov  |  /pleyer ochiq")


async def _stat_kuzatuvchi():
    while True:
        await asyncio.sleep(60)
        _stat_save()


# --- ULASH ---

def register(dp, bot, app, cfg):
    """cfg: admin_ids, token, verify_init_data, cors, public_base, is_subscribed, tg_chat_id, log.
    hpfilms DAN KEYIN ulanadi."""
    _cfg.update(cfg)
    _cfg["bot"] = bot
    load()
    dp.message.register(on_pleyer_command, Command("pleyer"))
    app.router.add_route("*", "/api/pleyer", api_info)
    app.router.add_route("*", "/api/pleyer/v/{v}", api_video)
    asyncio.get_event_loop().create_task(_stat_kuzatuvchi())
    asyncio.get_event_loop().create_task(_meta_hammasi())
    asyncio.get_event_loop().create_task(_tola_fon())
    logging.info("Pleyer: kalit %s, rejim %s", "bor" if ready() else "yo'q",
                 "ochiq" if _data.get("ochiq") else "sinov")
