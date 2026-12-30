"""Chat monitoringi — kuzatuv panelining "Chat" bo'limi uchun.

GET /api/chatpanel (X-Dash-Token) - chatdagi barcha xabarlar (Katta zal va
fakultet xonalari MATNI bilan; shaxsiy yozishmalarning faqat vaqti va kimligi,
matni yuborilmaydi), reaksiyalar soni, kim qaysi xonani ochgani, fakultetlar
a'zolari soni va onlayn tarixi.

Onlayn: /api/presence va chat so'rovlari faqat xotirada turadi. Bu modul har
5 daqiqada "so'nggi 5 daqiqada ilovada bo'lganlar" va "chatni ochganlar" sonini
`onlayn_log` jadvaliga yozib boradi - panel grafigi shundan chiziladi.
O'chirilgan xabarning matni ham yuborilmaydi (egasi uni o'chirgan).
"""
import json
import time
import zlib
import asyncio
import logging
import threading

from aiohttp import web

import hpcup
import hphovuz

ORALIQ = 300               # onlayn o'lchovi har 5 daqiqada
SAQLASH_KUN = 120          # onlayn tarixi shuncha kun saqlanadi
KESH = 60                  # panel javobi shuncha soniya keshlanadi
_cfg = {}
BOLAK = 2000               # panel javobi xabarlarni shuncha qatordan yozadi
_kesh = {"vaqt": 0.0, "javob": None}     # javob - tayyor gzip baytlari
_qulf = None
_sxemali = set()           # jadvali yaratilgan bazalar
_sxema_qulf = threading.Lock()


def _ulan():
    """Ulanish. Jadval har baza uchun bir marta yaratiladi, har chaqiruvda emas."""
    conn = hpcup._connect()
    if hpcup.DB_PATH not in _sxemali:
        with _sxema_qulf:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS onlayn_log ("
                " vaqt TEXT PRIMARY KEY,"       # o'lchov vaqti, UTC ISO (daqiqagacha)
                " ilova INTEGER NOT NULL,"      # so'nggi 5 daqiqada ilovani ochganlar
                " chat INTEGER NOT NULL)")      # shulardan chatni ochganlar
            _sxemali.add(hpcup.DB_PATH)
    return conn


def _olchov():
    now = time.time()
    chegara = now - ORALIQ
    ilova = sum(1 for uid, ts in list(hpcup._seen_wall.items()) if uid > 0 and ts >= chegara)
    chat = hpcup.chat_seen_count(ORALIQ)
    return ilova, chat


def _yoz(ilova, chat):
    t = hpcup.now_tk()
    conn = _ulan()
    try:
        conn.execute("INSERT OR REPLACE INTO onlayn_log (vaqt, ilova, chat) VALUES (?,?,?)",
                     (hpcup._utc_iso(t)[:16] + "Z", ilova, chat))
        conn.execute("DELETE FROM onlayn_log WHERE vaqt < ?",
                     (hpcup._utc_iso(t - hpcup.timedelta(days=SAQLASH_KUN)),))
        conn.commit()
    finally:
        conn.close()


async def kuzatuvchi():
    """Har 5 daqiqada onlayn sonini yozadi. Soat boshiga moslanadi (:00, :05, ...)."""
    await asyncio.sleep(ORALIQ - time.time() % ORALIQ)
    while True:
        try:
            ilova, chat = _olchov()
            await asyncio.to_thread(_yoz, ilova, chat)
        except Exception:
            logging.exception("Onlayn o'lchovi yozilmadi")
        await asyncio.sleep(ORALIQ - time.time() % ORALIQ)


def _xona(room):
    return "dm" if room.startswith("dm:") else room


