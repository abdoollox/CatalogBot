# -*- coding: utf-8 -*-
"""G'oyalar bilan ishlash (hpistak): istak, qaror va jo'natish alohida, bir odamga bitta xat, qaytarib olish, ko'chirish, AI biriktirishi, avto javob.
Gemini chaqirilmaydi - o'rniga soxta javob.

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
TMP = tempfile.mkdtemp(prefix="hp-istak-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["HP_QUESTIONS_DIR"] = os.path.join(ROOT, "questions")
os.environ["HP_AI_PATH"] = os.path.join(TMP, "ai.json")
os.environ["BOT_TOKEN"] = "123456:TEST-token"
os.environ["ADMIN_IDS"] = "42"

sheets = types.ModuleType("sheets")
async def _none(*a, **k): return None
sheets.append_click = _none
sheets.read_csv = _none
sys.modules["sheets"] = sheets

import hpcup, hppochta, hpgoya as G, hpgoyaai, hphisobot, hpistak as I   # noqa: E402

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)

def xato(f, *a, **k):
    try:
        f(*a, **k)
    except I.Xato as e:
        return str(e)
    return None

asyncio.run(hpcup.init())
G._init()
hppochta._cfg.setdefault("x", 1)
c = hppochta._ulan()
for u, ism, h in [(1, "Malika Karimova", "ravenclaw"), (2, "Jasur", "gryffindor"), (3, "Kamola", None), (4, "Иван", "slytherin"), (42, "Albus Dambldor", "direktor")]:
    c.execute("INSERT OR REPLACE INTO users (user_id, first_name, house, created_at) VALUES (?,?,?,?)", (u, ism, h, "2026-10-01T00:00:00Z"))
def goya(uid, nom, til="uz", vaqt="2026-11-05T10:00:00Z", bat=None):
    k = hpcup._connect()
    try:
        i = k.execute("INSERT INTO goya (user_id, nom, batafsil, til, vaqt) VALUES (?,?,?,?,?)", (uid, nom, bat, til, vaqt)).lastrowid
        k.commit()
        return i
    finally:
        k.close()
c.commit(); c.close()
def sql(q, *a):
    k = hpcup._connect()
    try:
        r = [tuple(x) for x in k.execute(q, a)]
        k.commit()
        return r
    finally:
        k.close()
def g_holat(i): return sql("SELECT holat, javob FROM goya WHERE id=?", i)[0]
def xatlar(uid): return hppochta._royxat(uid)["items"]
def ist(i): return next(x for x in I.holat()["istaklar"] if x["id"] == i)

a1, a2, a3, a4 = goya(1, "Kitoblarni ovozli qiling"), goya(2, "Audio kitob"), goya(1, "Kitob ovozli bo'lsin"), goya(4, "Аудиокниги", "ru")
b1, b2, b3 = goya(3, "Shashka"), goya(2, "asdfgh"), goya(3, "Zo'r bot")

n = I.yukla([{"nom": "Kitoblarni ovozli qilish", "izoh": "Yo'lda eshitish", "tur": "taklif", "bolim": "Kitoblar", "ids": [a1, a2, a3, a4, 999],
              "qoralama": {"keyin": {"uz": "Yoqdi", "ru": "Нравится"}, "yolgon": {"uz": "x"}}, "tavsiya": "keyin", "sabab": "S", "shoshilinch": 0},
             {"nom": "Shashka qo'shish", "tur": "taklif", "bolim": "O'yinlar", "ids": [b1], "tavsiya": "yolgon"},
             {"nom": "Tushunarsiz", "tur": "bosh", "ids": [b2]}, {"nom": "Rahmatlar", "tur": "rahmat", "ids": [b3]}, {"nom": "Bo'sh istak", "ids": [998]}])
check("boshlang'ich ro'yxat: yo'q g'oya va bo'sh istak tashlanadi", n == 4)
check("ikkinchi marta yuklanmaydi", I.yukla([{"nom": "Yana", "ids": [a1]}]) == 0)
h = I.holat((42,))
AUD, SHA, TUS, RAH = [x["id"] for x in h["istaklar"]]
check("holat: istaklar va g'oyalar bog'langan", len(h["istaklar"]) == 4 and [g["istak"] for g in h["goyalar"]] == [AUD] * 4 + [SHA, TUS, RAH])
check("tayyor matn tozalandi, noto'g'ri tavsiya tashlandi", ist(AUD)["qoralama"] == {"keyin": {"uz": "Yoqdi", "ru": "Нравится"}} and ist(SHA)["tavsiya"] is None)

# --- qaror (hech narsa ketmaydi) va jo'natish
def yubor(istak, qaror, javob=None, kimga="yangi"):
    yid = I.belgila(istak, qaror, javob, kimga)
    I.jonat([yid])
    return yid
def kut(): return I.holat()["kutgan"]
check("bo'sh javob qaror bo'lmaydi", xato(I.belgila, AUD, "keyin", {"uz": "  "}) == "javob_bosh")
check("noto'g'ri qaror va istak", xato(I.belgila, AUD, "yangi", "x") == "qaror" and xato(I.belgila, 77, "rad", "x") == "istak_yoq")
y1 = I.belgila(AUD, "keyin", {"uz": "Yoqdi, navbatda.", "ru": "Понравилось."})
check("qaror bosilganda hech kimga hech narsa bormaydi", g_holat(a1) == ("yangi", None) and not xatlar(1) and ist(AUD)["holat"] == "yangi" and kut()[0]["goyalar"] == [a1, a2, a3, a4])
y1 = I.belgila(AUD, "rad", {"uz": "Boshqa qaror"})
check("yangi qaror eskisining o'rniga", len(kut()) == 1 and kut()[0]["holat"] == "rad")
I.bekor(y1)
check("bekor qilinsa navbatga qaytadi", not kut() and xato(I.bekor, y1) == "topilmadi" and xato(I.jonat) == "bosh")
y1 = I.belgila(AUD, "keyin", {"uz": "Yoqdi, navbatda.", "ru": "Понравилось."})
kech = goya(3, "Audio kitob kerak", vaqt="2026-11-30T10:00:00Z")
I.kochir([kech], AUD)
d = I.jonat()
check("jo'natildi: 3 odam, 4 yozuv; qarordan keyin qo'shilgan navbatda qoladi", (d["odam"], d["goya"], d["istak"]) == (3, 4, 1) and g_holat(kech)[0] == "yangi" and not kut())
check("hammasiga holat va javob, ruschasiga ruscha", [g_holat(i) for i in (a1, a2, a3, a4)] == [("keyin", "Yoqdi, navbatda.")] * 3 + [("keyin", "Понравилось.")])
x1 = xatlar(1)
check("bir odamga bitta xat, oxirgi yozgani nomidan", len(x1) == 1 and x1[0]["tur"] == "foks" and x1[0]["foks"] == {"id": a3, "istak": AUD, "nom": "Kitob ovozli bo'lsin", "holat": "keyin", "javob": "Yoqdi, navbatda."})
check("boshqa istakdagilarga xat yo'q", not xatlar(3) and len(xatlar(2)) == 1 and len(xatlar(4)) == 1)
check("istak qarori yozildi, tarixda 3 xat", ist(AUD)["holat"] == "keyin" and I.holat()["tarix"][0]["xat"] == 3 and I.holat()["tarix"][0]["oqildi"] == 0)
I.kochir([kech], SHA)
check("javob olmagani qolmasa - odam yo'q", xato(I.belgila, AUD, "keyin", "x") == "odam_yoq")

# --- qaytarib olish: o'qilgani qoladi, o'qilmagani yo'qoladi
hppochta._oqildi(2)
check("o'qilgani tarixda sanaladi", I.holat()["tarix"][0]["oqildi"] == 1)
check("qaytarish: 2 tasi qaytdi, 1 tasi o'qilgan", I.qaytar(y1) == (2, 1))
check("holatlar eski joyida, xat yo'qoldi", [g_holat(i) for i in (a1, a4)] == [("yangi", None)] * 2 and not xatlar(1) and len(xatlar(2)) == 1 and ist(AUD)["holat"] == "yangi" and not ist(AUD)["javob"])
check("ikki marta qaytmaydi", xato(I.qaytar, y1) == "topilmadi")

# --- bir nechta istak birga: bir odamga bitta xat, ichida har g'oyasi
k1 = goya(1, "Shashka kerak")
I.kochir([k1], SHA)
yA, yS, yT = I.belgila(AUD, "qabul", {"uz": "Rejaga oldik."}), I.belgila(SHA, "rad", {"uz": "Shashka yo'q."}), I.belgila(TUS, "arxiv")
n0 = sql("SELECT COUNT(*) FROM pochta")[0][0]
ko = I.korik()
check("ko'rik: aynan ketadigan xatlar, hech narsa yozilmaydi", len(ko["xatlar"]) == 4 and [q["odam"] for q in ko["qatorlar"]] == [3, 2, 1] and sql("SELECT COUNT(*) FROM pochta")[0][0] == n0 and len(kut()) == 3)
k1x = next(x["b"] for x in ko["xatlar"] if x["uid"] == 1)
I.sinov(1, (42,))
check("o'zimga sinov: faqat egasiga", [b["id"] for b in k1x] == [a3, k1] and xatlar(42)[0]["foks"]["yana"][0]["id"] == k1 and not xatlar(1) and xato(I.sinov, 999, (42,)) == "topilmadi")
n0 += 1
d = I.jonat()
x = xatlar(1)
check("xat ko'rikdagining o'zi", [x[0]["foks"]["id"], x[0]["foks"]["yana"][0]["id"]] == [b["id"] for b in k1x])
check("birga jo'natishda bir odamga bitta xat", d["odam"] == 4 and d["istak"] == 3 and sql("SELECT COUNT(*) FROM pochta")[0][0] == n0 + 4 and len(x) == 1)
check("xatda ikkala g'oyasi", x[0]["foks"]["id"] == a3 and [(b["id"], b["holat"], b["javob"]) for b in x[0]["foks"]["yana"]] == [(k1, "rad", "Shashka yo'q.")])
check("arxiv xatsiz yopildi", g_holat(b2) == ("arxiv", None) and ist(TUS)["holat"] == "arxiv" and len(xatlar(2)) == 2)
check("tarixda bitta jo'natma", len({t["jonatma"] for t in I.holat()["tarix"][:3]}) == 1)
check("bitta javobni qaytarish: xatdagi boshqa javob qoladi", I.qaytar(yA)[1] == 0 and xatlar(1)[0]["foks"] == {"id": k1, "istak": SHA, "nom": "Shashka kerak", "holat": "rad", "javob": "Shashka yo'q."}
      and g_holat(a1)[0] == "yangi" and g_holat(k1)[0] == "rad" and not xatlar(4))
I.qaytar(yS)
check("ikkinchisi ham qaytarilsa xat yo'qoladi", not xatlar(1) and not xatlar(3) and ist(SHA)["holat"] == "yangi")
# butun jo'natmani bir bosishda qaytarish
I.belgila(AUD, "qabul", {"uz": "A"}); I.belgila(SHA, "rad", {"uz": "B"})
jn = I.jonat()["jonatma"]
hppochta._oqildi(4)
check("butun jo'natma qaytadi: 3 odam qaytdi, 1 tasi o'qigan", I.qaytar(jonatma=jn) == (3, 1) and not xatlar(1) and g_holat(k1)[0] == g_holat(a1)[0] == "yangi" and len(xatlar(4)) == 1)
I.tahrir(SHA, {"tur": "nosozlik"})
I.belgila(AUD, "qabul", {"uz": "A"}); I.belgila(SHA, "javob", {"uz": "B"})
check("xatda nosozlik javobi birinchi", next(x["b"] for x in I.korik()["xatlar"] if x["uid"] == 1)[0]["id"] == k1)
for k in kut(): I.bekor(k["id"])
I.tahrir(SHA, {"tur": "taklif", "tartib": 3})
check("rejadagi tartib saqlanadi", ist(SHA)["tartib"] == 3)
I.kochir([k1], TUS); I.kochir([kech], TUS)
sql("UPDATE goya SET holat='arxiv' WHERE id IN (?,?)", k1, kech)

# --- reja: rejaga olindi -> ishda -> tayyor, hammaga ikkinchi xat
y2 = yubor(AUD, "qabul", {"uz": "Rejaga oldik."})
yangi1 = goya(3, "Kitobni eshitsam", vaqt="2026-12-01T10:00:00Z")
I.kochir([yangi1], AUD)
check("ruscha tarjimasi bo'lmasa o'zbekchasi boradi", g_holat(a4) == ("qabul", "Rejaga oldik."))
check("yangi qo'shilgan javobsiz turadi", g_holat(yangi1)[0] == "yangi")
I.tahrir(AUD, {"holat": "ishda"})
check("rejada ko'chirish xatsiz", ist(AUD)["holat"] == "ishda" and g_holat(a1)[0] == "qabul" and len(xatlar(1)) == 1)
check("rejada bo'lmagan istak ishga o'tmaydi", xato(I.tahrir, SHA, {"holat": "ishda"}) == "holat")
d = G.devor()
check("umumiy ro'yxatda bitta istak - bitta qator", len(d["stol"]) == 1 and d["stol"][0]["nom"] == "Kitoblarni ovozli qilish"
      and d["stol"][0]["ism"] == "Malika +2" and d["stol"][0]["javob"] == "Rejaga oldik." and "_n" not in d["stol"][0])
y3 = yubor(AUD, "bajarildi", {"uz": "Tayyor!"}, "hammasi")
check("tayyor bo'lganda hammaga (yangisiga ham) xat", all(g_holat(i) == ("bajarildi", "Tayyor!") for i in (a1, a2, a3, a4, yangi1)) and len(xatlar(3)) == 1 and len(xatlar(1)) == 2)
check("devorda bitta qator", len(G.devor()["devor"]) == 1 and not G.devor()["stol"] and G.devor()["devor"][0]["ism"] == "Malika +3")
check("avval keyingisini qaytarish kerak", xato(I.qaytar, y2) == "keyingisi_bor")
I.qaytar(y3)
check("tayyor qaytarildi - yana ishda", ist(AUD)["holat"] == "ishda" and g_holat(a1) == ("qabul", "Rejaga oldik.") and g_holat(yangi1)[0] == "yangi")

# --- alohida javob: bitta odamga boshqa gap, umumiy javob unga bormaydi
yangi2 = goya(4, "Yana audio", vaqt="2026-12-02T10:00:00Z")
I.kochir([yangi2], AUD)
I.belgila(AUD, "qabul", {"uz": "Umumiy"})
ya = I.belgila(AUD, "javob", {"uz": "Kamola, sizga alohida."}, [yangi1, b1])
check("alohida javob umumiydan ajraladi, begona istakdagi tanlanmaydi", sorted((k["alohida"], tuple(k["goyalar"])) for k in kut()) == [(False, (yangi2,)), (True, (yangi1,))])
I.belgila(AUD, "qabul", {"uz": "Umumiy 2"})
check("umumiy qaror alohidasiga tegmaydi", sorted((k["alohida"], tuple(k["goyalar"])) for k in kut()) == [(False, (yangi2,)), (True, (yangi1,))])
I.jonat()
check("har kimga o'z javobi, istak qarori umumiyniki, boshlangan ish orqaga qaytmaydi", g_holat(yangi1) == ("javob", "Kamola, sizga alohida.") and g_holat(yangi2) == ("qabul", "Umumiy 2") and ist(AUD)["holat"] == "ishda" and ist(AUD)["javob"] == {"uz": "Umumiy 2"})
check("o'quvchi o'z ro'yxatida ko'radi", next(g for g in G.meniki(3) if g["id"] == yangi1)["holat"] == "javob")

# --- tartibga solish
yi = I.kochir([a2], None, {"nom": "Audio kitob - alohida", "tur": "taklif"})
check("yangi istakka ajratish", ist(yi)["kim"] == "egasi" and [g["id"] for g in I.holat()["goyalar"] if g["istak"] == yi] == [a2])
I.birlashtir(yi, AUD)
check("birlashtirish", not [g for g in I.holat()["goyalar"] if g["istak"] == yi] and xato(I.birlashtir, AUD, AUD) == "ozi" and xato(I.kochir, [a2], 555) == "istak_yoq")
I.tahrir(SHA, {"nom": "Shashka o'yini", "eslatma": "Keyin ko'raman", "qoralama": {"rad": {"uz": "Hozircha yo'q"}, "qabul": ""}, "avto": 1})
s = ist(SHA)
check("tahrir va qoralama saqlanadi", (s["nom"], s["eslatma"], s["qoralama"], s["avto"]) == ("Shashka o'yini", "Keyin ko'raman", {"rad": {"uz": "Hozircha yo'q"}}, True) and xato(I.tahrir, SHA, {"nom": "a"}) == "nom")

# --- AI biriktirishi
check("kalit yo'q bo'lsa chaqirilmaydi", asyncio.run(I.moslash(True)) == 0)
hphisobot._ai_saqla("K")
yubor(SHA, "rad", {"uz": "Hozircha rejada yo'q."})
n1, n2, n3, n4, n5, n6 = goya(1, "Shashka ham bo'lsin"), goya(3, "yana shashka"), goya(2, "Kvidich"), goya(4, "Kviddich o'yini"), goya(1, "qiziq"), goya(2, "shashka yoki dama")
kirish = {}
async def soxta(matn, schema=None):
    kirish["matn"] = matn; kirish["schema"] = schema
    return {"goyalar": [{"id": n1, "istak": SHA, "ishonch": 95}, {"id": n2, "istak": SHA, "ishonch": 90},
                        {"id": n3, "istak": None, "ishonch": 90, "yangi": {"nom": "Kviddich o'yini", "izoh": "I", "tur": "taklif", "bolim": "O'yinlar", "qabul": "Rejada", "rad": None}},
                        {"id": n4, "istak": 12345, "ishonch": 90, "yangi": {"nom": "kviddich o'yini"}},
                        {"id": n5, "istak": None, "ishonch": 40}, {"id": n6, "istak": SHA, "ishonch": 50}, {"id": 9999, "istak": SHA, "ishonch": 99}]}
hpgoyaai._gemini = soxta
son = asyncio.run(I.moslash(True))
hh = {g["id"]: g for g in I.holat()["goyalar"]}
kv = hh[n3]["istak"]
check("AI: 5 tasi biriktirildi, nomsiz yangi istak ochilmadi", son == 5 and hh[n5]["istak"] is None and hh[n1]["istak"] == hh[n6]["istak"] == SHA)
check("bir xil nomli yangi istak bitta", kv == hh[n4]["istak"] and ist(kv)["qoralama"] == {"qabul": {"uz": "Rejada"}} and ist(kv)["kim"] == "ai")
check("AI ga ism, username, id yuborilmaydi", "Malika" not in kirish["matn"] and "user" not in kirish["matn"].split("{", 1)[1] and kirish["schema"] is I.SCHEMA)
check("avto javob: yangi odamga ketdi", g_holat(n1) == ("rad", "Hozircha rejada yo'q.") and any(x["foks"]["id"] == n1 for x in xatlar(1)))
check("avto javob: shu javobni olgan odamga takror xat yo'q", g_holat(n2)[0] == "rad" and not any(x["foks"]["id"] == n2 for x in xatlar(3)))
check("AI ishonmagani navbatda qoladi", g_holat(n6)[0] == "yangi" and hh[n6]["shubha"])
check("avto yuborish istak qarorini o'zgartirmaydi, tarixda belgili", ist(SHA)["holat"] == "rad" and I.holat()["tarix"][0]["avto"])
# --- tekshiruvda topilgan holatlar (2026-12-29)
yubor(kv, "qabul", {"uz": "Kviddich rejada."})
o7 = goya(1, "kviddich bo'lsin")
async def egasi_oldin(matn, schema=None):        # AI javobini kutib turganda egasi o'zi hal qilib qo'ydi
    I.kochir([o7], RAH); yubor(RAH, "javob", {"uz": "O'zim javob berdim"}, [o7])
    return {"goyalar": [{"id": o7, "istak": SHA, "ishonch": 99}]}
hpgoyaai._gemini = egasi_oldin
n0 = len(xatlar(1))
asyncio.run(I.moslash(True))
check("AI egasining ishi ustidan yozmaydi", next(g for g in I.holat()["goyalar"] if g["id"] == o7)["istak"] == RAH and g_holat(o7) == ("javob", "O'zim javob berdim") and len(xatlar(1)) == n0 + 1)
o8 = goya(4, "shashka chiqaring", "uz")
async def aniq_sha(matn, schema=None): return {"goyalar": [{"id": o8, "istak": SHA, "ishonch": 99}]}
hpgoyaai._gemini = aniq_sha
kq = I.belgila(SHA, "qabul", {"uz": "Fikrimdan qaytdim."}, "hammasi")
asyncio.run(I.moslash(True))
check("yangi qaror kutayotgan bo'lsa eski avto javob ketmaydi", g_holat(o8)[0] == "yangi")
I.bekor(kq)
I.kochir([o8], RAH)
sql("DELETE FROM goya_istak WHERE goya_id=?", o8)
yubor(SHA, "keyin", {"uz": "Sizga alohida"}, [n6])               # 2-odam shu istakda BOSHQA javob olgan
o9 = goya(2, "yana shashka kerak")
async def ikkisi(matn, schema=None): return {"goyalar": [{"id": o8, "istak": SHA, "ishonch": 99}, {"id": o9, "istak": SHA, "ishonch": 99}]}
hpgoyaai._gemini = ikkisi
asyncio.run(I.moslash(True))
check("avto: boshqa javob olgan odamga umumiy javob boradi", g_holat(o9)[0] == "rad" and any(x["foks"]["id"] == o9 for x in xatlar(2)))
asl = next(x for x in I.holat()["tarix"] if x["istak"] == SHA and not x["alohida"] and not x["qaytdi"])["id"]
I.qaytar(asl)
check("umumiy javob qaytarilsa shu matnli avto xatlar ham qaytadi", g_holat(o9)[0] == g_holat(o8)[0] == g_holat(n1)[0] == "yangi" and g_holat(n6)[0] == "keyin" and ist(SHA)["holat"] == "yangi" and not any(x["foks"]["id"] == o9 for x in xatlar(2)))
# zanjir: 1-javob qaytarilsa ham keyingi umumiy javob kuchda qoladi
e1 = yubor(SHA, "rad", {"uz": "Yo'q"})
o10 = goya(3, "shashka!!"); I.kochir([o10], SHA)
e2 = yubor(SHA, "qabul", {"uz": "Endi rejada"})
I.qaytar(e1)
check("oldingi javob qaytarilsa oxirgi qaror kuchda", ist(SHA)["holat"] == "qabul" and ist(SHA)["javob"] == {"uz": "Endi rejada"} and g_holat(o10)[0] == "qabul")
# birlashtirish: va'da yo'qolmaydi, har xil qaror aralashmaydi, kutayotgan qaror osilib qolmaydi
I.tahrir(SHA, {"holat": "ishda", "eslatma": "muhim"})
bo = I.kochir([goya(1, "Stol o'yinlari")], None, {"nom": "Stol o'yinlari"})
I.birlashtir(SHA, bo)
check("hal qilingan istak qo'shilsa qarori ham o'tadi", (ist(bo)["holat"], ist(bo)["javob"], ist(bo)["eslatma"]) == ("ishda", {"uz": "Endi rejada"}, "muhim") and ist(SHA)["holat"] == "yangi" and not ist(SHA)["avto"])
check("Direktor xonasida bitta qator", [x["nom"] for x in G.devor()["stol"]].count("Stol o'yinlari") == 1)
o11 = goya(3, "Kichik istak"); b1i = I.kochir([o11], None, {"nom": "Kichik istak"})
b2i = I.kochir([goya(1, "Kattaroq")], None, {"nom": "Kattaroq"})
I.belgila(b1i, "rad", {"uz": "Yo'q"})
check("kutayotgan qaror birlashtirilganda bekor bo'ladi va aytiladi", I.birlashtir(b1i, b2i) == 1 and not kut() and xato(I.jonat) == "bosh")
I.belgila(b2i, "rad", {"uz": "Yo'q"}); I.kochir([o11], kv)
check("ko'chirilgan yozuv eski qarordan chiqadi", o11 not in kut()[0]["goyalar"] and len(kut()) == 1)
I.jonat()
check("har xil qarorli istaklar qo'shilmaydi", xato(I.birlashtir, b2i, bo) == "ikki_qaror" and ist(bo)["holat"] == "ishda")
# alohida javob hammaga ko'rinmaydi
o12 = goya(2, "Menga alohida"); b3i = I.kochir([o12], None, {"nom": "Alohida istak"})
yubor(b3i, "qabul", {"uz": "Jasur, faqat sizga aytaman"}, [o12])
check("alohida javob matni Direktor xonasida ko'rinmaydi", all("faqat sizga" not in x["javob"] for x in G.devor()["stol"]))
# qaytarib olinganda qaror matni bilan yuborilmagan holatda qoladi; umumiy xat alohida javob olganga bormaydi
p1, p2 = goya(1, "Portret gapirsin"), goya(2, "gapiradigan portret"); po = I.kochir([p1, p2], None, {"nom": "gapiradigan portretlar"})
check("yangi istak nomi bosh harf bilan", ist(po)["nom"] == "Gapiradigan portretlar")
I.belgila(po, "rad", {"uz": "Umumiy yo'q"}); I.belgila(po, "qabul", {"uz": "Sizga ha"}, [p2])
jn = I.jonat()["jonatma"]
check("jo'natma bo'yicha odam soni", I.holat()["jonatmalar"][str(jn)] == {"odam": 2, "oqildi": 0})
I.belgila(po, "keyin", {"uz": "Yana xat"}, "hammasi")
check("«Yana xat» alohida javob olgan odamga bormaydi", [k["goyalar"] for k in kut()] == [[p1]])
I.bekor(kut()[0]["id"])
I.belgila(po, "bajarildi", {"uz": "Tayyor"}, "hammasi")
check("«Tayyor» hammaga boradi", kut()[0]["goyalar"] == [p1, p2])
I.bekor(kut()[0]["id"])
I.qaytar(jonatma=jn, tikla=True)
k = sorted(kut(), key=lambda x: x["alohida"])
check("qaytarilgan qarorlar matni bilan yuborilmagan holatda", [(x["holat"], x["javob"]["uz"], x["goyalar"]) for x in k] == [("rad", "Umumiy yo'q", [p1]), ("qabul", "Sizga ha", [p2])] and g_holat(p1)[0] == g_holat(p2)[0] == "yangi")
check("ko'rikdan keyin o'zgargan bo'lsa yuborilmaydi", xato(I.jonat, [k[0]["id"], 987654]) == "ozgargan" and len(kut()) == 2)
I.jonat([x["id"] for x in k])
check("tuzatib qayta yuborildi", g_holat(p1)[0] == "rad" and g_holat(p2)[0] == "qabul" and not kut())
# matni tuzatilganda odamlar ro'yxati o'zgarmaydi; ko'chirilgan yozuv qaytarilgan qarorni osiltirib qo'ymaydi
z1, z2 = goya(1, "Zinapoya"), goya(2, "zinapoya 2"); zo = I.kochir([z1, z2], None, {"nom": "Zinapoyalar"})
I.belgila(zo, "rad", {"uz": "Birinchi"}); z3 = goya(3, "zinapoya 3"); I.kochir([z3], zo)
I.belgila(zo, "keyin", {"uz": "Tuzatilgan"}, "kutgan")
check("tuzatish faqat o'sha qarordagilarga", [(k["holat"], k["javob"]["uz"], k["goyalar"]) for k in kut()] == [("keyin", "Tuzatilgan", [z1, z2])])
I.belgila(zo, "keyin", {"uz": "Tuzatilgan"})
check("tasdiqlansa yangi odam ham kiradi", kut()[0]["goyalar"] == [z1, z2, z3])
I.bekor(kut()[0]["id"])
check("bekor bo'lgan qarorni tuzatib bo'lmaydi", xato(I.belgila, zo, "rad", {"uz": "a"}, "kutgan") == "odam_yoq")
y1 = goya(1, "Yakka o'zi"); yo = I.kochir([y1], None, {"nom": "Yakka o'zi"}); jy = I.belgila(yo, "rad", {"uz": "Yo'q"}); I.jonat([jy])
I.kochir([y1], zo); I.qaytar(yid=jy, tikla=True)
check("ko'chirilgan yozuvning qaytarilgan qarori osilib qolmaydi", not kut() and g_holat(y1)[0] == "yangi" and not I.korik()["qatorlar"])
# nosozlik Direktor xonasida ko'rinmaydi, muallifida va xatida «nosozlik» belgisi bilan turadi
b9 = goya(1, "Tugma bosilmayapti"); bi = I.kochir([b9], None, {"nom": "Tugma bosilmayapti", "tur": "taklif"})
yubor(bi, "qabul", {"uz": "Qaraymiz"})
check("g'oya ro'yxatda", "Tugma bosilmayapti" in [x["nom"] for x in G.devor()["stol"]])
I.tahrir(bi, {"tur": "nosozlik"})
check("nosozlikka o'tkazilsa ro'yxatdan chiqadi", "Tugma bosilmayapti" not in [x["nom"] for x in G.devor()["stol"]] and next(x for x in G.meniki(1) if x["id"] == b9).get("tur") == "nosozlik")
I.belgila(bi, "bajarildi", {"uz": "Tuzatdik"}, "hammasi"); I.jonat()
fx = [y for x in xatlar(1) for y in [x["foks"]] + (x["foks"].get("yana") or []) if y["id"] == b9 and y["holat"] == "bajarildi"]
check("tuzatildi: xatda belgisi bor, devorda yo'q", len(fx) == 1 and fx[0]["tur"] == "nosozlik" and "Tugma bosilmayapti" not in [x["nom"] for x in G.devor()["devor"]])
check("oddiy g'oyada belgi yo'q", all("tur" not in x for x in G.meniki(1) if x["id"] != b9))
I._ai["keyin"] = 0

async def yiqil(matn, schema=None): raise RuntimeError("429")
hpgoyaai._gemini = yiqil
check("AI yiqilsa g'oya joyida, xato ko'rinadi, keyinroq qayta urinadi", asyncio.run(I.moslash(True)) == 0 and I._ai["xato"] == "429" and I._ai["keyin"] > 0 and not I._ai["ish"])
hpgoyaai._gemini = soxta
check("kutish vaqtida o'zi urinmaydi", asyncio.run(I.moslash()) == 0)

# --- panel manzili
class Req:
    def __init__(self, body, tok="t", method="POST"):
        self.method = method; self._b = body; self.headers = {"X-Dash-Token": tok}
    async def json(self): return self._b
I._cfg.update({"cors": lambda r: r, "dash_ok": lambda r: r.headers.get("X-Dash-Token") == "t", "admin_ids": (42,)})
def sorov(b, tok="t"):
    r = asyncio.run(I.api(Req(b, tok)))
    return r.status, json.loads(r.body)
check("kalitsiz 403", sorov({}, "yomon")[0] == 403)
st, d = sorov({})
check("to'liq holat", st == 200 and d["ok"] and len(d["goyalar"]) == sql("SELECT COUNT(*) FROM goya")[0][0] and d["ai"]["kalit"] is True)
st, d = sorov({"op": "belgila", "istak": RAH, "qaror": "javob", "javob": {"uz": "Rahmat!"}, "avto": True})
yR = d["belgi"]
check("qaror va avto birga", st == 200 and [k["id"] for k in d["kutgan"]] == [yR] and next(i for i in d["istaklar"] if i["id"] == RAH)["avto"] and g_holat(b3)[0] == "yangi")
st, d = sorov({"op": "jonat"})
check("jo'natish", st == 200 and d["odam"] == 1 and not d["kutgan"] and g_holat(b3)[0] == "javob")
st, d = sorov({"op": "qaytar", "yubor": yR})
check("qaytarish avto ni ham o'chiradi", st == 200 and d["qaytgan"] == 1 and len(d["kutgan"]) == 1 and not next(i for i in d["istaklar"] if i["id"] == RAH)["avto"])
check("xato so'rovlar 400", [sorov(b)[0] for b in ({"op": "yoq"}, {"op": "belgila", "istak": "a", "qaror": "rad", "javob": "x"}, {"op": "kochir", "goyalar": 5}, {"op": "belgila", "istak": None, "qaror": "rad", "javob": "x"}, [1])] == [400, 400, 400, 400, 200])

print("O'tdi: %d, xato: %d" % (ok, fail))
sys.exit(1 if fail else 0)
