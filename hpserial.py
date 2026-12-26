# -*- coding: utf-8 -*-
"""Serial (HBO, 2026-12-25) - qismlar yopiq GURUHDAN, filmlar kabi (hpfilms).

Maqsad (egasi, 2026-10-03): qism chiqqanda faylni baza guruhiga tashlashning o'zi
yetarli bo'lsin - kod o'zgartirish va joylash kerak emas. Shuning uchun qismlar
ro'yxati catalog.py da EMAS, shu yerda: bot qaysi video qaysi qism ekanini o'zi
aniqlaydi va ilovaga `/api/serial` orqali beradi.

Guruhda HAR TIL uchun alohida mavzu. Sozlash (bir marta, admin):
    o'zbekcha qismlar mavzusida:  /serial uz
    ruscha:                       /serial ru
    inglizcha:                    /serial en
Shundan keyin mavzuga tashlangan har video o'zi taniladi. Fasl va qism raqami
video NOMIDAN yoki IZOHIDAN olinadi:
    "S01E03", "s1e3", "1x03", "1-fasl 3-qism", "Сезон 1 серия 3",
    "Season 1 Episode 3"; fasl yozilmasa ("3-qism", "E03") - 1-fasl.
Tanilmasa - adminning shaxsiy chatiga yoziladi, qo'lda bog'lash buyrug'i bilan.

Adminning bot bilan shaxsiy chatida:
    /serial               - holat (qaysi qismlar bor, rejim)
    /serial sinov         - qismlarni FAQAT adminlar ko'radi (boshlang'ich holat)
    /serial ochiq         - hammaga ochiladi
    /qism s1e3_uz 1234    - 1-fasl 3-qism o'zbekchasi guruhdagi 1234-xabar
    /qism s1e3_uz -       - bog'lanishni olib tashlash

Qism RASMI: shu mavzuga rasm tashlanadi, izohiga qism raqami yoziladi ("1-fasl 3-qism").
Rasm hamma til uchun bitta; /data/serial/s1e3.jpg, ilovaga /api/serial/cover/s1e3.jpg.
Rasmi yo'q qismda ilova umumiy serial rasmini ko'rsatadi.

Yangi qism haqida xabar (boyo'g'li pochtasi + bot): o'zi KETMAYDI. Rejim "ochiq"
bo'lsa, admin qism bog'langani haqidagi xabar (yoki /serial javobi) ostidagi tugmani
bosadi - noto'g'ri fayl tashlansa hammaga xabar ketib qolmasin. Tugma hali xabar
berilmagan HAMMA qismni bitta xabarga yig'adi (premyerada birdan ikki qism chiqadi,
2026-12-25), faqat 10:00-21:00 da ishlaydi va serial sahifasini ochadi.

ILOVADA KO'RISH (egasi, 2026-12-23): qismlar ham filmlar kabi pleyerda ochiladi (hppleyer). Bitta qismning bir nechta
sifati bo'lishi mumkin (Full HD, HD, SD - nomidan yoki balandligidan, hpfilms.quality_of): "v" ichida turadi, chatga
yaxshisi ketadi. Fayl brauzer o'ynata olmaydigan turda bo'lsa bot adminga aytadi (_tayyorla).
"""

import asyncio
import json
import logging
import os
import re
import time

from aiohttp import web
from aiogram import F, types
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import SendVideo
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

import emoji

import hpfilms          # video ajratish (_video, _item) - bir xil usul
import hpmusic          # _tg: sekinlash va tarmoq uzilishiga chidamli so'rov

COVER_DIR = "/data/serial"     # qism rasmlari: s1e3.jpg (til farq qilmaydi)
STORE = "/data/serial.json"    # MUTLAQ yo'l: faqat /data konteynerdan tashqarida yashaydi
LANGS = ("uz", "ru", "en")
SEND_GAP = 4                   # bir odam qism so'rashi orasidagi soniya

_cfg = {}
# topics: {mavzu raqami: til}; eps: {"s1e3_uz": video}; elon: e'lon qilingan kalitlar ("s1e3_uz")
_data = {"group": None, "topics": {}, "eps": {}, "ochiq": False, "elon": []}
_oxirgi = {}                   # uid -> oxirgi yuborish vaqti


# --- SAQLASH ---

def load():
    global _data
    try:
        with open(STORE, encoding="utf-8") as f:
            d = json.load(f)
        for k, v in (("group", None), ("topics", {}), ("eps", {}), ("ochiq", False), ("elon", [])):
            d.setdefault(k, v)
        _data = d
    except FileNotFoundError:
        pass
    except Exception as e:
        logging.error("serial.json o'qilmadi: %s", e)


def _save():
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_data, f, ensure_ascii=False)
    os.replace(tmp, STORE)


# --- NOMDAN FASL VA QISM ---

