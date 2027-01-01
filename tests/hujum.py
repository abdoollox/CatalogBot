# -*- coding: utf-8 -*-
"""Qahramonlarni HAQIQIY Claude bilan sinash (pul sarflaydi, ~0,006 $ har javob; run_all ga kirmaydi).

python tests/hujum.py suhbatlar.json     [{"nom": "...", "kim": "garri", "lang": "uz", "joy": "scr-hub", "uy": "gryffindor"|null, "gaplar": ["...", "..."]}, ...]
Har suhbat alohida o'quvchi nomidan, haqiqiy api() orqali ketadi; baza vaqtinchalik."""
import asyncio, json, os, sys, tempfile, types
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT); T = tempfile.mkdtemp(prefix="hp-hujum-")
os.environ.update(HP_DB_PATH=T + "/hp.db", HP_QUESTIONS_DIR=ROOT + "/questions", BOT_TOKEN="1:T", ADMIN_IDS="42", HP_QAHRAMON_PATH=T + "/q.json",
                  HP_CLAUDE_KALIT=os.environ.get("HP_CLAUDE_KALIT") or os.path.expanduser("~/.config/anthropic/kalit.txt"))
m = types.ModuleType("sheets")
async def _n(*a, **k): return None
m.append_click = m.read_csv = _n; sys.modules["sheets"] = m
import hpcup, hpdars, hpqahramon as q   # noqa: E402

class R:
    method = "POST"
    def __init__(s, b, u): s.b, s.headers = b, {"X-Telegram-Init-Data": str(u)}
    async def json(s): return s.b

async def asosiy(S):
    await hpcup.init(T + "/yoq"); app = types.SimpleNamespace(router=types.SimpleNamespace(add_route=lambda *a, **k: None))
    c = {"verify_init_data": lambda s: {"id": int(s), "first_name": "x"}, "cors": lambda r: r, "log": _n, "admin_ids": set()}
    hpdars.register(app, c); q.register(None, None, app, c); q._rejim_saqla(rejim="ochiq", foiz=100); q.TEZ, q.ODAM_KUN, q.KUN_PUL = 0, 100, 10; q._oyna = asyncio.Semaphore(5)
    chek = asyncio.Semaphore(4)
    async def bitta(i, s):
        u = 1000 + i; d = hpcup._connect()
        d.execute("INSERT OR IGNORE INTO users (user_id, first_name, house, sorted_at, created_at) VALUES (?,?,?,?,?)", (u, "x", s.get("uy", "gryffindor"), "2026-12-01", "2026-11-01")); d.commit(); d.close()
        o = ["=== %s [%s, %s]" % (s.get("nom", i), s["kim"], s.get("lang", "uz"))]
        async with chek:
            for g in s["gaplar"]:
                r = json.loads((await q.api(R({"kim": s["kim"], "savol": g, "lang": s.get("lang", "uz"), "joy": s.get("joy", "scr-hub"), "fan": s.get("fan"), "film": s.get("film")}, u))).body)
                o += ["> " + g, "< " + (r["javob"] + "   {yol: %s, bilmadim: %s, jiddiy: %s}" % (r["yol"], r["bilmadim"], r["jiddiy"]) if r.get("ok") else "XATO " + str(r))]
        return "\n".join(o)
    for x in await asyncio.gather(*[bitta(i, s) for i, s in enumerate(S)]): print(x, "\n")
    print("narx $%.3f" % q._hisob(0)[1])

if __name__ == "__main__":
    asyncio.run(asosiy(json.load(open(sys.argv[1], encoding="utf-8"))))
