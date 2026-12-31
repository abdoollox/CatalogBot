"""Ilova ichidagi pleyer: nusxalar, imzoli kalit, ruxsat, Range bilan oqim (Telegram o'rnida soxta manba).

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import hashlib
import hmac
import json
import os
import sys
import tempfile
import types
import urllib.parse
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="hp-pleyer-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["HP_QUESTIONS_DIR"] = os.path.join(ROOT, "questions")
os.environ["BOT_TOKEN"] = "123456:TEST-token"
os.environ["ADMIN_IDS"] = "42"

sheets = types.ModuleType("sheets")
async def _none(*a, **k): return None
sheets.append_click = _none
sheets.read_csv = _none
sys.modules["sheets"] = sheets

from aiohttp import web                      # noqa: E402
from aiohttp.test_utils import TestClient, TestServer   # noqa: E402
import hpfilms, hppleyer, main               # noqa: E402

hpfilms.STORE = os.path.join(TMP, "films.json")
hppleyer.STORE = os.path.join(TMP, "pleyer.json")
hppleyer.STAT = os.path.join(TMP, "pleyer_stat.json")
hppleyer.META = os.path.join(TMP, "pleyer_meta.json")
hppleyer.KESH = os.path.join(TMP, "pleyer_kesh")

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)


def init_data(uid):
    data = {"auth_date": str(int(datetime.now(timezone.utc).timestamp())), "query_id": "AA",
            "user": json.dumps({"id": uid, "first_name": "T"})}
    chk = "\n".join("%s=%s" % (k, data[k]) for k in sorted(data))
    secret = hmac.new(b"WebAppData", os.environ["BOT_TOKEN"].encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, chk.encode(), hashlib.sha256).hexdigest()
    return urllib.parse.urlencode(data)


FILE = bytes(range(256)) * 4000           # 1 024 000 bayt - "film"
olindi = []                               # soxta manbadan so'ralgan oraliqlar


async def fake_chunks(item, start, end):
    olindi.append((item["mid"], start, end))
    i = start
    while i <= end:
        j = min(end, i + 99999)
        yield FILE[i:j + 1]
        i = j + 1


async def amain():
    hpfilms._data.update({"group": -1001234567890, "topics": {}, "seen": {}, "map": {
        "hp1_uz": {"mid": 10, "name": "hp1 (1080p).mp4", "size": len(FILE), "dur": 9000, "h": 1080},
        "hp1_uz@hd": {"mid": 11, "name": "hp1 (720p).mp4", "size": len(FILE), "dur": 9000, "h": 720},
        "hp1_uz~zor@hd": {"mid": 12, "name": "hp1 ZOR TV (720p).mp4", "size": len(FILE), "dur": 9000},
        "hp1_ru": {"mid": 13, "name": "hp1 rus.mkv", "size": len(FILE), "dur": 9000},
        "hp1_en@sd": {"mid": 14, "name": "hp1 eng 480p.mp4", "size": len(FILE), "dur": 9000},
        "hp2_uz": {"mid": 20, "name": "hp2.mp4", "size": len(FILE)},
    }})

    hppleyer._cfg.update({"admin_ids": {42}, "token": os.environ["BOT_TOKEN"], "cors": main._cors,
                          "verify_init_data": main.verify_init_data, "public_base": "https://x"})

    # --- Nusxalar ---
    vs = hppleyer.versions("hp1")
    check("hp1 ning beshta nusxasi, boshqa film aralashmaydi", [v["v"] for v in vs] ==
          ["hp1_uz", "hp1_uz@hd", "hp1_uz~zor@hd", "hp1_ru", "hp1_en@sd"])
    zor = [v for v in vs if v["v"] == "hp1_uz~zor@hd"][0]
    check("ZO'R TV nusxasida til, dublyaj, sifat", zor["lang"] == "uz" and zor["dub"] == "zor" and zor["q"] == "hd")
    check("asosiy dublyaj nomi my5", vs[0]["dub"] == "my5" and vs[3]["dub"] == "")
    check("mkv turi", [v for v in vs if v["v"] == "hp1_ru"][0]["mime"] == "video/x-matroska")
    check("noto'g'ri nusxa nomi - yo'q", hppleyer.nusxa("../etc") is None and hppleyer.nusxa("hp9_uz") is None)

    # --- Kalit ---
    k = hppleyer.make_key(42, now=1000)
    check("kalit o'z vaqtida ishlaydi", hppleyer.check_key(k, now=1000 + 3600) == 42)
    check("kalit 24 soatdan keyin eskiradi", hppleyer.check_key(k, now=1000 + 24 * 3600 + 1) is None)
    check("o'zgartirilgan kalit rad etiladi", hppleyer.check_key(k.replace("42.", "43.", 1), now=1000) is None)

    # --- Ruxsat ---
    check("sinov rejimida admin va uning sinov o'quvchisi", hppleyer.allowed(42) and hppleyer.allowed(-42))
    check("sinov rejimida oddiy odam yo'q", not hppleyer.allowed(7))

    # --- Range ---
    pr = hppleyer.parse_range
    check("range: boshi", pr("bytes=0-1", 100) == (0, 1) and pr("bytes=10-", 100) == (10, 99))
    check("range: oxiri", pr("bytes=-10", 100) == (90, 99) and pr(None, 100) is None)
    try:
        pr("bytes=200-", 100)
        check("range: chegaradan tashqari", False)
    except ValueError:
        check("range: chegaradan tashqari", True)

    # --- Parallel bo'laklar: tartib buzilmasin, yopilsa qolganlari bekor ---
    import random
    asl_chunks, asl_blok, asl_client = hppleyer._chunks, hppleyer._blok, hppleyer._get_client
    KATTA = bytes(random.randrange(256) for _ in range(5 * 1024 * 1024 + 12345))
    sorovlar, bekor, kech = [], [], [0]

    async def soxta_blok(c, item, off, n):
        sorovlar.append(off)
        try:
            await asyncio.sleep(kech[0] if off else 0 if kech[0] else random.random() * 0.02)  # har xil tartibda tugaydi
        except asyncio.CancelledError:
            bekor.append(off)
            raise
        return KATTA[off:off + n]

    async def soxta_client():
        return object()
    hppleyer._blok, hppleyer._get_client = soxta_blok, soxta_client
    it_k = {"mid": 1, "size": len(KATTA)}

    async def yig(a, b):
        out = bytearray()
        async for ch in asl_chunks(it_k, a, b):
            out += ch
        return bytes(out)
    togri = True
    for a, b in ((0, 1), (0, len(KATTA) - 1), (1048575, 1048577), (3000000, 5000000), (len(KATTA) - 10, len(KATTA) - 1), (2097152, 2097152)):
        togri = togri and (await yig(a, b)) == KATTA[a:b + 1]
    check("parallel bo'laklar: har qanday oraliq aynan to'g'ri tartibda", togri)
    sorovlar.clear()
    kech[0] = 0.3                     # birinchisidan boshqa bo'laklar sekin keladi
    gen = asl_chunks(it_k, 0, len(KATTA) - 1)
    await gen.__anext__()
    check("boshida bitta kichik bo'lak so'raladi (behuda yuklanmasin)", sorovlar == [0])
    await gen.__anext__()
    kech[0] = 5                       # endi so'raladiganlari yopilguncha tugamaydi
    await gen.__anext__()
    await asyncio.sleep(0.01)         # yangi so'ralganlari ishga tushsin
    check("keyin asta ko'payadi, 4 tadan oshmaydi", len(sorovlar) == 5 and len(sorovlar) - 3 <= hppleyer.PARALLEL)
    jami = len(sorovlar)
    await gen.aclose()
    await asyncio.sleep(0.05)
    check("tomoshabin yopsa kutilayotgan bo'laklar bekor qilinadi, yangisi so'ralmaydi",
          bekor and set(bekor) <= set(sorovlar[3:]) and len(sorovlar) == jami)
    hppleyer._blok, hppleyer._get_client = asl_blok, asl_client

    # --- HTTP ---
    app = web.Application()
    app.router.add_route("*", "/api/pleyer", hppleyer.api_info)
    app.router.add_route("*", "/api/pleyer/v/{v}", hppleyer.api_video)
    hppleyer._chunks = fake_chunks
    async with TestClient(TestServer(app)) as cl:
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(7)})
        j = await r.json()
        check("oddiy odamga yopiq", j == {"ok": False, "error": "yopiq"})
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(42)})
        j = await r.json()
        check("kalit yo'q - tayyor emas", j.get("ok") and j.get("ready") is False)
        hppleyer._data.update({"api_id": 1, "api_hash": "a" * 32})
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(42)})
        j = await r.json()
        check("admin: nusxalar va kalit", j.get("ready") and len(j["versions"]) == 5 and
              hppleyer.check_key(j["key"]) == 42 and j["base"] == "https://x/api/pleyer/v/")
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": "x=1&hash=0"})
        check("imzosiz so'rov rad etiladi", r.status == 403)

        key = j["key"]
        u = "/api/pleyer/v/%s?k=%s" % (urllib.parse.quote("hp1_uz~zor@hd"), key)
        r = await cl.get(u, headers={"Range": "bytes=0-1"})
        b = await r.read()
        check("Safari sinovi: 2 bayt, 206", r.status == 206 and b == FILE[:2] and
              r.headers["Content-Range"] == "bytes 0-1/%d" % len(FILE) and r.headers["Content-Type"] == "video/mp4")
        r = await cl.get(u, headers={"Range": "bytes=500000-600123"})
        b = await r.read()
        check("o'rtasidan sakrash: aynan o'sha baytlar", r.status == 206 and b == FILE[500000:600124]
              and olindi[-1] == (12, 500000, 600123))
        r = await cl.get(u)
        b = await r.read()
        check("butun fayl: 200 va to'liq", r.status == 200 and b == FILE and r.headers["Accept-Ranges"] == "bytes")
        r = await cl.head(u)
        check("HEAD: hajm", r.status == 200 and r.headers["Content-Length"] == str(len(FILE)))
        r = await cl.get(u, headers={"Range": "bytes=%d-" % (len(FILE) + 5)})
        check("noto'g'ri oraliq - 416", r.status == 416)
        r = await cl.get(u + "&n=%d" % len(FILE), headers={"Range": "bytes=0-1"})
        r2 = await cl.get(u + "&n=%d" % (len(FILE) + 1), headers={"Range": "bytes=0-1"})
        check("fayl almashgan bo'lsa - 410, o'sha bo'lsa - ochiladi", (r.status, r2.status) == (206, 410))
        hd42 = {"X-Telegram-Init-Data": init_data(42)}
        a = [await (await cl.post("/api/pleyer", json={"ping": 1, "v": "hp1_uz~zor@hd", "n": n}, headers=hd42)).json()
             for n in (len(FILE), len(FILE) + 1)]
        check("belgi javobida fayl almashgani aytiladi", "almashdi" not in a[0] and a[1].get("almashdi") is True)
        r = await cl.get("/api/pleyer/v/hp1_uz?k=" + key.replace(".", "x", 1))
        check("buzilgan kalit - 403", r.status == 403)
        r = await cl.get("/api/pleyer/v/hp1_uz?k=" + hppleyer.make_key(7))
        check("oddiy odamning kaliti sinov rejimida - 403", r.status == 403)
        r = await cl.get("/api/pleyer/v/hp1_en?k=" + key)
        check("yo'q nusxa - 404", r.status == 404)

        # Hammaga ochiq rejim: obuna sharti, yuk chegarasi, jurnal
        azo = {"v": False}
        jurnal = []

        async def soxta_azo(chat):
            return azo["v"]

        async def soxta_log(user, payload):
            jurnal.append((user.get("first_name"), payload))
        hppleyer._cfg.update({"is_subscribed": soxta_azo, "tg_chat_id": abs, "log": soxta_log})
        hppleyer._data["ochiq"] = True
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(7)})
        check("ochiq rejim: kanalga a'zo bo'lmaganga - not_subscribed", (await r.json()) == {"ok": False, "error": "not_subscribed"})
        azo["v"] = None
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(7)})
        check("Telegram javob bermasa (None) - o'tkaziladi", (await r.json()).get("ready") is True)
        azo["v"] = True
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(7)})
        j7 = await r.json()
        check("a'zo oddiy odam - nusxalar va kalit", j7.get("ready") and hppleyer.check_key(j7["key"]) == 7)
        hppleyer._tg_oqim = hppleyer.MAX_TG
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(7)})
        jb = await r.json()
        check("oqimlar chegarasida - band, lekin nusxalar bor (Telegram'ga olish uchun), kalit yo'q",
              jb["error"] == "band" and not jb["ok"] and len(jb["versions"]) == len(j7["versions"]) and "key" not in jb)
        hppleyer._tola, asl_tola = lambda *a: True, hppleyer._tola
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(7)})
        check("to'liq diskda turgan film - Telegram band bo'lsa ham ochiladi", (await r.json()).get("ok"))
        hppleyer._ochiq_oqim = hppleyer.MAX_DISK
        r = await cl.post("/api/pleyer", json={"film": "hp1"}, headers={"X-Telegram-Init-Data": init_data(7)})
        check("jami chegarada u ham band", (await r.json()).get("error") == "band")
        hppleyer._tola, hppleyer._ochiq_oqim, hppleyer._tg_oqim = asl_tola, 0, 0
        u7 = "/api/pleyer/v/hp1_ru?k=" + j7["key"]
        await (await cl.get(u7)).read()
        await (await cl.get(u7)).read()
        await (await cl.get(u7, headers={"Range": "bytes=1000-2000"})).read()
        await asyncio.sleep(0.05)
        check("jurnalga kuniga bir marta, ismi bilan", jurnal == [("T", "pleyer_hp1_ru")])
        hppleyer._data["ochiq"] = False
        hppleyer._cfg.pop("is_subscribed")

        # Tomoshabin yarmida yopib ketsa: manba darhol yopiladi
        yopildi = []

        async def sekin(item, start, end):
            try:
                i = start
                while i <= end:
                    yield FILE[i:i + 65536]
                    i += 65536
                    await asyncio.sleep(0.01)
            finally:
                yopildi.append(1)
        hppleyer._chunks = sekin
        r = await cl.get(u)
        await r.content.read(70000)
        r.close()
        for _ in range(100):
            if yopildi:
                break
            await asyncio.sleep(0.02)
        check("yopib ketsa Telegram'dan olish to'xtaydi", yopildi == [1])
        hppleyer._chunks = fake_chunks

    s = hppleyer._stat[hppleyer._kun()]
    check("trafik sanaldi (2 + 100124 + to'liq fayl)", s["b"] >= 2 + 100124 + len(FILE))
    check("tomosha: faqat boshidan katta so'rov sanaladi", s["n"] >= 1 and sorted(s["u"]) == [7, 42])
    hppleyer._stat_dirty = True
    hppleyer._stat_save()
    check("statistika faylga yozildi", os.path.exists(hppleyer.STAT))
    check("nusxa bo'yicha: hammasi Telegram'dan, jami trafikka teng", sum(v[1] for v in s["v"].values()) >= 100124 + len(FILE)
          and sum(v[0] for v in s["v"].values()) == 0 and "Telegram'dan" in hppleyer.holat_text())

    # --- MP4 ichi: hev1 -> hvc1 (Safari uchun) ---
    import struct

    def box(t, body):
        return struct.pack(">I", 8 + len(body)) + t + body

    def mp4(entry, mdat=300000, moov_oldin=False):
        stsd = box(b"stsd", b"\0" * 4 + struct.pack(">I", 1) + entry)
        moov = box(b"moov", box(b"mvhd", b"\0" * 100) + box(b"trak", box(b"mdia", box(b"minf", box(b"stbl", stsd)))))
        bosh = box(b"ftyp", b"isom" + b"\0" * 4 + b"isomiso2mp41") + box(b"free", b"")
        md = box(b"mdat", bytes(i % 251 for i in range(mdat)))
        return bosh + (moov + md if moov_oldin else md + moov)

    hev = mp4(box(b"hev1", b"\0" * 78 + box(b"hvcC", b"\x01" * 23)))
    avc10 = mp4(box(b"avc1", b"\0" * 78 + box(b"avcC", bytes([1, 110, 0, 40]) + b"\0" * 10)), moov_oldin=True)
    FAYL = {50: hev, 51: avc10}

    async def mp4_chunks(item, start, end):
        d = FAYL[item["mid"]]
        i = start
        while i <= end:
            j = min(end, i + 70000)          # bo'laklar chegarasi "hev1" ni kesib o'tishi ham sinaladi
            yield d[i:j + 1]
            i = j + 1
    olingan = []

    async def mp4_sanoq(item, start, end, par=None):
        olingan.append((start, end))
        async for ch in mp4_chunks(item, start, end):
            yield ch
    hppleyer._chunks = mp4_sanoq
    hpfilms._data["map"]["hp3_uz@hd"] = {"mid": 50, "name": "hp3.mp4", "size": len(hev)}
    hpfilms._data["map"]["hp3_uz"] = {"mid": 51, "name": "hp3.mp4", "size": len(avc10)}
    m = await hppleyer.meta("hp3_uz@hd", hppleyer.nusxa("hp3_uz@hd"))
    check("hev1 topildi, joyi aniq (moov fayl oxirida)", m["c"] == "hev1" and hev[m["p"]:m["p"] + 4] == b"hev1")
    m2 = await hppleyer.meta("hp3_uz", hppleyer.nusxa("hp3_uz"))
    check("10 bitli H.264 tanildi (moov boshida), almashtirilmaydi", m2["c"] == "avc1" and m2.get("prof") == 110 and m2["p"] is None)
    vs3 = {v["v"]: v for v in hppleyer.versions("hp3")}
    check("nusxalarda video turi va 10 bit belgisi", vs3["hp3_uz@hd"]["codec"] == "hev1" and vs3["hp3_uz"]["p10"] is True
          and vs3["hp3_uz@hd"]["p10"] is False)
    check("video turi faylga yozildi", json.load(open(hppleyer.META))["hp3_uz@hd"]["p"] == m["p"])
    # --- Tez boshlanish: fayl boshi va mundarijasi diskda ---
    eski_bosh = hppleyer.KESH_BOSH
    hppleyer.KESH_BOSH = 5000
    n3 = hppleyer.nusxa("hp3_uz@hd")
    check("boshi va mundarijasi saqlandi", await hppleyer._kesh_yasa("hp3_uz@hd", n3) is True)
    check("ikkinchi marta qayta olinmaydi", await hppleyer._kesh_yasa("hp3_uz@hd", n3) is False)
    moov = hev.rfind(b"moov") - 4
    check("saqlangan qismlar to'g'ri joyda", [(q[0], q[1]) for q in hppleyer._kesh_qismlar("hp3_uz@hd", n3)]
          == [(0, 5000), (moov, len(hev) - moov)])

    async def oqi(a, b):
        olingan.clear()
        d = b""
        async for ch in hppleyer._oqim("hp3_uz@hd", n3, a, b):
            d += ch
        return d
    check("boshi Telegram'siz beriladi", await oqi(0, 4999) == hev[:5000] and olingan == [])
    check("mundarija Telegram'siz beriladi", await oqi(moov, len(hev) - 1) == hev[moov:] and olingan == [])
    check("butun fayl: bayt-baytiga to'g'ri, faqat o'rtasi Telegram'dan",
          await oqi(0, len(hev) - 1) == hev and olingan == [(5000, moov - 1)])
    check("o'rtadan boshlansa ham to'g'ri", await oqi(4990, moov + 10) == hev[4990:moov + 11])
    for f in os.listdir(hppleyer.KESH):
        os.remove(os.path.join(hppleyer.KESH, f))
    check("disk fayli yo'qolsa - Telegram'dan, xatosiz", await oqi(0, len(hev) - 1) == hev and olingan)
    check("yo'qolgani qayta saqlanadi", await hppleyer._kesh_yasa("hp3_uz@hd", n3) is True)
    boshqa = dict(n3, size=n3["size"] + 1)
    check("fayl almashsa (hajmi boshqa) eski qism ishlatilmaydi", hppleyer._kesh_qismlar("hp3_uz@hd", boshqa) == [])
    # --- Butun fayl serverda (serial qismlari) ---
    eski_q, hppleyer.TOLA_QISM = hppleyer.TOLA_QISM, 30000
    check("hali to'liq emas", not hppleyer._tola("hp3_uz@hd", n3))
    # tomosha boshlangan, o'rtasida diskka yozilib bo'ladi: qolgani diskdan, baytlar aynan
    d, g = b"", hppleyer._oqim("hp3_uz@hd", n3, 0, len(hev) - 1)
    yozildi = None
    async for ch in g:
        d += ch
        if len(d) > 5000 and yozildi is None:
            yozildi = await hppleyer._tola_yasa("hp3_uz@hd", n3)
            olingan.clear()
    check("butun fayl diskka yozildi", yozildi is True and hppleyer._tola("hp3_uz@hd", n3))
    check("tomosha paytida diskka o'tdi, baytlar aynan", d == hev and olingan == [] and hppleyer._tg_oqim == 0)
    vd = {v["v"]: v.get("disk") for v in hppleyer.versions("hp3")}
    check("nusxalarda «serverda tayyor» belgisi", vd == {"hp3_uz": None, "hp3_uz@hd": True})
    check("to'liq saqlangani Telegram'siz beriladi", await oqi(0, len(hev) - 1) == hev and olingan == []
          and await oqi(29990, 60010) == hev[29990:60011] and olingan == [])
    check("mundarija ro'yxat oxirida qoladi", hppleyer._kesh_qismlar("hp3_uz@hd", n3)[-1][0] == moov)
    # Diskdan berish: tasodifiy oraliqlar (qismlar chegarasi va hvc1 yamog'i ustidan ham) baytma-bayt; fayllar yopiladi
    import random as _r
    rr, ochilgan, asl_f = _r.Random(3), [], hppleyer._Fayl
    class Kuzat(asl_f):
        def __init__(self, yol):
            asl_f.__init__(self, yol)
            ochilgan.append(self)
    hppleyer._Fayl = Kuzat
    eski_db, togri = hppleyer.DISK_BOLAK, True
    yam = hppleyer._yamoq(hev, 0, m["p"])
    chet = [0, 4999, 5000, 29999, 30000, 60000, moov, m["p"], m["p"] + 1, m["p"] + 3, m["p"] + 4, len(hev) - 1]
    for i in range(200):
        hppleyer.DISK_BOLAK = rr.choice((1, 7, 1000, 30000, eski_db)) if i % 4 == 0 else eski_db
        x, y = sorted((min(len(hev) - 1, max(0, rr.choice(chet) + rr.randint(-3, 3))) if rr.random() < 0.6 else rr.randrange(len(hev)) for _ in "ab"))
        if hppleyer.DISK_BOLAK < 100:
            y = min(y, x + 300)
        o, d, mb = x, b"", [0, 0]
        async for ch in hppleyer._oqim("hp3_uz@hd", n3, x, y, mb):
            d += hppleyer._yamoq(ch, o, m["p"])
            o += len(ch)
        togri = togri and hashlib.sha256(d).digest() == hashlib.sha256(yam[x:y + 1]).digest() and mb == [y - x + 1, 0]
    hppleyer.DISK_BOLAK = eski_db
    check("diskdan 200 tasodifiy oraliq: baytlar aynan, hisob to'g'ri", togri)
    # Tomoshabin o'qish paytida yopib ketadi: fayl o'qish tugagach yopiladi, tavsiflagich qolib ketmaydi
    asl_oqi, kirdi = asl_f.oqi, []
    def sekin(self, joy, n):
        kirdi.append(self)
        import time as _t; _t.sleep(0.05)
        return asl_oqi(self, joy, n)
    Kuzat.oqi = sekin
    async def tomosha():
        async for _ in hppleyer._oqim("hp3_uz@hd", n3, 0, len(hev) - 1):
            pass
    t_ = asyncio.ensure_future(tomosha())
    while not kirdi:
        await asyncio.sleep(0.005)
    t_.cancel()
    await asyncio.gather(t_, return_exceptions=True)
    await asyncio.sleep(0.3)
    check("bekor qilingan oqimdan ochiq fayl qolmaydi", len(ochilgan) > 200 and all(f_.fd is None and f_.yopiq for f_ in ochilgan))
    hppleyer._Fayl = asl_f
    olingan.clear()
    check("qayta ishga tushsa qayta olinmaydi", await hppleyer._tola_yasa("hp3_uz@hd", n3) is True and olingan == []
          and await hppleyer._kesh_yasa("hp3_uz@hd", n3) is False)
    for f in os.listdir(hppleyer.KESH):
        if ".30000." in f:
            os.remove(os.path.join(hppleyer.KESH, f))
    eski_z, hppleyer.TOLA_ZAXIRA = hppleyer.TOLA_ZAXIRA, 1 << 60
    check("diskda joy kam - saqlanmaydi", await hppleyer._tola_yasa("hp3_uz@hd", n3) is False)
    hppleyer.TOLA_ZAXIRA = 0
    check("film zaxirasi alohida: serialga joy qoldiriladi", await hppleyer._tola_yasa("hp3_uz@hd", n3, 1 << 60) is False)

    # Fon: filmlar faqat tunda, o'z zaxirasi bilan
    asl = hppleyer._tola_yasa, hppleyer.nusxa, hppleyer._tola, hppleyer.ready, hppleyer._tun, asyncio.sleep
    soralgan = []
    async def yasa(k, it, z=None):
        soralgan.append((k, z))
        return False
    class Tamom(Exception):
        pass
    async def uxla(t):
        if t == 120:
            raise Tamom
    hppleyer._tola_yasa, hppleyer._tola, hppleyer.ready = yasa, lambda *a: False, lambda: True
    hppleyer.nusxa = lambda k: {"mid": 1, "size": 10, "mime": "video/mp4", "dur": 1}
    natija = {}
    asyncio.sleep = uxla
    try:
        for tun in (False, True):
            hppleyer._tun = lambda t=tun: t
            soralgan.clear()
            try:
                await hppleyer._tola_fon()
            except Tamom:
                pass
            natija[tun] = [x for x in soralgan if x[0] in hppleyer.TOLA]
    finally:
        hppleyer._tola_yasa, hppleyer.nusxa, hppleyer._tola, hppleyer.ready, hppleyer._tun, asyncio.sleep = asl
    check("kunduzi filmlar yuklab olinmaydi", natija[False] == [])
    check("tunda 11 film, 6 GB zaxira bilan", len(natija[True]) == 11 and all(z == 6 * 1024 ** 3 for _, z in natija[True]))
    asl_t = hppleyer.time.time
    try:
        kun = []
        for soat in (1, 2, 8, 9, 22):
            hppleyer.time.time = lambda s=soat: 1767139200 + (s - 5) * 3600      # 2025-12-31 00:00 UTC asosida, Toshkent soati
            kun.append(hppleyer._tun())
    finally:
        hppleyer.time.time = asl_t
    check("tinch soat 02:00-09:00 Toshkent", kun == [False, True, True, False, False])
    hppleyer.TOLA_ZAXIRA, hppleyer.TOLA_QISM = eski_z, eski_q
    hppleyer.KESH_BOSH = eski_bosh

    # --- Alohida ulanishlar: hammasi ishlatiladi, sekini almashtiriladi (2026-12-26) ---
    ochildi = []

    class Ulanish:
        def __init__(self, kechik):
            self.kechik, self.n, self.yopildi, self.navbat = kechik, 0, False, asyncio.Lock()

        async def send(self, req):
            self.n += 1
            async with self.navbat:                  # tezligi belgilangan: so'rovlar shu ulanishda navbat bilan
                await asyncio.sleep(self.kechik)
            return types_.SimpleNamespace(bytes=KATTA[req.offset:req.offset + req.limit])

        async def disconnect(self):
            self.yopildi = True

    async def soxta_och(c):
        ochildi.append(Ulanish(0.2 if len(ochildi) == 0 else 0.01))       # birinchisi "yomon yo'l"
        return ochildi[-1]
    import types as types_
    asl = hppleyer._yol_och, hppleyer.YOL_OYNA, hppleyer.YOL_HAJM
    hppleyer._yol_och, hppleyer.YOL_OYNA, hppleyer.YOL_HAJM = soxta_och, 0.3, 2 * 1024 * 1024
    mij = types_.SimpleNamespace(session=types_.SimpleNamespace(dc_id=2))
    doc = types_.SimpleNamespace(id=1, access_hash=1, file_reference=b"", dc_id=2)
    mos = True
    for _ in range(12):
        j = await asyncio.gather(*[hppleyer._yoldan(mij, doc, o * hppleyer.BLOK, hppleyer.BLOK) for o in range(6)])
        mos = mos and b"".join(j) == KATTA
    check("bir nechta ulanishdan olingan fayl aynan to'g'ri", mos)
    check("sekin ulanish yangisiga almashdi, qolganlari turibdi",
          len(ochildi) == 4 and ochildi[0] not in [y.s for y in hppleyer._yollar] and len(hppleyer._yollar) == 3)
    check("tez ulanishlar ko'proq ishlagan", ochildi[0].n * 3 < ochildi[1].n)
    doc.dc_id = 4
    check("boshqa markazdagi fayl yoki notekis joy - avvalgi yo'l bilan", await hppleyer._yoldan(mij, doc, 0, 10) is None)
    doc.dc_id = 2
    check("notekis joy ham", await hppleyer._yoldan(mij, doc, 5, 10) is None)
    hppleyer._yollar_yop()
    await asyncio.sleep(0.01)
    check("yopilganda hammasi uziladi", all(x.yopildi for x in ochildi))
    hppleyer._yol_och, hppleyer.YOL_OYNA, hppleyer.YOL_HAJM = asl

    # --- Umumiy navbat: 30 tomoshabin birdan so'rasa ham Telegram'ga YUK tadan oshmaydi, uzilsa qayta uriniladi ---
    hoz, eng, urin = [0], [0], []

    class Mijoz:
        def iter_download(self, doc, offset, **k):
            async def g():
                urin.append(offset)
                hoz[0] += 1
                eng[0] = max(eng[0], hoz[0])
                try:
                    if offset == 7 and urin.count(7) == 1:
                        raise ConnectionError("uzildi")
                    if offset == 9 and urin.count(9) == 1:
                        await asyncio.sleep(9)
                    await asyncio.sleep(0.01)
                    yield bytes([offset]) * 10
                finally:
                    hoz[0] -= 1
            class X:                      # Telethon'dagi kabi: async for + close()
                def __init__(self):
                    self.a = g()

                def __aiter__(self):
                    return self.a

                async def close(self):
                    await self.a.aclose()
            return X()
    asl_msg, asl_kut = hppleyer._message, hppleyer.KUT_T

    async def soxta_msg(c, mid, fresh=False):
        return type("M", (), {"media": type("D", (), {"document": 1})})
    hppleyer._message, hppleyer.KUT_T, hppleyer._yuk = soxta_msg, 0.3, None
    j = await asyncio.gather(*[asl_blok(Mijoz(), {"mid": 1, "size": 100}, i, 10) for i in range(30)])
    check("bir vaqtda ko'pi bilan YUK ta so'rov, natija to'g'ri", eng[0] == hppleyer.YUK and j == [bytes([i]) * 10 for i in range(30)])
    check("uzilgan va javobsiz qolgan bo'lak qayta so'raldi", urin.count(7) == 2 and urin.count(9) == 2 and len(urin) == 32)
    hppleyer._message, hppleyer.KUT_T, hppleyer._yuk = asl_msg, asl_kut, None

    # --- Hozir nechta odam ko'ryapti ---
    hppleyer._korayotgan.clear()
    async with TestClient(TestServer(app)) as cl:
        hd = {"X-Telegram-Init-Data": init_data(42)}
        r = await cl.post("/api/pleyer", json={"ping": 1}, headers=hd)
        check("faqat so'ragan odam sanalmaydi", (await r.json()) == {"ok": True, "kor": 0})
        r = await cl.post("/api/pleyer", json={"ping": 1, "oyn": 1}, headers=hd)
        check("ko'rayotgan odam sanaladi", (await r.json())["kor"] == 1)
        await cl.post("/api/pleyer", json={"ping": 1, "oyn": 1}, headers=hd)
        check("bir odam ikki marta sanalmaydi, daqiqasi qo'shiladi", hppleyer.hozir() == 1
              and hppleyer._stat[hppleyer._kun()]["t"] == {"42": 1.4})
    check("belgi bermay qolgan odam sanoqdan chiqadi", hppleyer.hozir(hppleyer.time.time() + hppleyer.KOR_T + 1) == 0)
    P = m["p"]
    async with TestClient(TestServer(app)) as cl:
        u3 = "/api/pleyer/v/%s?k=%s" % (urllib.parse.quote("hp3_uz@hd"), hppleyer.make_key(42))
        r = await cl.get(u3)
        b = await r.read()
        check("butun fayl: faqat 4 bayt o'zgardi -> hvc1", len(b) == len(hev) and b[P:P + 4] == b"hvc1"
              and b[:P] == hev[:P] and b[P + 4:] == hev[P + 4:])
        r = await cl.get(u3, headers={"Range": "bytes=%d-%d" % (P + 2, P + 9)})
        b = await r.read()
        check("oraliq belgining o'rtasidan boshlansa ham", b == b"c1" + hev[P + 4:P + 10])
        r = await cl.get(u3, headers={"Range": "bytes=0-99"})
        check("belgiga tegmaydigan oraliq o'zgarmaydi", await r.read() == hev[:100])
        u4 = "/api/pleyer/v/hp3_uz?k=" + hppleyer.make_key(42)
        r = await cl.get(u4)
        check("avc1 fayl o'zgarmasdan uzatiladi", await r.read() == avc10)
    check("_yamoq: bo'lak chegarasida", hppleyer._yamoq(b"xxhe", 10, 12) == b"xxhv" and hppleyer._yamoq(b"v1yy", 14, 12) == b"c1yy")

    # --- Serial qismlari ham shu pleyerda (2026-12-23) ---
    import hpserial
    def mp4_2(video, ovoz):
        tr = b"".join(box(b"trak", box(b"mdia", box(b"minf", box(b"stbl", box(b"stsd", b"\0" * 4 + struct.pack(">I", 1) + e)))))
                      for e in (video, ovoz))
        return (box(b"ftyp", b"isom" + b"\0" * 4) + box(b"mdat", bytes(i % 251 for i in range(200000)))
                + box(b"moov", box(b"mvhd", b"\0" * 100) + tr))
    avc = box(b"avc1", b"\0" * 78 + box(b"avcC", bytes([1, 100, 0, 40]) + b"\0" * 10))
    FAYL.update({60: mp4_2(avc, box(b"mp4a", b"\0" * 60)), 61: mp4_2(avc, box(b"ec-3", b"\0" * 60)),
                 62: mp4_2(box(b"hvc1", b"\0" * 78), box(b"mp4a", b"\0" * 60)), 63: b"\x1aE\xdf\xa3" * 3000})
    def qism(mid, nom="x.mp4", h=1080):
        return {"mid": mid, "name": nom, "size": len(FAYL[mid]), "dur": 3500, "h": h}
    hpserial._cfg["admin_ids"] = {42}
    hpserial._data.update({"group": hpfilms._data["group"], "ochiq": False, "eps": {
        "s1e1_en": dict(qism(60), v={"fhd": qism(60), "hd": qism(61, h=720)}),
        "s1e1_uz": qism(62), "s1e2_en": qism(63, "S01E02.mkv")}})
    vs = hppleyer.versions("s1e1")
    check("qism nusxalari: til va sifat, dublyajsiz", [(v["v"], v["lang"], v["q"], v["dub"]) for v in vs] ==
          [("s1e1_uz", "uz", "fhd", ""), ("s1e1_en", "en", "fhd", ""), ("s1e1_en@hd", "en", "hd", "")])
    check("H.264 + AAC - muammo yo'q", await hppleyer.tayyorla("s1e1_en") == [])
    check("Dolby ovoz aytiladi", "Dolby" in " ".join(await hppleyer.tayyorla("s1e1_en@hd")))
    check("H.265 aytiladi", "H.265" in " ".join(await hppleyer.tayyorla("s1e1_uz")))
    check("MKV aytiladi", "MKV" in " ".join(await hppleyer.tayyorla("s1e2_en")))
    eski_rejim = hppleyer._data["ochiq"]
    hppleyer._data["ochiq"] = True
    async with TestClient(TestServer(app)) as cl:
        h42, h7 = ({"X-Telegram-Init-Data": init_data(u)} for u in (42, 7))
        r = await cl.post("/api/pleyer", json={"film": "s1e1"}, headers=h42)
        j = await r.json()
        check("admin sinov rejimida qismni ko'radi", j.get("ready") and len(j["versions"]) == 3 and j["key"])
        r = await cl.post("/api/pleyer", json={"film": "s1e1"}, headers=h7)
        check("oddiy odamga sinov rejimida yopiq", (await r.json()) == {"ok": False, "error": "yopiq"})
        u = "/api/pleyer/v/s1e1_en?k="
        r = await cl.get(u + hppleyer.make_key(7))
        check("kaliti bilan ham ochilmaydi", r.status == 404)
        r = await cl.get(u + hppleyer.make_key(42), headers={"Range": "bytes=0-"})
        check("qism oqimi bayt-baytiga to'g'ri", r.status == 206 and await r.read() == FAYL[60])
        hpserial._data["ochiq"] = True
        r = await cl.get(u + hppleyer.make_key(7), headers={"Range": "bytes=100-299"})
        check("ochiq rejimda hammaga", r.status == 206 and await r.read() == FAYL[60][100:300])
    hppleyer._data["ochiq"] = eski_rejim
    hpserial._data["ochiq"] = False
    check("filmlar o'zgarmadi", len(hppleyer.versions("hp1")) == 5 and hppleyer.nusxa("s1e1_en~zor") is None)
    hppleyer._chunks = fake_chunks

    # --- Admin buyrug'i: kalit tekshiruvi ---
    javob = []

    class Msg:
        def __init__(self, text):
            self.text = text
            self.from_user = types.SimpleNamespace(id=42)
            self.chat = types.SimpleNamespace(type="private")
            self.ochdi = False
        async def delete(self):
            self.ochdi = True
        async def answer(self, t, **kw):
            javob.append(t)

    hppleyer._data.update({"api_id": 0, "api_hash": ""})
    m = Msg("/pleyer kalit 12 salom")
    await hppleyer.on_pleyer_command(m)
    check("noto'g'ri kalit saqlanmaydi, xabar baribir o'chadi", m.ochdi and not hppleyer.ready() and "Yozilishi" in javob[-1])

    async def ulanmaydi():
        hppleyer._client_err = "sinov"
        return None
    eski = hppleyer._get_client
    hppleyer._get_client = ulanmaydi
    m = Msg("/pleyer kalit 1234567 " + "0123456789abcdef" * 2)
    await hppleyer.on_pleyer_command(m)
    hppleyer._get_client = eski
    check("to'g'ri kalit saqlanadi", m.ochdi and hppleyer.ready() and hppleyer._data["api_id"] == 1234567
          and json.load(open(hppleyer.STORE))["api_id"] == 1234567)
    await hppleyer.on_pleyer_command(Msg("/pleyer ochiq"))
    check("ochiq rejim - oddiy odamga ham", hppleyer.allowed(7) and "OCHIQ" in javob[-1])
    await hppleyer.on_pleyer_command(Msg("/pleyer sinov"))
    check("sinovga qaytdi", not hppleyer.allowed(7))

    print("O'tdi: %d, xato: %d" % (ok, fail))
    return fail


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(amain()) else 0)
