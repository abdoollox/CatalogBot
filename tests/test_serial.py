"""Serial: nomdan fasl/qism tanish, sinov rejimi, ro'yxat, yuborish va e'lon.

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="hp-serial-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["BOT_TOKEN"] = "123456:TEST-token"

import hpserial   # noqa: E402

hpserial.STORE = os.path.join(TMP, "serial.json")
hpserial.COVER_DIR = os.path.join(TMP, "rasm")

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)


class Req:
    def __init__(self, body=None, init="", method="POST"):
        self._b, self.method = body or {}, method
        self.headers = {"X-Telegram-Init-Data": init}
    async def json(self):
        return self._b


class FakeBot:
    def __init__(self):
        self.sent, self.copied = [], []
        self.guruh, self.uzatildi, self.ochirildi = {}, [], []
    async def send_message(self, uid, text, **kw):
        self.sent.append((uid, text, kw.get("reply_markup")))
    async def forward_message(self, chat, dan, mid, **kw):
        if mid not in self.guruh:
            raise RuntimeError("message to forward not found")
        self.uzatildi.append((chat, dan, mid))
        return self.guruh[mid]
    async def delete_message(self, chat, mid):
        self.ochirildi.append((chat, mid))
    async def download(self, fid, destination=None):
        with open(destination, "wb") as f:
            f.write(b"jpg:" + fid.encode())
    async def copy_message(self, **kw):
        self.copied.append(kw)
        return types.SimpleNamespace(message_id=777)


class Msg:
    """Guruhdagi video xabar (mavzuda)."""
    def __init__(self, mid, thread, name="", cap="", dur=3600):
        self.message_id, self.message_thread_id, self.is_topic_message = mid, thread, True
        self.chat = types.SimpleNamespace(id=-100, type="supergroup")
        self.video = types.SimpleNamespace(file_name=name, file_size=10, duration=dur, height=1080)
        self.document, self.caption, self.photo = None, cap, None


async def main():
    e = hpserial.ep_of
    check("S01E03", e("Harry.Potter.S01E03.1080p.x264.mkv") == (1, 3))
    check("s2e10 bo'sh joy bilan", e("hp s2 e10") == (2, 10))
    check("1x03", e("Harry Potter 1x03") == (1, 3))
    check("1-fasl 3-qism", e("Garri Potter 1-fasl 3-qism") == (1, 3))
    check("2 mavsum 5 qism", e("2 mavsum 5 qism") == (2, 5))
    check("faqat 3-qism -> 1-fasl", e("Garri Potter 3-qism (o'zbek tilida)") == (1, 3))
    check("Сезон 1 серия 4", e("Гарри Поттер. Сезон 1 серия 4") == (1, 4))
    check("2 сезон 7 серия", e("2 сезон 7 серия") == (2, 7))
    check("Season 1 Episode 8", e("Season 1 Episode 8") == (1, 8))
    check("qism oldin, fasl keyin", e("3-qism 2-fasl") == (2, 3) and e("Гарри Поттер 3 серия 2 сезон") == (2, 3))
    check("o'zbekcha kirill", e("Гарри Поттер 1-мавсум 2-қисм") == (1, 2) and e("4-қисм") == (1, 4))
    check("E05", e("HP.E05.2026.2160p.mp4") == (1, 5))
    check("yil va sifat qism emas", e("Harry Potter 2026 1080p.mp4") is None)
    check("«1-2 480p» -> 1-fasl 2-qism", e("Garri Potter 1-1 480p.mp4\nGarri Potter 1-1 480p.mp4") == (1, 1)
          and e("Garri Potter 1-2 480p.mp4") == (1, 2) and e("Garri Potter 2 - 10 720p") == (2, 10))
    check("sana, telefon va oddiy raqam qism emas", e("video 25-12") is None and e("2026-12-26 1080p") is None
          and e("HP 1-2-3") is None and e("Garri Potter 1") is None and e("1-2-qism") == (1, 2))
    x = Msg(1, 7, name="Garri%20Potter%201-1%201080p.mp4", cap="Garri%20Potter%201-1%201080p.mp4")
    it = hpserial.hpfilms._item(1, x, x.video)
    check("«%20» bilan kelgan nom", it["name"] == "Garri Potter 1-1 1080p.mp4" and e("%s\n%s" % (it["name"], it["cap"])) == (1, 1)
          and hpserial.hpfilms._toza("100% Potter") == "100% Potter" and hpserial.hpfilms._toza(None) == "")
    sf = lambda h, n="": hpserial._sifat({"h": h, "name": n})
    check("keng kadrli video sifati", (sf(872), sf(582), sf(388), sf(1080), sf(2160), sf(0)) == ("1080p", "720p", "480p", "1080p", "2160p", None))
    check("dublyaj kartada faqat o'zbekchada", "AlfaPlay" in hpserial.caption(1, 1, "uz") and "AlfaPlay" not in hpserial.caption(1, 1, "ru"))
    check("bo'sh matn", e("") is None and e(None) is None)
    check("kalit", hpserial.parse_key("S1E3_uz") == (1, 3, "uz") and hpserial.parse_key("hp1_uz") is None)

    bot = FakeBot()
    elonlar = []
    tugmalar = []
    rasmlari = []
    async def elon(matnlar, tugma=None, rasmlar=None):
        elonlar.append(matnlar)
        rasmlari.append(rasmlar)
        tugmalar.append(tugma)
    hpserial._soat = lambda: 14
    async def sub(chat):
        return True
    hpserial._cfg.update({"bot": bot, "admin_ids": {42}, "cors": lambda r: r, "elon": elon,
                          "verify_init_data": lambda d: {"id": int(d)} if d.lstrip("-").isdigit() else None,
                          "is_subscribed": sub, "tg_chat_id": lambda u: u,
                          "webapp_url": lambda l: "https://x.test/?lang=" + l})
    hpserial._data.update({"group": -100, "topics": {"7": "uz", "9": "ru"}})

    await hpserial.on_group_video(Msg(50, 7, name="HP.S01E01.mp4"))
    check("sinov rejimida bog'landi va adminga aytildi",
          "s1e1_uz" in hpserial._data["eps"] and "sinov" in bot.sent[-1][1] and bot.sent[-1][2] is None)
    check("sinovda oddiy odam ko'rmaydi", hpserial.public_list(5) == [])
    check("sinovda admin ko'radi", [x["e"] for x in hpserial.public_list(42)] == [1])
    r = await hpserial.api_list(Req(init="5", method="GET"))
    check("api: oddiy odamga bo'sh", json.loads(r.body) == {"ok": True, "eps": [], "covers": {}, "test": False})
    r = await hpserial.api_list(Req(init="42", method="GET"))
    check("api: adminga qism va sinov belgisi", json.loads(r.body)["test"] and len(json.loads(r.body)["eps"]) == 1)
    r = await hpserial.api_send(Req({"s": 1, "e": 1, "lang": "uz"}, init="5"))
    check("sinovda oddiy odamga yuborilmaydi", json.loads(r.body)["error"] == "not_ready" and not bot.copied)

    await hpserial.on_group_video(Msg(51, 7, name="clip.mp4"))
    check("tanilmagan video - qo'lda buyruq aytiladi", "/qism s1e1_uz 51" in bot.sent[-1][1])

    hpserial._data["ochiq"] = True
    await hpserial.on_group_video(Msg(60, 7, cap="1-fasl 2-qism"))
    check("ochiq rejimda yangi qismda e'lon tugmasi", bot.sent[-1][2] is not None)
    await hpserial.on_group_video(Msg(61, 9, cap="Сезон 1 серия 2"))
    check("ruscha mavzu -> ru", hpserial.source(1, 2, "ru") == (-100, 61))
    check("ochiqda hamma ko'radi", len(hpserial.public_list(5)) == 3)
    await hpserial.on_group_video(Msg(62, 7, cap="1-fasl 2-qism"))
    check("qayta tashlansa yangilanadi", hpserial.source(1, 2, "uz") == (-100, 62))

    r = await hpserial.api_send(Req({"s": 1, "e": 2, "lang": "uz", "ui": "uz"}, init="5"))
    check("qism yuborildi (himoyalangan nusxa)", json.loads(r.body)["ok"] and bot.copied[-1]["message_id"] == 62
          and bot.copied[-1]["protect_content"] and "1-fasl, 2-qism" in bot.copied[-1]["caption"])
    cap = bot.copied[-1]["caption"]
    check("karta film kartasi uslubida", "— — —" in cap and "Yil" in cap and "1 soat 0 daqiqa" in cap
          and "Sifat" in cap and "1080p" in cap and "🇺🇿 O'zbekcha" in cap and "startapp=serial" in cap)
    kb = bot.copied[-1]["reply_markup"].inline_keyboard
    check("tugmalar: barcha qismlar, ulashish va kolleksiya", len(kb) == 2 and kb[0][0].web_app.url.endswith("&serial=1")
          and kb[0][0].text == "Barcha qismlar" and kb[0][1].switch_inline_query == "sr_s1e2_uz")
    # Muqova bilan (egasi, 2026-12-23): guruhga VIDEO bo'lib tashlangan bo'lsa file_id bor
    R = "https://x.test/img/serial/s1e2_uz.jpg?v=%d" % hpserial.RASM_V
    check("rasm manzili", hpserial.rasm_url(1, 2, "uz") == R and hpserial.rasm_url(1, 9, "uz") is None and hpserial.rasm_url(2, 1, "uz") is None)
    vid = []
    class MBot:
        xato = None
        async def __call__(self, usul):
            vid.append(usul)
            if self.xato: raise self.xato
            return types.SimpleNamespace(message_id=900)
        async def copy_message(self, **kw): return await bot.copy_message(**kw)
        async def send_message(self, *a, **kw): return await bot.send_message(*a, **kw)
    mb, n = MBot(), len(bot.copied)
    hpserial._cfg["bot"] = mb
    mv = Msg(62, 7, cap="1-fasl 2-qism"); mv.video.file_id = "FID62"
    await hpserial.on_group_video(mv)
    hpserial._oxirgi.clear()
    r = await hpserial.api_send(Req({"s": 1, "e": 2, "lang": "uz"}, init="5"))
    d = vid[-1].model_dump(exclude_none=True) if vid else {}
    check("muqova bilan video, himoyalangan, nusxa olinmaydi", json.loads(r.body) == {"ok": True, "message_id": 900} and d.get("video") == "FID62"
          and d.get("cover") == R and d.get("protect_content") is True and "1-fasl, 2-qism" in d.get("caption", "") and len(bot.copied) == n)
    mb.xato = hpserial.TelegramBadRequest(method=None, message="Bad Request: wrong cover")
    hpserial._oxirgi.clear()
    r = await hpserial.api_send(Req({"s": 1, "e": 2, "lang": "uz"}, init="5"))
    check("muqova o'tmasa - oddiy nusxa", json.loads(r.body)["ok"] and len(bot.copied) == n + 1 and bot.copied[-1]["message_id"] == 62)
    hpserial._cfg["bot"] = bot
    hpserial._data["eps"]["s1e2_uz"].pop("fid"), [x.pop("fid", None) for x in hpserial._data["eps"]["s1e2_uz"]["v"].values()]
    kr = hpserial.inline_result("sr_s1e2_uz", 5)
    check("ulashish kartasida rasm", kr.input_message_content.link_preview_options.url == R and kr.thumbnail_url == R)
    check("ulashish kartasi", kr is not None and kr.id == "sr_s1e2_uz" and "1-fasl, 2-qism" in kr.title
          and "startapp=serial" in kr.reply_markup.inline_keyboard[0][0].url)
    check("yo'q qism yoki boshqa so'rov - karta yo'q", hpserial.inline_result("sr_s1e9_uz", 5) is None
          and hpserial.inline_result("azkaban", 5) is None)
    hpserial._data["ochiq"] = False
    check("sinovda faqat admin ulasha oladi", hpserial.inline_result("sr_s1e2_uz", 5) is None
          and hpserial.inline_result("sr_s1e2_uz", 42) is not None)
    hpserial._data["ochiq"] = True
    check("sifat balandlikdan (720 - oddiy kadr)", hpserial._sifat({"h": 720}) == "720p" and hpserial._sifat({}) is None)
    r = await hpserial.api_send(Req({"s": 1, "e": 2, "lang": "uz"}, init="5"))
    check("ketma-ket bosish - slow", json.loads(r.body)["error"] == "slow")
    r = await hpserial.api_send(Req({"s": 1, "e": 9, "lang": "uz"}, init="6"))
    check("yo'q qism - not_ready", json.loads(r.body)["error"] == "not_ready")
    r = await hpserial.api_send(Req({"s": 1, "e": 2, "lang": "uz"}, init="yolgon"))
    check("imzosiz - 403", r.status == 403)

    class Call:
        def __init__(self, uid, data):
            self.from_user, self.data, self.javob = types.SimpleNamespace(id=uid), data, None
            self.message = types.SimpleNamespace(edit_reply_markup=self._edit)
        async def _edit(self, **kw): pass
        async def answer(self, text=None, **kw): self.javob = text
    await hpserial.on_elon(Call(5, "srl_elon:1:2"))
    await asyncio.sleep(0)
    check("admin bo'lmagan e'lon qila olmaydi", elonlar == [])
    await hpserial.on_elon(Call(42, "srl_elon:1:2"))
    await asyncio.sleep(0)
    check("kutayotgan hamma qism bitta xabarda", len(elonlar) == 1 and sorted(elonlar[0]) == ["ru", "uz"]
          and "1 va 2-qismlar" in elonlar[0]["uz"][0] and "серия 2" in elonlar[0]["ru"][0], )
    check("tugma serial sahifasini ochadi", tugmalar[-1] == ("serial", ""))
    check("e'londa rasm - shu tildagi birinchi yangi qismniki", rasmlari[-1] and all(v is None or ("_%s.jpg" % t) in v for t, v in rasmlari[-1].items())
          and any(rasmlari[-1].values()))
    await hpserial.on_elon(Call(42, "srl_elon:1:2"))
    await asyncio.sleep(0)
    check("bir qism ikki marta e'lon qilinmaydi", len(elonlar) == 1)
    # Keyinroq boshqa tili qo'shilsa - faqat o'sha til haqida
    await hpserial.on_group_video(Msg(63, 9, cap="1 серия 1 сезон"))
    check("keyin qo'shilgan tilga ham tugma chiqadi", bot.sent[-1][2] is not None)
    hpserial._soat = lambda: 23
    await hpserial.on_elon(Call(42, "srl_elon:"))
    await asyncio.sleep(0)
    check("kechasi xabar ketmaydi", len(elonlar) == 1)
    hpserial._soat = lambda: 10
    await hpserial.on_elon(Call(42, "srl_elon:"))
    await asyncio.sleep(0)
    check("faqat yangi til", len(elonlar) == 2 and list(elonlar[1]) == ["ru"] and "серия 1" in elonlar[1]["ru"][0])
    # Sinov videosi o'rniga haqiqiysi tashlandi: sana yangilanadi va tugma chiqadi
    hpserial._data["eps"]["s1e5_uz"] = {"mid": 70, "at": 1000, "by": "nom"}
    await hpserial.on_group_video(Msg(71, 7, cap="1-fasl 5-qism"))
    check("almashgan fayl yangi hisoblanadi", hpserial._data["eps"]["s1e5_uz"]["at"] > 1000 and bot.sent[-1][2] is not None)
    hpserial._data["eps"].pop("s1e5_uz")
    # /serial ochiq javobida ham tugma (qismlar sinov paytida tashlangan bo'lsa)
    javob = []
    class Shaxsiy:
        from_user, sender_chat, text = types.SimpleNamespace(id=42), None, "/serial ochiq"
        chat = types.SimpleNamespace(id=42, type="private")
        async def answer(self, t, **kw): javob.append((t, kw.get("reply_markup")))
    hpserial._data["elon"].remove("s1e1_uz")
    await hpserial.on_serial_command(Shaxsiy())
    check("/serial ochiq javobida tugma", javob[-1][1] is not None and "1-fasl 1-qism" in javob[-1][0])
    hpserial._data["elon"].append("s1e1_uz")
    await hpserial.on_serial_command(Shaxsiy())
    check("hammasi aytilgan bo'lsa tugma yo'q", javob[-1][1] is None)

    # Qism rasmi: mavzuga rasm + izoh
    rasm = Msg(80, 9, cap="1-fasl 2-qism")
    rasm.video = None
    rasm.photo = [types.SimpleNamespace(file_id="kichik", width=90, height=50),
                  types.SimpleNamespace(file_id="katta", width=1280, height=720)]
    check("rasm filtri: rasm ha, video yo'q", hpserial._in_serial_photo(rasm) and not hpserial._in_serial_photo(Msg(81, 7)))
    await hpserial.on_group_photo(rasm)
    check("rasm saqlandi (eng kattasi)", open(hpserial.cover_path(1, 2), "rb").read() == b"jpg:katta"
          and "s1e2" in hpserial.covers())
    r = await hpserial.api_list(Req(init="5", method="GET"))
    check("api: rasm versiyasi beriladi", "s1e2" in json.loads(r.body)["covers"])
    rasm2 = Msg(82, 7, cap="chiroyli rasm")
    rasm2.video, rasm2.photo = None, rasm.photo
    await hpserial.on_group_photo(rasm2)
    check("raqamsiz rasm - adminga aytiladi", "tanilmadi" in bot.sent[-1][1])

    hpserial._place({"mid": 99}, 1, 2, "uz", "qolda")
    await hpserial.on_group_video(Msg(70, 7, cap="1-fasl 2-qism"))
    check("qo'lda bog'langan avtomatik bilan almashmaydi", hpserial.source(1, 2, "uz") == (-100, 99))

    # --- Bir qismning bir nechta sifati va pleyer uchun nusxalar (2026-12-23) ---
    import hpfilms
    hpserial._data.update({"eps": {}, "elon": [], "ochiq": True, "group": -100})
    hpfilms._data["group"] = -100
    def fayl(mid, nom, dur=3500, size=900000000, h=1080):
        return {"mid": mid, "name": nom, "cap": "", "size": size, "dur": dur, "h": h}
    check("birinchi fayl - yangi qism", hpserial._place(fayl(1, "S01E01.720p.mp4", h=720), 1, 1, "en", "nom") is True)
    check("Full HD qo'shilsa yangi qism emas", hpserial._place(fayl(2, "S01E01.1080p.mp4"), 1, 1, "en", "nom") is False)
    check("ikkala sifat turadi, chatga yaxshisi ketadi", hpserial.source(1, 1, "en") == (-100, 2)
          and hpserial.source(1, 1, "en", "hd") == (-100, 1) and hpserial.source(1, 1, "en", "sd") == (-100, 2))
    check("pleyer nusxalari", hpserial.nusxa("s1e1_en")["mid"] == 2 and hpserial.nusxa("s1e1_en@hd")["mid"] == 1
          and hpserial.nusxa("s1e1_en@sd") is None and hpserial.nusxa("s1e2_en") is None and hpserial.nusxa("hp1_uz") is None)
    hpserial._place(fayl(3, "S01E01.2160p.mp4", h=2160), 1, 1, "en", "nom")
    check("Full HD turganda 4K olinmaydi", hpserial.source(1, 1, "en") == (-100, 2))
    hpserial._place(fayl(4, "S01E02.2160p.mp4", h=2160), 1, 2, "en", "nom")
    check("faqat 4K bo'lsa olinadi", hpserial.source(1, 2, "en") == (-100, 4))
    hpserial._place(fayl(5, "S01E02.1080p.mp4"), 1, 2, "en", "nom")
    check("Full HD kelsa 4K o'rnini oladi", hpserial.source(1, 2, "en") == (-100, 5))
    hpserial._place(fayl(6, "S01E01.720p.mp4", dur=9000, h=720), 1, 1, "en", "nom")
    check("uzunligi boshqa fayl - eskilari ketadi", hpserial.source(1, 1, "en") == (-100, 6) and hpserial.nusxa("s1e1_en") is None)
    check("eski yozuv (sifatsiz) ham o'qiladi", hpserial._data["eps"].update({"s1e3_uz": dict(fayl(7, "x.mp4", h=720), by="nom", at=1)}) is None
          and hpserial.nusxa("s1e3_uz@hd")["mid"] == 7 and hpserial.nusxa("s1e3_uz") is None)
    hpserial._place(fayl(8, "S01E03.1080p.mp4"), 1, 3, "uz", "nom")
    check("eski yozuvga yangi sifat qo'shiladi", hpserial.nusxa("s1e3_uz@hd")["mid"] == 7 and hpserial.nusxa("s1e3_uz")["mid"] == 8)
    hpserial._place({"mid": 9, "name": "", "cap": "", "size": 0, "dur": 0}, 1, 4, "uz", "qolda")
    check("qo'lda bog'langan (hajmsiz) pleyerga yaramaydi, chatga ketadi",
          hpserial.nusxa("s1e4_uz") is None and hpserial.source(1, 4, "uz") == (-100, 9))
    hpfilms._data["group"] = -200
    check("boshqa guruhdagi fayl pleyerda yo'q", hpserial.nusxa("s1e3_uz") is None)
    hpfilms._data["group"] = -100
    check("qismlar ro'yxati", hpserial.qismlar() == ["s1e1", "s1e2", "s1e3", "s1e4"])
    # Yangi fayl tekshiruvi adminga aytiladi
    async def soxta_tayyorla(v):
        return ["ovoz turi (Dolby)"] if v == "s1e2_en" else []
    hpserial._cfg["tayyorla"] = soxta_tayyorla
    n = len(hpserial._cfg["bot"].sent)
    await hpserial._tayyorla("s1e2_en")
    t = hpserial._cfg["bot"].sent[n:]
    check("muammoli fayl haqida bitta xabar", len(t) == 1 and "Full HD: ovoz turi (Dolby)" in t[0][1])
    hpserial._data["eps"]["s1e2_en"]["v"]["hd"] = fayl(10, "720p", h=720)
    hpserial._cfg["tayyorla"] = lambda v: _bosh()
    async def _bosh():
        return []
    await hpserial._tayyorla("s1e2_en")
    check("hammasi joyida - xabar yo'q", len(hpserial._cfg["bot"].sent) == n + 1)
    hpserial._data["eps"]["s1e2_en"]["v"] = {"fhd": fayl(5, "1080p", size=3000000000)}
    await hpserial._tayyorla("s1e2_en")
    check("katta fayl, HD yo'q - maslahat", "HD (720p)" in hpserial._cfg["bot"].sent[-1][1])
    hpserial._cfg.pop("tayyorla")
    hpserial._data["elon"] = []

    # --- /qism: fayl ma'lumoti guruhdan olinadi (egasi, 2026-12-26: hajmi noma'lum qism pleyerda ko'rinmasdi) ---
    esk, hpserial._save = hpserial._save, lambda: None
    b, javob, tay = hpserial._cfg["bot"], [], []

    async def tayyorla(v):
        tay.append(v)
        return []

    class Buyruq:
        def __init__(self, matn):
            self.text, self.from_user = matn, types.SimpleNamespace(id=42)
            self.chat = types.SimpleNamespace(id=42, type="private")
        async def answer(self, t, **kw):
            javob.append(t)
    hpserial._cfg["tayyorla"] = tayyorla
    hpserial._data["eps"].pop("s1e5_uz", None)
    x = Msg(501, 7, name="clip 480p.mp4", dur=3709)
    x.video.file_size, x.video.height, x.video.file_id = 342273388, 388, "FID"
    b.guruh[70] = x
    await hpserial.on_qism_command(Buyruq("/qism s1e5_uz 70"))
    q = hpserial._data["eps"]["s1e5_uz"]
    check("qo'lda bog'langan qismning hajmi, sifati va kaliti bor", q["mid"] == 70 and list(q["v"]) == ["sd"]
          and q["size"] == 342273388 and q["dur"] == 3709 and q["fid"] == "FID" and "Sifati" in javob[-1])
    check("uzatilgan nusxa o'sha zahoti o'chirildi", b.uzatildi == [(42, -100, 70)] and b.ochirildi == [(42, 501)])
    await asyncio.sleep(0)
    await hpserial.on_group_video(Msg(71, 7, name="Garri Potter 1-5 720p.mp4", dur=3709))
    check("keyin tashlangan boshqa sifat yoniga qo'shiladi", sorted(hpserial._data["eps"]["s1e5_uz"]["v"]) == ["hd", "sd"])
    m = b.sent[-1][1]
    check("xabarda aynan kelgan sifat va fayl nomi yozilgan", "✅ HD (720p) qabul qilindi" in m and "Garri Potter 1-5 720p.mp4" in m)
    check("shu qismning hamma nusxalari xabar raqami bilan", "👉 HD (720p)" in m and "71-xabar" in m
          and "— SD (480p) · 326 MB · 70-xabar" in m)
    await hpserial.on_group_video(Msg(72, 7, name="Garri Potter 1-5 480p.mp4", dur=3709))
    m = b.sent[-1][1]
    check("sifat almashsa eski xabar raqami ketadi", "👉 SD (480p)" in m and "72-xabar" in m and "70-xabar" not in m)
    await hpserial.on_qism_command(Buyruq("/qism s1e6_uz 999"))
    check("xabar topilmasa - avvalgidek bog'lanadi, ogohlantiradi", hpserial._data["eps"]["s1e6_uz"]["by"] == "qolda" and "⚠️" in javob[-1])
    hpserial._cfg.pop("tayyorla")
    hpserial._save = esk

    hpserial._data.update({"eps": {}, "ochiq": False})
    hpserial.load()
    check("fayldan qayta o'qiladi", "s1e1_uz" in hpserial._data["eps"] and hpserial._data["ochiq"] is True)

    print("O'tdi: %d, xato: %d" % (ok, fail))
    return fail


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(main()) else 0)