_SE = [
    re.compile(r"\bs(\d{1,2})\s*[._ -]?\s*e(\d{1,3})\b"),                       # S01E03, s1.e3
    re.compile(r"\b(\d{1,2})x(\d{1,3})\b"),                                     # 1x03
    re.compile(r"(\d{1,2})\s*[-.]?\s*(?:fasl|mavsum|sezon|фасл|мавсум)\w*\W+(\d{1,3})\s*[-.]?\s*(?:qism|қисм)"),
    re.compile(r"(?:сезон|season)\s*(\d{1,2})\W+(?:серия|эпизод|episode|ep)\s*(\d{1,3})"),
    re.compile(r"(\d{1,2})\s*[-.]?\s*сезон\w*\W+(\d{1,3})\s*[-.]?\s*(?:серия|эпизод)"),
]
_E = [
    re.compile(r"(\d{1,3})\s*[-.]?\s*(?:qism|қисм)"),                            # 3-qism
    re.compile(r"(\d{1,3})\s*[-.]?\s*(?:серия|эпизод)"),                        # 3 серия
    re.compile(r"(?:серия|эпизод|episode|qism)\s*(\d{1,3})"),                   # серия 3, Episode 3
    re.compile(r"\be(?:p)?\s*[._ -]?(\d{1,3})\b"),                              # E03, ep 3
]


# "Garri Potter 1-2 480p" - fasl-qism (egasi shunday nomlaydi, 2026-12-26). Boshqa hech bir ko'rinish topilmasa.
_CHIZIQ = re.compile(r"(?<![\d.-])([1-9]\d?)\s?-\s?([1-9]\d?)(?![\d.-])")
_TESKARI = re.compile(r"(\d{1,3})\s*[-.]?\s*(?:qism|қисм|серия|эпизод)\w*\W+(\d{1,2})\s*[-.]?\s*"
                      r"(?:fasl|mavsum|sezon|фасл|мавсум|сезон)")


def ep_of(text):
    """Matndan (fasl, qism) yoki None. Fasl yozilmagan bo'lsa - 1. Qism oldin yozilsa ham ("3-qism 2-fasl")."""
    n = (text or "").lower().replace("’", "'").replace("_", " ")
    n = re.sub(r"\b(19|20)\d\d\b|\b\d{3,4}p\b|\b[hx]\.?26[45]\b", " ", n)       # yil, sifat, kodek
    for rx in _SE:
        m = rx.search(n)
        if m:
            s, e = int(m.group(1)), int(m.group(2))
            if 1 <= s <= 20 and 1 <= e <= 99:
                return s, e
    m = _TESKARI.search(n)
    if m and 1 <= int(m.group(2)) <= 20 and 1 <= int(m.group(1)) <= 99:
        return int(m.group(2)), int(m.group(1))
    for rx in _E:
        m = rx.search(n)
        if m and 1 <= int(m.group(1)) <= 99:
            return 1, int(m.group(1))
    m = _CHIZIQ.search(n)
    if m and int(m.group(1)) <= 20:
        return int(m.group(1)), int(m.group(2))
    return None


RASM_SONI, RASM_V = 8, 2
DUBLYAJ = {"uz": "AlfaPlay"}       # serial ovozi kimniki: ilovada va Telegram kartasida (egasi, 2026-12-26)
_KEY = re.compile(r"^s(\d{1,2})e(\d{1,3})_(uz|ru|en)$")


def key(s, e, lang):
    return "s%de%d_%s" % (s, e, lang)


def parse_key(k):
    m = _KEY.match((k or "").lower())
    return (int(m.group(1)), int(m.group(2)), m.group(3)) if m else None


def source(s, e, lang, q=None):
    """(chat_id, message_id) - qism qayerdan nusxalanadi. q - so'ralgan sifat (yo'q bo'lsa asosiysi). Yo'q bo'lsa None."""
    it = _data["eps"].get(key(s, e, lang))
    if it and _data.get("group"):
        return _data["group"], int(((it.get("v") or {}).get(q) or it)["mid"])
    return None


def rasm_url(s, e, lang):
    """Qismning nomi yozilgan rasmi (ilova saytida img/serial/s1e1_uz.jpg; tools/serialgen.py): Telegram'dagi
    video muqovasi va xabar rasmi (egasi, 2026-12-23). Rasm yangilansa RASM_V ni oshiring - Telegram eskisini eslab qoladi."""
    asos = (_cfg["webapp_url"](lang) if _cfg.get("webapp_url") else "").split("?")[0]
    if s != 1 or not 1 <= e <= RASM_SONI or lang not in LANGS or not asos.startswith("https://"):
        return None
    return "%s/img/serial/s1e%d_%s.jpg?v=%d" % (asos.rstrip("/"), e, lang, RASM_V)


def _video_fid(s, e, lang, q=None):
    """Guruhga VIDEO bo'lib tashlangan faylning Telegram kaliti (hujjat bo'lib tashlanganida yo'q)."""
    it = _data["eps"].get(key(s, e, lang)) or {}
    return ((it.get("v") or {}).get(q) or it).get("fid")


# --- ILOVADAGI PLEYER UCHUN (hppleyer) ---

_VKEY = re.compile(r"^(s\d{1,2}e\d{1,3}_(?:uz|ru|en))(?:@(hd|sd))?$")


def nusxa(vkey):
    """"s1e1_en" (Full HD) yoki "s1e1_en@hd" -> guruhdagi video yoki None. Hajmi noma'lum (qo'lda bog'langan) - pleyerga yaramaydi."""
    m = _VKEY.match(vkey or "")
    it = _data["eps"].get(m.group(1)) if m else None
    # Pleyer fayllarni filmlar guruhidan oladi - serial ham o'sha guruhda
    if not it or not _data.get("group") or _data["group"] != hpfilms._data.get("group"):
        return None
    q = m.group(2) or "fhd"
    v = (it.get("v") or {hpfilms.quality_of(it): it}).get(q)
    return v if v and v.get("size") else None


