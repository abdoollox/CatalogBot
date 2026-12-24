# -*- coding: utf-8 -*-
"""Kuzatuv panelidagi "Arxiv" bo'limi: bazada qaysi fayl bor (egasi, 2026-12-23).

GET /api/arxiv (X-Dash-Token) - filmlar, serial qismlari, albomlar va kitoblarning BORLARI.
Nimalar bo'lishi mumkinligi (rasmiy versiyalar, tillar, dublyajlar) ro'yxati panelning o'zida
(dash/index.html, ARX_*) - bu yerda faqat fayllar. Xabar raqamlari va guruh id si berilmaydi.
"""

import logging
import re

from aiohttp import web

import hpfilms
import hpkitob
import hpmusic
import hpserial

_cfg = {}
_QISM = re.compile(r"\[\s*(\d)\s*\]")
_4K = re.compile(r"2160p|(?<![0-9a-z])4k(?![0-9a-z])|ultra\s*hd|(?<![a-z])uhd(?![a-z])", re.I)


def _til(it):
    """Mavzusi noma'lum eski videoning tili: nomida yozilmagan bo'lsa - alifbosidan."""
    text = "%s\n%s" % (it.get("name") or "", it.get("cap") or "")
    til = hpfilms.lang_of(text) or it.get("tl")
    if til:
        return til
    nom = it.get("name") or it.get("cap") or ""
    if re.search(r"[а-яё]", nom, re.I):
        return "ru"
    return "uz" if re.search(r"garri|fantastik|maxluq", nom, re.I) else "en"


def filmlar():
    """[{film, lang, dub, v, q, size, dur, parts}]. v: teatr | ext | 3d | imax | ochiq; parts > 1 - bo'laklangan."""
    out, bor = [], set()
    for k, it in hpfilms._data["map"].items():
        m = re.match(r"^((?:hp|fb)\d)_(uz|ru|en)(?:~(\w+))?(?:@(\w+))?$", k)
        if not m:
            continue
        bor.add(int(it["mid"]))
        out.append({"film": m.group(1), "lang": m.group(2),
                    "dub": (m.group(3) or hpfilms.ASOSIY_DUB) if m.group(2) == "uz" else None,
                    "v": hpfilms.versiya_of(it) or "teatr", "q": m.group(4) or "fhd",
                    "size": int(it.get("size") or 0), "dur": int(it.get("dur") or 0), "parts": 1})
    # Botda ishlatilmaydigan, lekin arxivda turgan nusxalar: 4K, qismli, uzaytirilgan
    guruh = {}
    for it in hpfilms._data["seen"].values():
        if int(it["mid"]) in bor or not hpfilms._skip(it):
            continue
        text = "%s\n%s" % (it.get("name") or "", it.get("cap") or "")
        # "[2]" - bo'lak raqami, film raqami emas ("Deathly Hallows Part 1 [2]" 8-film bo'lib qolmasin)
        film = hpfilms.film_of(_QISM.sub(" ", text))
        if not film:
            continue
        lang = _til(it)
        kalit = (film, lang, hpfilms.dub_of(it) if lang == "uz" else None,
                 hpfilms.versiya_of(it) or "teatr", "4k" if _4K.search(text) else hpfilms.quality_of(it))
        q = _QISM.search(text)
        guruh.setdefault(kalit, {})[q.group(1) if q else "0"] = it      # bir qism qayta tashlansa - oxirgisi
    for (film, lang, dub, v, q), its in guruh.items():
        its = [its["0"]] if "0" in its else list(its.values())          # butun fayl bo'lsa bo'laklar kerak emas
        butun = len(its) == 1 and not _QISM.search("%s\n%s" % (its[0].get("name") or "", its[0].get("cap") or ""))
        out.append({"film": film, "lang": lang, "dub": dub, "v": v, "q": q,
                    "size": sum(int(x.get("size") or 0) for x in its),
                    "dur": sum(int(x.get("dur") or 0) for x in its), "parts": 1 if butun else max(2, len(its))})
    return out


def qismlar():
    out = []
    for k, it in hpserial._data["eps"].items():
        p = hpserial.parse_key(k)
        if not p:
            continue
        for q, x in (it.get("v") or {hpfilms.quality_of(it): it}).items():
            out.append({"s": p[0], "e": p[1], "lang": p[2], "q": q, "size": int(x.get("size") or 0)})
    return out


def albomlar():
    return [{"id": a, "n": len(t), "size": sum(int(x.get("s") or 0) for x in t)}
            for a, t in ((a, hpmusic.tracks(a)) for a in hpmusic.ORDER) if t]


def kitoblar():
    out = []
    for k, fmts in hpkitob._data["books"].items():
        p = hpkitob.parse_key(k)
        if p:
            out += [{"id": p[0], "lang": p[1], "fmt": f, "size": int(it.get("size") or 0)} for f, it in fmts.items()]
    return out


async def api_arxiv(request):
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))
    if not _cfg["dash_ok"](request):
        return cors(web.json_response({"ok": False, "error": "bad_token"}, status=403))
    return cors(web.json_response({"ok": True, "films": filmlar(), "eps": qismlar(),
                                   "albums": albomlar(), "books": kitoblar()}))


def register(app, cfg):
    """cfg: cors, dash_ok."""
    _cfg.update(cfg)
    app.router.add_route("*", "/api/arxiv", api_arxiv)
    logging.info("Arxiv xaritasi ulandi")