def _yig():
    """Panel javobi - tayyor gzip baytlari (JSON). Xabarlar (200 mingga yaqin) ro'yxatga yig'ilmaydi: bo'lak-bo'lak o'qilib,
    darrov siqiladi - ilgari shu so'rov xotirani ~110 MB ga oshirib, bot chegarasiga (384 MB) yaqinlashtirardi."""
    co, qismlar = zlib.compressobj(5, zlib.DEFLATED, 31), []

    def yoz(matn):
        q = co.compress(matn.encode())
        if q:
            qismlar.append(q)

    conn = _ulan()
    try:
        uids, bosh = set(), True
        yoz('{"ok": true, "msgs": [')
        cur = conn.execute(
            "SELECT id, house, user_id, message, created_at, reply_to, edited_at, deleted, chess, kind "
            "FROM chat_messages WHERE user_id > 0 ORDER BY id")
        while True:
            rows = cur.fetchmany(BOLAK)
            if not rows:
                break
            msgs = []
            for r in rows:
                xona = _xona(r["house"])
                flag = (1 if r["deleted"] else 0) | (2 if r["edited_at"] else 0) | (4 if r["kind"] == "join" else 0)
                matn = None if (xona == "dm" or r["deleted"]) else r["message"]
                msgs.append([r["id"], r["created_at"], xona, str(r["user_id"]), r["reply_to"], flag,
                             1 if r["chess"] else 0, matn])
                uids.add(r["user_id"])
            yoz(("" if bosh else ", ") + json.dumps(msgs)[1:-1])
            bosh = False
        reacts = [[r[0], r[1]] for r in conn.execute(
            "SELECT message_id, COUNT(*) FROM chat_reactions WHERE user_id > 0 GROUP BY message_id")]
        reads = set()
        for r in conn.execute("SELECT user_id, room FROM chat_reads WHERE user_id > 0"):
            reads.add((str(r["user_id"]), _xona(r["room"])))
            uids.add(r["user_id"])
        users, uids = {}, list(uids)
        for i in range(0, len(uids), 500):
            part = uids[i:i + 500]
            for r in conn.execute(
                    "SELECT user_id, first_name, username, house FROM users WHERE user_id IN (%s)"
                    % ",".join("?" * len(part)), part):
                users[str(r["user_id"])] = [r["first_name"] or "", r["username"] or "", r["house"] or ""]
        houses = {r[0]: r[1] for r in conn.execute(
            "SELECT house, COUNT(*) FROM users WHERE user_id > 0 AND house IS NOT NULL GROUP BY house")}
        online = [[r[0], r[1], r[2]] for r in conn.execute(
            "SELECT vaqt, ilova, chat FROM onlayn_log ORDER BY vaqt")]
        yoz("], " + json.dumps({"reacts": reacts, "reads": [list(x) for x in sorted(reads)],
                                "users": users, "houses": houses, "online": online,
                                "now": hpcup._utc_iso(hpcup.now_tk())})[1:])
    finally:
        conn.close()
    qismlar.append(co.flush())
    return b"".join(qismlar)


async def _tayyor():
    """Keshdagi javob; eskirgan bo'lsa yangisi yasaladi. Qulf - panel ikki marta so'rasa ham bitta quruvchi ishlasin."""
    global _qulf
    if _qulf is None:
        _qulf = asyncio.Lock()
    async with _qulf:
        if _kesh["javob"] is None or time.monotonic() - _kesh["vaqt"] > KESH:
            _kesh["javob"] = None                    # eski va yangi nusxa xotirada birga turmasin
            _kesh["javob"] = await asyncio.to_thread(_yig)
            _kesh["vaqt"] = time.monotonic()
            await asyncio.to_thread(hphovuz.xotirani_qaytar)
        return _kesh["javob"]


async def api_panel(request):
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))
    if not _cfg.get("dash_ok", lambda r: False)(request):
        return cors(web.json_response({"ok": False, "error": "bad_token"}, status=403))
    try:
        gz = await _tayyor()
    except Exception as e:
        logging.error("Chat statistikasi o'qilmadi: %s", e)
        return cors(web.json_response({"ok": False, "error": "server"}, status=500))
    if "gzip" in request.headers.get("Accept-Encoding", ""):
        return cors(web.Response(body=gz, headers={"Content-Encoding": "gzip", "Content-Type": "application/json; charset=utf-8"}))
    return cors(web.Response(body=await asyncio.to_thread(zlib.decompress, gz, 31),
                             headers={"Content-Type": "application/json; charset=utf-8"}))


def register(app, cfg):
    _cfg.update(cfg)
    _ulan().close()
    app.router.add_route("*", "/api/chatpanel", api_panel)