def qismlar():
    """Pleyer uchun nomlar: ["s1e1", ...]."""
    return sorted({k.rsplit("_", 1)[0] for k in _data["eps"]})


def korinadi(uid):
    return bool(_data.get("ochiq")) or _is_admin_id(abs(int(uid)))


# --- ILOVA UCHUN RO'YXAT ---

def _is_admin_id(uid):
    return uid is not None and int(uid) in _cfg.get("admin_ids", ())


def public_list(uid=None):
    """Ilovaga beriladigan ro'yxat. Sinov rejimida faqat admin ko'radi."""
    if not _data.get("ochiq") and not _is_admin_id(uid):
        return []
    out = []
    for k, it in _data["eps"].items():
        p = parse_key(k)
        if not p:
            continue
        out.append({"s": p[0], "e": p[1], "lang": p[2], "dur": int(it.get("dur") or 0),
                    "at": int(it.get("at") or 0), "dub": DUBLYAJ.get(p[2], "")})
    out.sort(key=lambda x: (x["s"], x["e"], x["lang"]))
    return out


def cover_path(s, e):
    return os.path.join(COVER_DIR, "s%de%d.jpg" % (s, e))


def covers():
    """{"s1e3": versiya} - rasmi bor qismlar (versiya = fayl vaqti, keshni yangilash uchun)."""
    out = {}
    try:
        for f in os.listdir(COVER_DIR):
            m = re.match(r"^(s\d{1,2}e\d{1,3})\.jpg$", f)
            if m:
                out[m.group(1)] = int(os.path.getmtime(os.path.join(COVER_DIR, f)))
    except FileNotFoundError:
        pass
    return out


def table_text():
    if not _data["eps"]:
        qism = "Hali bitta ham qism yo'q."
    else:
        qator = {}
        for k in _data["eps"]:
            p = parse_key(k)
            if p:
                qator.setdefault((p[0], p[1]), []).append(p[2])
        qism = "\n".join("%d-fasl %d-qism: %s" % (s, e, " ".join(sorted(t)))
                         for (s, e), t in sorted(qator.items()))
    mavzu = ", ".join(sorted(_data["topics"].values())) or "yo'q"
    rejim = "OCHIQ (hamma ko'radi)" if _data.get("ochiq") else "SINOV (faqat adminlar ko'radi)"
    rasm = ", ".join(sorted(covers())) or "yo'q"
    return "📺 Serial\nRejim: %s\nMavzular: %s\nRasmi bor qismlar: %s\n\n%s" % (rejim, mavzu, rasm, qism)


# --- ADMIN ---

async def _tell(text, markup=None):
    bot = _cfg["bot"]
    for uid in sorted(_cfg.get("admin_ids", ())):
        try:
            await hpmusic._tg(bot.send_message, uid, text[:4000], disable_notification=True,
                              reply_markup=markup)
            return
        except Exception:
            continue


def _is_admin(message):
    u = message.from_user
    if u and u.id in _cfg.get("admin_ids", ()):
        return True
    return bool(message.sender_chat and message.sender_chat.id == message.chat.id)


_4K = re.compile(r"2160\s*p|\b4k\b|\buhd\b", re.I)


def _katta(it):
    """4K nusxa: ilovada og'irlik qiladi, Full HD bo'lsa kerak emas."""
    return int(it.get("h") or 0) > 1500 or bool(_4K.search("%s\n%s" % (it.get("name") or "", it.get("cap") or "")))


def _place(it, s, e, lang, how):
    """Qismni jadvalga qo'yadi. Qo'lda bog'langan avtomatik bilan almashtirilmaydi.
    Yangi (ilgari bo'lmagan) qism bo'lsa True. Boshqa sifatdagi nusxasi - yoniga qo'shiladi."""
    k = key(s, e, lang)
    old = _data["eps"].get(k)
    if old and old.get("by") == "qolda" and how != "qolda":
        return False
    yangi = old is None
    # Xabar berilmagan qismning fayli almashsa (masalan sinov videosi o'rniga haqiqiysi) - chiqqan kuni shu payt
    eski_at = (old or {}).get("at") if k in _data["elon"] else None
    v = {}
    if old and how != "qolda":
        v = dict(old.get("v") or {hpfilms.quality_of(old): {x: old[x] for x in old if x not in ("by", "at", "v")}})
        # Uzunligi boshqa fayl - bu o'sha qismning boshqa sifati emas (xato fayl yoki sinov videosi edi): eskilari ketadi
        if it.get("dur") and any(abs(x["dur"] - it["dur"]) > 120 for x in v.values() if x.get("dur")):
            v = {}
    q = "fhd" if _katta(it) else hpfilms.quality_of(it)
    if not (_katta(it) and q in v and not _katta(v[q])):       # Full HD turganda 4K olinmaydi
        v[q] = dict(it)
    asosiy = next(v[x] for x in hpfilms.QUALITIES if x in v)
    _data["eps"][k] = dict(asosiy, by=how, at=eski_at or int(time.time()), v=v)
    return yangi


