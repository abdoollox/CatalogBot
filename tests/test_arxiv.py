"""Paneldagi "Arxiv" bo'limi: qaysi fayl bor; uzaytirilgan / IMAX nusxa teatr nusxasining o'rnini egallamaydi.

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="hp-arxiv-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["BOT_TOKEN"] = "123456:TEST-token"
os.environ["ADMIN_IDS"] = "42"

from aiohttp import web   # noqa: E402
import hparxiv, hpfilms, hpkitob, hpmusic, hpserial   # noqa: E402

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)

def V(mid, name, cap="", tl=None, size=1000, dur=60, h=0):
    return {"mid": mid, "name": name, "cap": cap, "tl": tl, "size": size, "dur": dur, "h": h}

hammasi = [
    V(1, "Harry Potter and the Philosopher's Stone (2001)(1080p).mp4", tl="en"),
    V(2, "Harry_Potter_and_the_Philosopher's_Stone_Extended_1080p.mp4", tl="en"),
    V(3, "Garri Potter va Hikmatlar Toshi (720p).mp4", tl="uz"),
    V(4, "Garri Potter va Hikmatlar Toshi ZO'R TV (1080p).mp4", tl="uz"),
    V(5, "Harry_Potter_And_The_Chamber_Of_Secrets_2002_2160p_4K.mp4", "Chamber of Secrets [1]", size=400),
    V(6, "Harry_Potter_And_The_Chamber_Of_Secrets_2002_2160p_4K.mp4", "Chamber of Secrets [2]", size=300),
    V(7, "Harry Potter and the Goblet of Fire IMAX 1080p.mp4", tl="en"),
    V(10, "Harry_Potter_And_The_Deathly_Hallows_Part_1_2010_2160p_4K_BluRay.mp4", "🎬 Harry Potter and the Deathly Hallows Part 1 [1]", size=30, dur=4),
    V(11, "Harry_Potter_And_The_Deathly_Hallows_Part_1_2010_2160p_4K_BluRay.mp4", "🎬 Harry Potter and the Deathly Hallows Part 1 [2]", size=20, dur=3),
    V(8, "Гарри Поттер и Кубок Огня расширенная версия 1080p.mp4", tl="ru"),
]
hpfilms._data.update(group=-100, topics={}, map={}, empty=[], seen={str(x["mid"]): x for x in hammasi})
hpfilms.rebuild()

check("teatr nusxasi o'z o'rnida", hpfilms.source("hp1", "en") == (-100, 1))
check("uzaytirilgan nusxa botga bog'lanmaydi", all(x["mid"] != 2 for x in hpfilms._data["map"].values()))
check("IMAX bog'lanmaydi", hpfilms.source("hp4", "en") is None)
check("oddiy nom versiya emas", hpfilms.versiya_of(hammasi[0]) is None)
check("3D alohida versiya", hpfilms.versiya_of(V(9, "Harry_Potter_Deathly_Hallows_Part_2_3D_1080p.mp4")) == "3d")
check("Half-SBS ham 3D", hpfilms.versiya_of(V(9, "Fantastic Beasts 2016 1080p Half-SBS.mp4")) == "3d")
check("Open Matte alohida", hpfilms.versiya_of(V(9, "Goblet.of.Fire.Open.Matte.1080p.mkv")) == "ochiq")
check("kodek nomi 3D emas", hpfilms.versiya_of(V(9, "Harry Potter x264 A3D1 (2001)(1080p).mp4")) is None)
check("Maksimus kabi so'z IMAX emas", hpfilms.versiya_of(V(9, "Climax.mp4")) is None)

F = {(x["film"], x["v"], x["lang"], x["dub"], x["q"]): x for x in hparxiv.filmlar()}
check("inglizcha Full HD", ("hp1", "teatr", "en", None, "fhd") in F)
check("uzaytirilgan ko'rinadi", ("hp1", "ext", "en", None, "fhd") in F)
check("o'zbekcha HD, MY5", ("hp1", "teatr", "uz", "my5", "hd") in F)
check("ZO'R TV alohida", ("hp1", "teatr", "uz", "zor", "fhd") in F)
k4 = F.get(("hp2", "teatr", "en", None, "4k"))
check("4K ikki qism bitta yozuv", k4 and k4["parts"] == 2 and k4["size"] == 700)
k7 = F.get(("hp7", "teatr", "en", None, "4k"))
check("Part 1 [2] - 7-filmning ikkinchi bo'lagi", k7 and k7["size"] == 50 and k7["dur"] == 7 and not any(x[0] == "hp8" for x in F))
check("IMAX ko'rinadi", ("hp4", "imax", "en", None, "fhd") in F)
check("ruscha uzaytirilgan", ("hp4", "ext", "ru", None, "fhd") in F)
check("ortiqcha yozuv yo'q", len(F) == 8)

hpserial._data["eps"] = {"s1e1_en": {"mid": 9, "name": "x", "cap": "", "size": 5, "h": 1080,
                                     "v": {"fhd": {"size": 5}, "hd": {"size": 3}}}}
check("serial sifatlari", sorted(x["q"] for x in hparxiv.qismlar()) == ["fhd", "hd"])
hpkitob._data["books"] = {"kt1_uz": {"pdf": {"size": 7}}}
check("kitob", hparxiv.kitoblar() == [{"id": "kt1", "lang": "uz", "fmt": "pdf", "size": 7}])
hpmusic.tracks = lambda a: [{"s": 2}, {"s": 3}] if a == "hp1" else []
check("albom", hparxiv.albomlar() == [{"id": "hp1", "n": 2, "size": 5}])

def sorov(kalit):
    hparxiv._cfg.update(cors=lambda r: r, dash_ok=lambda r: r.headers.get("X-Dash-Token") == "k")
    return asyncio.run(hparxiv.api_arxiv(types.SimpleNamespace(method="GET", headers={"X-Dash-Token": kalit})))
check("kalitsiz berilmaydi", sorov("").status == 403)
j = json.loads(sorov("k").text)
check("javob to'liq", j["ok"] and len(j["films"]) == 8 and j["books"] and j["albums"] and j["eps"])
check("xabar raqami va guruh chiqmaydi", "mid" not in json.dumps(j) and "-100" not in json.dumps(j))

print("Natija: %d ok, %d xato" % (ok, fail))
sys.exit(1 if fail else 0)
