"""Kuzatuv panelining chat javobi (hpchatstat): bo'laklab siqilgan JSON - to'g'ri, to'liq, keshlanadi.

Ishga tushirish (CatalogBot papkasida):  python tests/run_all.py
"""
import asyncio
import gzip
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="hp-chatstat-")
os.environ["HP_DB_PATH"] = os.path.join(TMP, "hp.db")
os.environ["HP_QUESTIONS_DIR"] = os.path.join(ROOT, "questions")
os.environ["BOT_TOKEN"] = "123456:TEST-token"

import hpcup, hpchatstat as C   # noqa: E402

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("XATO:", name)


def req(gz=True, token="1"):
    return types.SimpleNamespace(method="GET", headers={"Accept-Encoding": "gzip, br" if gz else "", "X-Dash-Token": token})


async def amain():
    await hpcup.init(os.path.join(TMP, "yoq.json"))
    app = types.SimpleNamespace(router=types.SimpleNamespace(add_route=lambda *a, **k: None))
    C.register(app, {"cors": lambda r: r, "dash_ok": lambda r: r.headers["X-Dash-Token"] == "1"})
    check("kalitsiz - 403", (await C.api_panel(req(token="x"))).status == 403)
    d = json.loads(gzip.decompress((await C.api_panel(req())).body))
    check("bo'sh chat", d["ok"] and d["msgs"] == [] and d["users"] == {})

    C.BOLAK = 7                                  # bo'laklar chegarasi ham sinalsin
    c = hpcup._connect()
    c.execute("INSERT INTO users (user_id, first_name, username, house, created_at) VALUES (1,'Garri «ў» \"x\"','garri','gryffindor','x')")
    for i in range(1, 31):
        c.execute("INSERT INTO chat_messages (house, user_id, message, created_at, deleted, rev) VALUES (?,1,?,'2026-12-01',?,?)",
                  ("dm:1:2" if i % 5 == 0 else "global", "Salom 🦉 %d\n\"q\"" % i, int(i == 3), i))
    c.execute("INSERT INTO chat_messages (house, user_id, message, created_at, rev) VALUES ('global',-1,'sinov','x',31)")
    c.commit(); c.close()
    C._yoz(5, 2)
    d2 = json.loads(gzip.decompress((await C.api_panel(req())).body))
    check("bir daqiqa ichida keshdan", d2 == d)
    C._kesh["vaqt"] -= C.KESH + 1
    yasaldi, asl = [], C._yig
    C._yig = lambda: yasaldi.append(1) or asl()
    r1, r2 = await asyncio.gather(C.api_panel(req()), C.api_panel(req(gz=False)))
    C._yig = asl
    d = json.loads(gzip.decompress(r1.body))
    check("bir vaqtda ikki so'rov - bitta quruvchi, javoblar bir xil", yasaldi == [1] and json.loads(r2.body) == d
          and r1.headers["Content-Encoding"] == "gzip" and "Content-Encoding" not in r2.headers)
    check("hamma xabarlar tartib bilan, sinov o'quvchisisiz", [m[0] for m in d["msgs"]] == list(range(1, 31)))
    check("matn aynan; shaxsiy va o'chirilgan xabar matni yo'q", d["msgs"][0][7] == "Salom 🦉 1\n\"q\"" and d["msgs"][4][7] is None
          and d["msgs"][4][2] == "dm" and d["msgs"][2][7] is None and d["msgs"][2][5] == 1)
    check("odamlar va onlayn tarixi", d["users"]["1"] == ['Garri «ў» "x"', "garri", "gryffindor"] and d["online"][0][1:] == [5, 2] and d["houses"] == {"gryffindor": 1})
    check("keshda faqat siqilgan baytlar", isinstance(C._kesh["javob"], bytes))

    print("Chat paneli: %d ta tekshiruv o'tdi, %d ta xato" % (ok, fail))
    return fail


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(amain()) else 0)