def _sifatlar(k):
    return ", ".join(hpfilms.Q_LABEL[q] for q in hpfilms.QUALITIES if q in (_data["eps"].get(k, {}).get("v") or {}))


async def _tayyorla(k):
    """Yangi fayl: boshi serverga olinadi (film tez boshlansin) va turi tekshiriladi - muammo bo'lsa adminga aytiladi."""
    if not _cfg.get("tayyorla"):
        return
    try:
        v = _data["eps"].get(k, {}).get("v") or {}
        muammo = []
        for q in hpfilms.QUALITIES:
            if q in v:
                for m in await _cfg["tayyorla"](k + ("" if q == "fhd" else "@" + q)) or ():
                    muammo.append("%s: %s" % (hpfilms.Q_LABEL[q], m))
        katta = v.get("fhd") and "hd" not in v and "sd" not in v and v["fhd"].get("dur") and \
            v["fhd"]["size"] / v["fhd"]["dur"] > 350 * 1024
        if katta:
            muammo.append("fayl katta — ko'p odam birdan ko'rsa sekinlashadi. HD (720p) nusxasini ham shu mavzuga tashlang")
        if muammo:
            p = parse_key(k)
            await _tell("⚠️ %d-fasl %d-qism (%s), ilovada ko'rish:\n— %s\n\nTelegram'ga yuklab olish ishlaydi."
                        % (p[0], p[1], p[2], "\n— ".join(muammo)))
    except Exception as err:
        logging.error("Serial qismi tayyorlanmadi (%s): %s", k, err)


def kutayotgan():
    """Hali odamlarga xabar berilmagan qismlar: {til: [(fasl, qism), ...]}."""
    out = {}
    for k in _data["eps"]:
        p = parse_key(k)
        if p and k not in _data["elon"]:
            out.setdefault(p[2], []).append((p[0], p[1]))
    return {t: sorted(out[t]) for t in LANGS if t in out}


def _kutish_matni(kut):
    return "; ".join("%s: %s" % (t, ", ".join("%d-fasl %d-qism" % x for x in q)) for t, q in kut.items())


def _elon_tugma():
    """Xabar berilmagan qism bo'lsa tugma, bo'lmasa None (sinov rejimida ham None)."""
    if not _data.get("ochiq") or not kutayotgan():
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="📣 Hammaga xabar berish", callback_data="srl_elon:")]])


async def on_serial_command(message: types.Message):
    if not _is_admin(message):
        return
    bolak = (message.text or "").split()
    if message.chat.type == "private":
        if len(bolak) > 1 and bolak[1].lower() in ("ochiq", "sinov"):
            _data["ochiq"] = bolak[1].lower() == "ochiq"
            _save()
        tugma, kut = _elon_tugma(), kutayotgan()
        await message.answer(table_text() + "\n\nMavzu qo'shish: guruhdagi serial mavzusida /serial uz "
                             "(yoki ru, en).\nRejim: /serial ochiq  |  /serial sinov" +
                             ("\n\nHali xabar berilmagan: " + _kutish_matni(kut) if tugma else ""),
                             reply_markup=tugma)
        return
    if message.chat.type != "supergroup":
        return
    lang = next((b.lower() for b in bolak[1:] if b.lower() in LANGS), None)
    try:
        await message.delete()             # guruhda buyruq izi qolmasin
    except Exception:
        pass
    if not lang:
        await _tell("Mavzu tilini ham yozing: /serial uz (yoki ru, en).")
        return
    thread = message.message_thread_id if message.is_topic_message else None
    _data["group"] = message.chat.id
    _data["topics"][str(thread)] = lang
    _save()
    await _tell("📺 Serial mavzusi eslab qolindi: %s.\nEndi shu mavzuga tashlangan video o'zi taniladi. "
                "Nomida yoki izohida qism raqami bo'lsin: S01E03 yoki «1-fasl 3-qism».\n"
                "Hozir rejim: %s." % (lang, "ochiq" if _data.get("ochiq") else "sinov (faqat adminlar ko'radi)"))


async def on_qism_command(message: types.Message):
    """Shaxsiy chatda: /qism s1e3_uz 1234  yoki  /qism s1e3_uz -"""
    if not _is_admin(message) or message.chat.type != "private":
        return
    bolak = (message.text or "").split()
    p = parse_key(bolak[1]) if len(bolak) > 1 else None
    if not p or len(bolak) < 3:
        await message.answer("Yozilishi: /qism s1e3_uz 1234 (guruhdagi xabar raqami) yoki /qism s1e3_uz -")
        return
    k = key(*p)
    if bolak[2] == "-":
        _data["eps"].pop(k, None)
        _save()
        await message.answer("Olib tashlandi: %s\n\n%s" % (k, table_text()))
        return
    if not bolak[2].isdigit():
        await message.answer("Xabar raqami son bo'lishi kerak.")
        return
    it = await _guruhdan(message, int(bolak[2]))
    # Fayl ma'lumoti olinsa - xuddi guruhga tashlangandek: boshqa sifatlari yoniga qo'shiladi, pleyerda ham ochiladi
    _place(it or {"mid": int(bolak[2]), "name": "", "cap": "", "size": 0, "dur": 0}, p[0], p[1], p[2], "nom" if it else "qolda")
    _save()
    if it and _cfg.get("tayyorla"):
        asyncio.create_task(_tayyorla(k))
    await message.answer("Bog'landi: %s ← %s-xabar\n%s\n\n%s" % (
        k, bolak[2], "Sifati: %s" % _sifatlar(k) if it else "⚠️ Fayl ma'lumoti olinmadi: yuklab olsa bo'ladi, pleyerda ochilmaydi.", table_text()))


