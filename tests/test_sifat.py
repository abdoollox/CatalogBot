"""Film sifati: Full HD / HD alohida saqlanadi, tanlov tugmalari, yuborish.

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import os
import re
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="hp-sifat-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["HP_QUESTIONS_DIR"] = os.path.join(ROOT, "questions")
os.environ["BOT_TOKEN"] = "123456:TEST-token"
os.environ["ADMIN_IDS"] = "42"

sheets = types.ModuleType("sheets")
async def _none(*a, **k): return None
sheets.append_click = _none
sheets.read_csv = _none
sys.modules["sheets"] = sheets

import hpfilms, main   # noqa: E402

hpfilms.STORE = os.path.join(TMP, "films.json")

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)


def V(mid, name, size, h=0, cap=""):
    return {"mid": mid, "name": name, "cap": cap, "size": size, "dur": 1, "h": h}


async def amain():
    q = hpfilms.quality_of
    check("nomdan 1080p", q(V(1, "Garri Potter va Hikmatlar Toshi (2001)(1080p).mp4", 1)) == "fhd")
    check("nomdan 720p", q(V(1, "Garri Potter va Hikmatlar Toshi (2001)(720p).mp4", 1)) == "hd")
    check("nomdan 480p - SD", q(V(1, "Garri Potter va Hikmatlar Toshi (2001)(480p).mp4", 1)) == "sd")
    check("nomsiz, past balandlik - SD; keng ekranli 720p (534) - HD",
          q(V(1, "film.mp4", 1, h=356)) == "sd" and q(V(1, "film.mp4", 1, h=480)) == "sd" and q(V(1, "film.mp4", 1, h=534)) == "hd")
    check("uch sifat, yaxshisidan boshlab", hpfilms.QUALITIES == ("fhd", "hd", "sd") and hpfilms.Q_LABEL["sd"] == "SD")
    check("yil 720 emas", q(V(1, "Film (2007).mp4", 1)) == "fhd")
    check("yopishgan 20111080p - Full HD", q(V(1, "Гарри_Поттер_20111080p.mp4", 1)) == "fhd")
    check("nomsiz: balandlikdan", q(V(1, "film.mp4", 1, h=720)) == "hd" and q(V(1, "film.mp4", 1, h=1080)) == "fhd")
    check("hech narsa ma'lum emas - Full HD", q(V(1, "Fantastik maxluqlar 1.mp4", 1)) == "fhd")

    hpfilms._data.update({"group": -1, "map": {}, "seen": {}, "topics": {"5": "uz"}})
    hpfilms._place(V(10, "Garri Potter va Hikmatlar Toshi (2001)(1080p).mp4", 3 * 1024 ** 3), "hp1", "uz", "nom")
    check("faqat Full HD bor", hpfilms.qualities("hp1", "uz") == {"fhd": 3 * 1024 ** 3})
    hpfilms._place(V(20, "Garri Potter va Hikmatlar Toshi (2001)(720p).mp4", 1288490188), "hp1", "uz", "nom")
    check("720p Full HD o'rnini egallamaydi", hpfilms.source("hp1", "uz", "fhd") == (-1, 10)
          and hpfilms.source("hp1", "uz", "hd") == (-1, 20))
    check("sifat aytilmasa - eng yaxshisi", hpfilms.source("hp1", "uz") == (-1, 10))
    check("ilova ro'yxati", hpfilms.public_map() == {"hp1_uz": {"fhd": 3 * 1024 ** 3, "hd": 1288490188}})
    hpfilms._place(V(30, "Garri Potter va Maxfiy Xujra (2002)(720p).mp4", 5), "hp2", "uz", "nom")
    check("faqat HD bor film ham tayyor", hpfilms.in_group("hp2", "uz") and hpfilms.source("hp2", "uz") == (-1, 30))
    check("jadvalda +HD", "+HD" in hpfilms.table_text())

    check("hajm doim MB da", main.hajm_matni(3 * 1024 ** 3, "uz") == "3072 MB" and main.hajm_matni(1288490188, "en") == "1229 MB"
          and main.hajm_matni(0, "uz") == "")
    kb = main.sifat_tugmalari("hp1", "uz", "b").inline_keyboard
    check("tepada dublyaj qatori doim bor (ZO'R TV - tez orada)", [b.text for b in kb[0]] == ["● MY5 TV", "🔒 ZO'R TV"])
    kb = kb[1:]
    check("uch sifat tugmasi: ikkitasi bor, SD qulflangan", [b[0].text for b in kb][:2] == ["Full HD · 3072 MB", "HD · 1229 MB"]
          and len(kb) == 3 and kb[2][0].text.startswith("🔒 SD") and kb[2][0].callback_data == "sf:hp1:uz:sd:x"
          and kb[1][0].callback_data == "sf:hp1:uz:hd:b:my5")
    kz = main.sifat_tugmalari("hp1", "uz", "b", "zor").inline_keyboard
    check("fayli yo'q dublyaj tanlansa - hamma sifat qulflangan", [b.text for b in kz[0]] == ["MY5 TV", "● 🔒 ZO'R TV"]
          and all(r[0].text.startswith("🔒") and r[0].callback_data.endswith(":x") for r in kz[1:]) and len(kz) == 4)
    kb = main.sifat_tugmalari("hp2", "uz", "w").inline_keyboard[1:]
    check("yo'q sifat qulflangan", kb[0][0].text.startswith("🔒 Full HD") and kb[0][0].callback_data.endswith(":x")
          and kb[1][0].callback_data == "sf:hp2:uz:hd:w:my5")
    cap = main.share_caption("hp1", main.catalog.FILMS["hp1"], "uz", 5, "hd")
    check("yuborilgan film ostida aynan o'sha sifat", "Sifat: HD" in main.emoji.strip_tags(cap) and "Full HD" not in cap)
    cap = main.share_caption("hp1", main.catalog.FILMS["hp1"], "uz", 5)
    check("ulashish kartasida mavjud sifatlar", "Full HD · HD" in cap)

    # Yuborish: tanlangan sifatning xabari nusxalanadi
    sent = []
    class FakeBot:
        async def copy_message(self, **kw):
            sent.append(kw)
            return types.SimpleNamespace(message_id=1)
    eski = main.bot
    main.bot = FakeBot()
    try:
        await main.send_film(5, "hp1", "uz", None, "hd")
        await main.send_film(5, "hp1", "uz")
    finally:
        main.bot = eski
    check("HD so'ralsa 720p fayl, so'ralmasa Full HD", [x["message_id"] for x in sent] == [20, 10]
          and "HD" in sent[0]["caption"] and "Full HD" in sent[1]["caption"])

    # --- Film tili interfeys tilini o'zgartirmaydi (egasi, 2026-12-23) ---
    def ilova(kb):
        return [b.web_app.url for r in kb.inline_keyboard for b in r if b.web_app][0]
    eski, eski_ul, eski_obuna, eski_html, eski_til = main.bot, main.user_lang, main.is_subscribed, main.send_html, main.hpcup.set_lang
    hpfilms._data["map"]["hp1_ru"] = {"mid": 30, "name": "x", "size": 10, "by": "nom"}
    tillar, xatlar = {5: "uz"}, []
    async def soxta_ul(u): return tillar.get(u)
    async def soxta_obuna(u): return True
    async def soxta_html(chat, matn, **kw): xatlar.append(kw.get("reply_markup"))
    async def soxta_til(u, t): tillar[u] = t
    main.bot, main.user_lang, main.is_subscribed, main.send_html, main.hpcup.set_lang = FakeBot(), soxta_ul, soxta_obuna, soxta_html, soxta_til
    n = len(sent)
    try:
        await main.send_film(5, "hp1", "ru")
        await main.send_film(5, "hp1", "ru", ui="en")
        await main.send_film(6, "hp1", "ru")
        check("ruscha film ostidagi ilova tugmasi - odamning o'z tilida", [ilova(x["reply_markup"]).split("lang=")[1] for x in sent[n:]] == ["uz", "en", "ru"])
        async def hech(*a, **k): return None
        eski_pay, eski_log, eski_taklif = main.handle_payload, main.log_user_action, main.notify_inviter
        main.handle_payload = main.log_user_action = main.notify_inviter = hech
        for uid in (5, 7):
            m = types.SimpleNamespace(from_user=types.SimpleNamespace(id=uid, first_name="", username=None), delete=hech, answer=hech,
                                      chat=types.SimpleNamespace(id=uid))
            await main.start_cmd(m, types.SimpleNamespace(args="watch_hp1_ru"))
        check("tili bor odamga ruscha film havolasi tilini o'zgartirmaydi, tilsizga - o'sha til", tillar[5] == "uz" and tillar[7] == "ru")
        cb = types.SimpleNamespace(data="lang:en", from_user=types.SimpleNamespace(id=5, first_name="", username=None),
                                   message=types.SimpleNamespace(delete=hech), answer=hech)
        await main.lang_handler(cb)
        check("botda til almashtirilsa - ilovaga belgi bilan boradi", tillar[5] == "en" and re.search(r"lang=en&til=\d+$", ilova(xatlar[-1])))
        check("boshqalarda belgi yo'q", "til=" not in main.webapp_url("ru", 6) and "til=" not in main.webapp_url("ru"))
        main.handle_payload, main.log_user_action, main.notify_inviter = eski_pay, eski_log, eski_taklif
    finally:
        main.bot, main.user_lang, main.is_subscribed, main.send_html, main.hpcup.set_lang = eski, eski_ul, eski_obuna, eski_html, eski_til
        main._til_tanlandi.clear()
        hpfilms._data["map"].pop("hp1_ru", None)
    del sent[:]

    # --- Bot qayta yonganda bosilgan tugma: kechikkan javob ishni to'xtatmaydi (2026-12-23) ---
    from aiogram.methods import AnswerCallbackQuery, SendMessage
    async def rad(matn, usul):
        async def mr(b, m): raise main.TelegramBadRequest(method=m, message=matn)
        try:
            return await main.kechikkan_javob(mr, None, usul)
        except main.TelegramBadRequest:
            return "xato"
    eskirgan = "Bad Request: query is too old and response timeout expired or query ID is invalid"
    check("kechikkan tugma javobi yutiladi, boshqa xatolar yo'q", await rad(eskirgan, AnswerCallbackQuery(callback_query_id="1")) is True
          and await rad("Bad Request: boshqa", AnswerCallbackQuery(callback_query_id="1")) == "xato"
          and await rad(eskirgan, SendMessage(chat_id=1, text="x")) == "xato"
          and main.kechikkan_javob in list(main.bot.session.middleware._middlewares))

    # --- Dublyaj: MY5 TV (asosiy) va ZO'R TV ---
    d = hpfilms.dub_of
    check("dublyaj nomdan", d(V(1, "Garri Potter 1 (ZO'R TV)(720p).mp4", 1)) == "zor" and d(V(1, "GP 1 Zor TV.mp4", 1)) == "zor"
          and d(V(1, "Garri Potter 1 MY5 (1080p).mp4", 1)) == "my5" and d(V(1, "Garri Potter 1 (1080p).mp4", 1)) == "my5")
    check("Yoshlar TV nomdan", d(V(1, "Garri Potter 1 (Yoshlar TV)(720p).mp4", 1)) == "yoshlar" and d(V(1, "film.mp4", 1, cap="YOSHLAR tv")) == "yoshlar")
    check("NTT TV nomdan (va film nomi to'g'ri taniladi)", d(V(1, "Garri Potter 3 (NTT TV)(720p).mp4", 1)) == "ntt" and d(V(1, "gp_1_ntt_720p.mp4", 1)) == "ntt"
          and d(V(1, "film.mp4", 1, cap="NTT dublyaji")) == "ntt" and d(V(1, "Garri Potter attntte.mp4", 1)) == "my5"
          and hpfilms.film_of("Garri Potter va Azkaban Mahbusi (2004)(NTT TV)(720p).mp4") == "hp3"
          and hpfilms.film_of("Fantastik maxluqlar 1 (NTT TV)(720p).mp4") == "fb1")
    check("izohdan ham taniladi", d(V(1, "film.mp4", 1, cap="ZO‘R TV dublyaji")) == "zor")
    check("fayli bor dublyaj bitta; ruschada dublyaj qatori yo'q", hpfilms.dubs("hp1", "uz") == ["my5"] and hpfilms.dubs("hp1", "ru") == []
          and len(main.sifat_tugmalari("hp1", "uz", "b").inline_keyboard) == 4
          and all(len(r) == 1 for r in main.sifat_tugmalari("hp1", "ru", "b").inline_keyboard))
    hpfilms._place(V(40, "Garri Potter va Hikmatlar Toshi (2001)(ZO'R TV)(1080p).mp4", 2 * 1024 ** 3), "hp1", "uz", "nom")
    hpfilms._place(V(41, "Garri Potter va Hikmatlar Toshi (2001)(ZO'R TV)(480p).mp4", 400 * 1024 ** 2), "hp1", "uz", "nom")
    check("ikkinchi dublyaj asosiysining o'rnini egallamaydi", hpfilms.source("hp1", "uz", "fhd") == (-1, 10)
          and hpfilms.source("hp1", "uz", "fhd", "zor") == (-1, 40) and hpfilms.source("hp1", "uz", "sd", "zor") == (-1, 41)
          and hpfilms.source("hp1", "uz", "hd", "zor") is None)
    check("ikki dublyaj", hpfilms.dubs("hp1", "uz") == ["my5", "zor"]
          and hpfilms.qualities("hp1", "uz", "zor") == {"fhd": 2 * 1024 ** 3, "sd": 400 * 1024 ** 2})
    check("ilova ro'yxatida ikkinchi dublyaj alohida kalitda", hpfilms.public_map()["hp1_uz~zor"] == {"fhd": 2 * 1024 ** 3, "sd": 400 * 1024 ** 2}
          and "fhd" in hpfilms.public_map()["hp1_uz"])
    hpfilms._place(V(42, "Garri Potter va Hikmatlar Toshi (2001)(NTT TV)(1080p).mp4", 7), "hp2", "uz", "nom")
    check("NTT TV fayli MY5 TV o'rnini egallamaydi", hpfilms.source("hp2", "uz", "hd") == (-1, 30) and hpfilms.source("hp2", "uz", "fhd", "ntt") == (-1, 42)
          and hpfilms.source("hp2", "uz", "fhd", "my5") is None and hpfilms.DUBS == ("my5", "zor") and hpfilms.dubs("hp2", "uz") == ["my5"])
    hpfilms._place(V(43, "Garri Potter va Azkaban Mahbusi (2004)(Yoshlar TV)(1080p).mp4", 8), "hp3", "uz", "nom")
    check("Yoshlar TV fayli MY5 TV o'rnini egallamaydi va ko'rinmaydi", hpfilms.source("hp3", "uz", "fhd", "my5") is None and hpfilms.dubs("hp3", "uz") == []
          and hpfilms.source("hp3", "uz") is None)
    kb = main.sifat_tugmalari("hp1", "uz", "b").inline_keyboard
    check("tepada dublyaj tanlovi, asosiysi tanlangan", [b.text for b in kb[0]] == ["● MY5 TV", "ZO'R TV"]
          and kb[0][1].callback_data == "db:hp1:uz:zor:b" and kb[1][0].callback_data == "sf:hp1:uz:fhd:b:my5" and len(kb) == 4)
    kb = main.sifat_tugmalari("hp1", "uz", "w", "zor").inline_keyboard
    check("ZO'R TV tanlansa - uning sifatlari, yo'g'i qulflangan", [b.text for b in kb[0]] == ["MY5 TV", "● ZO'R TV"]
          and kb[1][0].callback_data == "sf:hp1:uz:fhd:w:zor" and kb[2][0].text.startswith("🔒 HD") and kb[3][0].callback_data == "sf:hp1:uz:sd:w:zor")
    del sent[:]
    eski = main.bot
    main.bot = FakeBot()
    try:
        await main.send_film(5, "hp1", "uz", None, "fhd", "zor")
        await main.send_film(5, "hp1", "uz", None, "fhd")
    finally:
        main.bot = eski
    check("tanlangan dublyaj fayli yuboriladi", [x["message_id"] for x in sent] == [40, 10])

    # Odam botni bloklagan bo'lsa adminga ogohlantirish bormaydi, haqiqiy nosozlikda boradi
    xabar, odamga = [], []
    async def ogoh(kalit, matn, oraliq=3600): xabar.append(matn)
    async def hech2(*a, **k): return None
    class Bot2:
        def __init__(self, xato): self.xato = xato
        async def send_message(self, chat, text, **k):
            odamga.append(text)
            raise Exception(self.xato)
        async def copy_message(self, **k): raise Exception(self.xato)
    class Call:
        data = "sf:hp1:uz:fhd:b:my5"
        from_user = types.SimpleNamespace(id=5, first_name="A", username=None)
        message = types.SimpleNamespace(delete=hech2)
        async def answer(self, *a, **k): return None
    async def azo(*a, **k): return True
    eski = (main.bot, main.alert_admins, main.is_subscribed, main.log_user_action)
    main.alert_admins, main.is_subscribed, main.log_user_action = ogoh, azo, hech2
    T_S = "Telegram server says - "
    natija = {}
    try:
        for nom, xato in (("blok", T_S + "Forbidden: bot was blocked by the user"),
                          ("ochirgan", T_S + "Forbidden: user is deactivated"),
                          ("guruh", T_S + "Forbidden: bot was kicked from the supergroup chat"),
                          ("fayl", T_S + "Bad Request: message to copy not found")):
            main.bot = Bot2(xato)
            del xabar[:]
            await main.handle_payload(Call.from_user, 5, "watch_hp1_uz")
            a1 = len(xabar)
            await main.on_quality_pick(Call())
            natija[nom] = (a1, len(xabar) - a1)
    finally:
        main.bot, main.alert_admins, main.is_subscribed, main.log_user_action = eski
    check("botni bloklagan / o'chirilgan odam haqida adminga xabar yo'q", natija["blok"] == (0, 0) and natija["ochirgan"] == (0, 0))
    check("haqiqiy nosozlikda adminga xabar boradi", natija["guruh"] == (1, 1) and natija["fayl"] == (1, 1))

    print("O'tdi: %d, xato: %d" % (ok, fail))
    return fail


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(amain()) else 0)