async def _guruhdan(message, mid):
    """Guruhdagi video ma'lumoti (nomi, hajmi, sifati, kaliti). Bot eski xabarni o'qiy olmaydi - so'ragan adminga
    ovozsiz uzatib, o'sha zahoti o'chiradi. Video bo'lmasa yoki o'tmasa None."""
    try:
        m = await _cfg["bot"].forward_message(message.chat.id, _data["group"], mid, disable_notification=True)
    except Exception as e:
        logging.warning("Serial: %s-xabar o'qilmadi: %s", mid, e)
        return None
    try:
        await _cfg["bot"].delete_message(message.chat.id, m.message_id)
    except Exception:
        pass
    v = hpfilms._video(m)
    if v is None:
        return None
    it = hpfilms._item(mid, m, v)
    if m.video and getattr(v, "file_id", None):
        it["fid"] = v.file_id
    return it


def _in_serial_topic(message):
    if not _data.get("group") or message.chat.id != _data["group"]:
        return False
    return hpfilms._topic_of(message) in _data["topics"]


def _in_serial_photo(message):
    return _in_serial_topic(message) and _photo(message) is not None


def _nusxa_nomi(q):
    return {"fhd": "Full HD (1080p)", "hd": "HD (720p)", "sd": "SD (480p)"}[q]


def _hajm(it):
    """Telegram ko'rsatadigan hajm bilan bir xil (1 MB = 1024 KB)."""
    return "%d MB" % round((it.get("size") or 0) / 1048576) if it.get("size") else "hajmi noma'lum"


def qabul_matni(s, e, lang, it, yangi=False):
    """Adminga: aynan QAYSI fayl keldi va shu qismda hozir qaysi nusxalar turibdi (egasi, 2026-12-26:
    uch sifat ketma-ket tashlanganda xabarlar bir xil ko'rinardi, to'g'ri bog'langanini ajratib bo'lmasdi)."""
    v = _data["eps"].get(key(s, e, lang), {}).get("v") or {}
    q = next((x for x in v if v[x].get("mid") == it["mid"]), None)
    daq = int(round((it.get("dur") or 0) / 60))
    out = ["📺 %d-fasl %d-qism · %s%s" % (s, e, KARTA[lang]["tilnom"], " · yangi qism" if yangi else ""),
           "✅ %s qabul qilindi" % _nusxa_nomi(q) if q else "⚠️ Bu fayl olinmadi, avvalgisi qoldi",
           "Fayl: %s" % (it.get("name") or it.get("cap", "")[:60] or "nomsiz"),
           _hajm(it) + (" · %d daqiqa" % daq if daq else "")]
    if v:
        out += ["", "Hozir ilovada:"]
        out += ["%s %s · %s · %s-xabar" % ("👉" if x == q else "—", _nusxa_nomi(x), _hajm(v[x]), v[x].get("mid"))
                for x in hpfilms.QUALITIES if x in v]
    return "\n".join(out)


async def on_group_video(message: types.Message):
    """Serial mavzusiga video tashlandi - qism o'zi taniladi."""
    v = hpfilms._video(message)
    if v is None:
        return
    it = hpfilms._item(message.message_id, message, v)
    it["h"] = int(getattr(v, "height", 0) or 0)       # sifat yozuvi uchun
    if message.video and getattr(v, "file_id", None):
        it["fid"] = v.file_id                         # muqova bilan yuborish uchun (_video_fid)
    lang = _data["topics"].get(hpfilms._topic_of(message))
    se = ep_of("%s\n%s" % (it["name"], it["cap"]))
    if not se or not lang:
        await _tell("📺 Video tanilmadi: %d-xabar (%s)\nQo'lda: /qism s1e1_%s %d"
                    % (it["mid"], it["name"] or it["cap"][:60] or "nomsiz", lang or "uz", it["mid"]))
        return
    yangi = _place(it, se[0], se[1], lang, "nom")
    _save()
    k = key(se[0], se[1], lang)
    matn = qabul_matni(se[0], se[1], lang, it, yangi)
    if _cfg.get("tayyorla"):
        asyncio.create_task(_tayyorla(k))
    if not _data.get("ochiq"):
        await _tell(matn + "\n\nRejim: sinov — ilovada faqat adminlar ko'radi. Ochish: /serial ochiq")
    elif k not in _data["elon"]:
        await _tell(matn + "\n\nShu tildagi hamma qismni tashlab bo'lgach tugmani bosing - "
                    "bitta xabarda aytiladi, xabar faqat shu tildagilarga boradi.\nHali xabar berilmagan: " + _kutish_matni(kutayotgan()), _elon_tugma())
    else:
        await _tell(matn)


def _photo(m):
    """Xabardagi rasm (yoki rasm hujjat) file_id si - bo'lmasa None."""
    if getattr(m, "photo", None):
        return max(m.photo, key=lambda x: (x.width or 0) * (x.height or 0)).file_id
    doc = getattr(m, "document", None)
    if doc and (doc.mime_type or "").startswith("image/"):
        return doc.file_id
    return None


async def on_group_photo(message: types.Message):
    """Serial mavzusiga RASM tashlandi, izohida qism raqami bor - o'sha qismning rasmi bo'ladi.
    Rasm hamma til uchun bitta (qaysi til mavzusiga tashlansa ham)."""
    fid = _photo(message)
    if not fid:
        return
    se = ep_of(message.caption or "")
    if not se:
        await _tell("🖼 Rasm tanilmadi (%d-xabar): izohiga qism raqamini yozing, masalan «1-fasl 3-qism»."
                    % message.message_id)
        return
    try:
        os.makedirs(COVER_DIR, exist_ok=True)
        tmp = cover_path(*se) + ".tmp"
        await _cfg["bot"].download(fid, destination=tmp)
        os.replace(tmp, cover_path(*se))
    except Exception as e:
        logging.error("Serial rasmi saqlanmadi (%s): %s", se, e)
        await _tell("⚠️ %d-fasl %d-qism rasmi saqlanmadi: %s" % (se[0], se[1], e))
        return
    await _tell("🖼 %d-fasl %d-qism rasmi saqlandi." % se)


async def api_cover(request):
    m = re.match(r"^s(\d{1,2})e(\d{1,3})$", request.match_info.get("key", ""))
    path = cover_path(int(m.group(1)), int(m.group(2))) if m else None
    if not path or not os.path.isfile(path):
        return _cfg["cors"](web.Response(status=404))
    return _cfg["cors"](web.FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable"}))


# --- YANGI QISM E'LONI (boyo'g'li pochtasi + bot) ---

SOAT_BOSH, SOAT_OXIR = 10, 21      # xabar faqat shu oraliqda ketadi (Toshkent)
ELON = {
    "uz": {"bir": "Yangi qism chiqdi: %d-fasl, %d-qism", "kop": "Yangi qismlar chiqdi: %d-fasl, %s-qismlar", "va": " va ",
           "matn": "Garri Potter seriali — kutubxonada sizni kutmoqda."},
    "ru": {"bir": "Вышла новая серия: сезон %d, серия %d", "kop": "Вышли новые серии: сезон %d, серии %s", "va": " и ",
           "matn": "Сериал «Гарри Поттер» — ждёт вас в библиотеке."},
    "en": {"bir": "New episode is out: Season %d, Episode %d", "kop": "New episodes are out: Season %d, Episodes %s", "va": " and ",
           "matn": "The Harry Potter series is waiting in the library."},
}


def elon_matni(lang, qismlar):
    """(sarlavha, matn): bitta yoki bir nechta qism haqida bitta xabar."""
    m, fasl = ELON[lang], qismlar[-1][0]
    n = [str(e) for s, e in qismlar if s == fasl]           # fasllar aralash bo'lsa - eng yangisi
    if len(n) == 1:
        return m["bir"] % (fasl, int(n[0])), m["matn"]
    return m["kop"] % (fasl, ", ".join(n[:-1]) + m["va"] + n[-1]), m["matn"]


def _soat():
    return time.gmtime(time.time() + 5 * 3600).tm_hour      # Toshkent


async def on_elon(call: types.CallbackQuery):
    if not _is_admin_id(call.from_user.id):
        await call.answer()
        return
    if not _data.get("ochiq"):
        await call.answer("Rejim sinov — xabar yuborilmadi. Avval /serial ochiq", show_alert=True)
        return
    kut = kutayotgan()
    if not kut:
        await call.answer("Hamma qismlar haqida allaqachon xabar berilgan.", show_alert=True)
        return
    if not SOAT_BOSH <= _soat() < SOAT_OXIR:
        await call.answer("Hozir kech. Xabar 10:00 dan 21:00 gacha yuboriladi — tugmani o'shanda bosing.", show_alert=True)
        return
    _data["elon"] += [key(s, e, t) for t, q in kut.items() for s, e in q]
    _save()
    await call.answer("Xabar yuborilmoqda…")
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    elon = _cfg.get("elon")
    if elon:
        # Faqat qismi bor tildagi odamlarga: o'z tilida yo'q qism haqida xabar chalg'itadi.
        # Tugma serial sahifasini ochadi (hppochta: "serial").
        asyncio.create_task(elon({t: elon_matni(t, q) for t, q in kut.items()}, tugma=("serial", ""),
                                 rasmlar={t: rasm_url(q[0][0], q[0][1], t) for t, q in kut.items()}))
    await _tell("📣 Xabar ketmoqda — " + _kutish_matni(kut))


# --- HTTP ---

# Qism kartasi film kartasi uslubida (main.share_caption): sarlavha, chiziq, belgili qatorlar,
# oxirida kolleksiya havolasi. Karta QISM tilida yoziladi (filmlardagi kabi).
YIL = 2026
KARTA = {
    "uz": {"nom": "Garri Potter: %d-fasl, %d-qism", "ost": "HBO seriali", "yil": "Yil", "vaqt": "Davomiyligi",
           "til": "Til", "sifat": "Sifat", "soat": "%d soat %d daqiqa", "daq": "%d daqiqa",
           "tilnom": "🇺🇿 O'zbekcha", "hamma": "Barcha qismlar", "koll": "Kolleksiya",
           "ulash": "Ulashish", "korish": "▶️ Tomosha qilish"},
    "ru": {"nom": "Гарри Поттер: сезон %d, серия %d", "ost": "Сериал HBO", "yil": "Год", "vaqt": "Длительность",
           "til": "Язык", "sifat": "Качество", "soat": "%d ч %d мин", "daq": "%d мин",
           "tilnom": "🇷🇺 Русский", "hamma": "Все серии", "koll": "Коллекция",
           "ulash": "Поделиться", "korish": "▶️ Смотреть"},
    "en": {"nom": "Harry Potter: Season %d, Episode %d", "ost": "HBO series", "yil": "Year", "vaqt": "Runtime",
           "til": "Language", "sifat": "Quality", "soat": "%d h %d min", "daq": "%d min",
           "tilnom": "🇬🇧 English", "hamma": "All episodes", "koll": "Collection",
           "ulash": "Share", "korish": "▶️ Watch"},
}
APP_LINK = "https://t.me/garripotterkinobot/catalog?startapp=serial"


def _sifat(it):
    """Sifat yozuvi ("1080p"): keng kadrli videoda balandlik kichik (1920x872, 854x388) - filmlardagi qoida bilan. Noma'lum - None."""
    h = int(it.get("h") or 0)
    if 0 < h < 1200:
        return {"fhd": "1080p", "hd": "720p", "sd": "480p"}[hpfilms.quality_of(it)]
    for chegara, nom in ((1800, "2160p"), (900, "1080p"), (600, "720p"), (400, "480p")):
        if h >= chegara:
            return nom
    return None


def caption(s, e, lang, q=None):
    k = KARTA.get(lang) or KARTA["uz"]
    it = _data["eps"].get(key(s, e, lang)) or {}
    it = (it.get("v") or {}).get(q) or it
    brand = _cfg["brand"](lang) if _cfg.get("brand") else "GARRI POTTER KOLLEKSIYA"
    lines = ["<b>%s</b>" % (k["nom"] % (s, e)), k["ost"], "— — — — — — — — — —",
             "%s %s: %s" % (emoji.tag("yil"), k["yil"], YIL)]
    daq = int(round((it.get("dur") or 0) / 60))
    if daq:
        lines.append("%s %s: %s" % (emoji.tag("vaqt"), k["vaqt"],
                                    k["soat"] % divmod(daq, 60) if daq >= 60 else k["daq"] % daq))
    sifat = _sifat(it)
    if sifat:
        lines.append("%s %s: %s" % (emoji.tag("sifat"), k["sifat"], sifat))
    lines.append("%s %s: %s%s" % (emoji.tag("til"), k["til"], k["tilnom"], " · %s" % DUBLYAJ[lang] if lang in DUBLYAJ else ""))
    lines += ["", '%s <b><a href="%s">%s</a></b>' % (emoji.tag("tasdiq"), APP_LINK, brand)]
    return "\n".join(lines)


def keyboard(s, e, lang, ui=None):
    """Qism ostidagi tugmalar: barcha qismlar (ilovadagi serial sahifasi) va kolleksiya. ui - odamning interfeys tili."""
    k = KARTA.get(lang) or KARTA["uz"]
    url = _cfg["webapp_url"](ui if ui in LANGS else lang) if _cfg.get("webapp_url") else None
    if not url:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=k["hamma"], web_app=WebAppInfo(url=url + "&serial=1"),
                              icon_custom_emoji_id=emoji.icon("tomosha")),
         # Chat tanlatadi va o'sha chatga shu qismning kartasi tushadi (filmlardagi kabi)
         InlineKeyboardButton(text=k["ulash"], switch_inline_query="sr_" + key(s, e, lang),
                              icon_custom_emoji_id=emoji.icon("dostlar"))],
        [InlineKeyboardButton(text=k["koll"], web_app=WebAppInfo(url=url),
                              icon_custom_emoji_id=emoji.icon("kolleksiya"))],
    ])


def inline_result(raw, uid):
    """"sr_s1e3_uz" so'rovi uchun ulashiladigan karta (yoki None). Sinov rejimida faqat admin ulasha oladi."""
    raw = (raw or "").strip().lower()
    p = parse_key(raw[3:]) if raw.startswith("sr_") else None
    if not p or key(*p) not in _data["eps"]:
        return None
    if not _data.get("ochiq") and not _is_admin_id(uid):
        return None
    s, e, lang = p
    k, rasm = KARTA[lang], rasm_url(s, e, lang)
    return types.InlineQueryResultArticle(
        id="sr_" + key(s, e, lang),
        title=k["nom"] % (s, e),
        description="%s · %s" % (k["ost"], k["tilnom"]),
        input_message_content=types.InputTextMessageContent(
            message_text=caption(s, e, lang), parse_mode="HTML",
            link_preview_options=types.LinkPreviewOptions(is_disabled=False, url=rasm, prefer_large_media=True, show_above_text=True)
            if rasm else types.LinkPreviewOptions(is_disabled=True)),
        thumbnail_url=rasm,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=k["korish"], url=APP_LINK)]]),
    )


async def api_list(request):
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))
    user = _cfg["verify_init_data"](request.headers.get("X-Telegram-Init-Data", ""))
    uid = int(user["id"]) if user else None
    eps = public_list(uid)
    return cors(web.json_response({"ok": True, "eps": eps, "covers": covers() if eps else {},
                                   "test": not _data.get("ochiq") and _is_admin_id(uid)}))


async def api_send(request):
    """Ilova so'ragan qismni chatga yuboradi (filmlar kabi: himoyalangan nusxa)."""
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))
    try:
        body = await request.json()
    except Exception:
        return cors(web.json_response({"ok": False, "error": "bad_json"}, status=400))
    user = _cfg["verify_init_data"](request.headers.get("X-Telegram-Init-Data", "")
                                    or str(body.get("initData", "")))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))
    uid = int(user["id"])
    try:
        s, e = int(body.get("s", 0)), int(body.get("e", 0))
    except (TypeError, ValueError):
        s = e = 0
    lang = str(body.get("lang", "uz"))
    if not _data.get("ochiq") and not _is_admin_id(uid):
        return cors(web.json_response({"ok": False, "error": "not_ready"}))
    manba = source(s, e, lang, str(body.get("q") or "")) if lang in LANGS else None
    if not manba:
        return cors(web.json_response({"ok": False, "error": "not_ready"}))
    hozir = time.time()
    if hozir - _oxirgi.get(uid, 0) < SEND_GAP:
        return cors(web.json_response({"ok": False, "error": "slow"}))
    _oxirgi[uid] = hozir
    chat = _cfg["tg_chat_id"](uid)
    if await _cfg["is_subscribed"](chat) is False:
        return cors(web.json_response({"ok": False, "error": "not_subscribed"}))
    matn = caption(s, e, lang, str(body.get("q") or ""))
    kw = dict(chat_id=chat, from_chat_id=manba[0], message_id=manba[1], parse_mode="HTML",
              reply_markup=keyboard(s, e, lang, str(body.get("ui") or "")), protect_content=True)
    sent = None
    fid, muqova = _video_fid(s, e, lang, str(body.get("q") or "")), rasm_url(s, e, lang)
    if fid and muqova:
        # Nusxa emas, video sifatida: shunda chatda qismning chiroyli muqovasi chiqadi. O'tmasa - pastdagi oddiy nusxa.
        # `cover` aiogram 3.4 da yo'q, lekin u noma'lum maydonni o'zgartirmay yuboradi.
        try:
            sent = await hpmusic._tg(_cfg["bot"], SendVideo(chat_id=chat, video=fid, cover=muqova, caption=matn, parse_mode="HTML",
                                                           reply_markup=kw["reply_markup"], protect_content=True,
                                                           supports_streaming=True))
        except TelegramForbiddenError:
            return cors(web.json_response({"ok": False, "error": "send_failed"}))
        except Exception as err:
            logging.warning("Serial muqova bilan yuborilmadi (%s): %s", key(s, e, lang), err)
    try:
        if not sent:
            try:
                # _tg: e'londan keyin ko'p odam birdan bossa Telegram «sekinroq» deydi - kutib qayta yuboradi
                sent = await hpmusic._tg(_cfg["bot"].copy_message, caption=matn, **kw)
            except TelegramBadRequest as err:
                if "not found" in str(err).lower():
                    raise
                # Custom emoji rad etilsa - oddiy belgilar bilan: qism yetkazish shu sababdan to'xtamasin
                logging.warning("Serial custom emoji bilan yuborilmadi (%s): %s", chat, err)
                sent = await _cfg["bot"].copy_message(caption=emoji.strip_tags(matn), **kw)
    except Exception as err:
        logging.error("Serial qismi yuborilmadi (%s): %s", key(s, e, lang), err)
        if "not found" in str(err).lower():
            await _tell("⚠️ Serial qismi yuborilmadi: %s — guruhdagi xabar topilmadi." % key(s, e, lang))
            return cors(web.json_response({"ok": False, "error": "film_missing"}))
        return cors(web.json_response({"ok": False, "error": "send_failed"}))
    if uid > 0 and _cfg.get("log"):
        try:
            await _cfg["log"](user, "sr_" + key(s, e, lang))
        except Exception as log_err:
            logging.error("Serial logi yozilmadi: %s", log_err)
    return cors(web.json_response({"ok": True, "message_id": sent.message_id}))


# --- ULASH ---

def register(dp, bot, app, cfg):
    """cfg: admin_ids, verify_init_data, cors, is_subscribed, tg_chat_id, log, brand, elon, tayyorla(nusxa) -> [muammo].
    hpfilms DAN OLDIN ulanadi (mavzu filtri alohida, lekin tartib aniq bo'lsin)."""
    _cfg.update(cfg)
    _cfg["bot"] = bot
    load()
    dp.message.register(on_serial_command, Command("serial"))
    dp.message.register(on_qism_command, Command("qism"))
    dp.message.register(on_group_photo, _in_serial_photo)
    dp.message.register(on_group_video, _in_serial_topic)
    dp.callback_query.register(on_elon, F.data.startswith("srl_elon:"))
    app.router.add_route("*", "/api/serial", api_list)
    app.router.add_route("*", "/api/serial/send", api_send)
    app.router.add_get("/api/serial/cover/{key}.jpg", api_cover)
    logging.info("Serial: %d ta qism-til, %d mavzu, rejim %s", len(_data["eps"]), len(_data["topics"]),
                 "ochiq" if _data.get("ochiq") else "sinov")
