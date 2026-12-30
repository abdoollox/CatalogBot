"""Xogvarts kubogi — bot va API qatlami (spetsifikatsiya 2.0).

hpcup.py baza bilan ishlaydi, bu modul esa foydalanuvchi bilan:
imtihon savollari, kunlik savol, reyting, mavsum yopilishi.

main.py dan faqat `register(dp, bot, app, cfg)` chaqiriladi.
"""

import os
import json
import random
import asyncio
import logging
import math
import time
from collections import deque
from datetime import datetime, timezone

from aiogram import types, F
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

import hpcup
import hpchess
import hpduel
import hptosh
import hpmjang
import hppoyga
import hppochta

# main.py tomonidan to'ldiriladi
_cfg = {
    "channel_id": None,
    "verify_init_data": None,
    "cors": None,
}

HOUSE_NAME = {
    "gryffindor": "Grifindor",
    "slytherin": "Slizerin",
    "ravenclaw": "Reyvenklo",
    "hufflepuff": "Xaffelpaff",
}

BADGE_NAME = {
    "all_films": "Sakkiz qism",
    "flawless_exam": "Benuqson imtihon",
    "perfect_week": "Mukammal hafta",
    "streak_7": "Yetti kun ketma-ket",
}

LETTERS = ["A", "B", "C", "D"]

# Mavsum yopilishini kanalga e'lon qilish O'CHIRILGAN (egasi, 2026-10-11: «kubok g'olibi haqidagi xabar kanalga kelmasin»).
# Sozlamadagi HP_ANNOUNCE ham buni yoqmaydi - qayta yoqish uchun shu qatorni o'zgartiring. O'quvchilarga boyo'g'li xati boradi (hppochta).
ANNOUNCE = False

FEED_FULL_LIMIT = 3000      # to'liq tasma sahifasi: eng ko'pi shuncha yozuv


# ---------------------------------------------------------- fakultet

async def user_house(user_id):
    """Foydalanuvchining fakulteti yoki None.

    2.0 da fakultet `users` jadvalida va UMRBOD. 1.0 da u users_db.json
    ichidagi hodisalardan hisoblanardi — migratsiya paytida ko'chirilgan.
    """
    return await hpcup.get_house(user_id)


# ---------------------------------------------------------- ball berish

async def award_film_open(user, film_part):
    """Kino ochilgani uchun ball. Mavsumda har qism uchun bir marta.

    Fakultet talab qilinmaydi: reyting `users` bilan JOIN orqali hisoblanadi,
    ya'ni keyinroq saralangan odamning oldingi ballari ham hisobga o'tadi.
    """
    return await hpcup.award(user.id, "film_open", str(film_part),
                             hpcup.PTS_FILM_OPEN)


# ---------------------------------------------------------- savol chizish

def _question_kb(prefix, q):
    opts = q["options"][:4]
    order = list(range(len(opts)))
    random.shuffle(order)
    kb = []
    for i, orig_idx in enumerate(order):
        opt = opts[orig_idx]
        kb.append([InlineKeyboardButton(
            text="%s) %s" % (LETTERS[i], opt),
            callback_data="%s:%d:%d" % (prefix, q["id"], orig_idx))])
    return InlineKeyboardMarkup(inline_keyboard=kb)


def _question_text(q, header):
    return "%s\n\n<b>%s</b>" % (header, q["body"])


# ---------------------------------------------------------- kino imtihoni (o'chirilgan - bot oddiy foydalanuvchilar uchun)

async def offer_quiz(bot, user, film_part):
    """Kino yuborilgandan keyin imtihon taklifi o'chirilgan."""
    return


async def _send_next_film_question(bot, user_id, film_part, message=None):
    season = await hpcup.current_season()
    qs = await hpcup.film_questions(user_id, season["id"], film_part)

    if not qs:
        stats = await hpcup.user_stats(user_id, season["id"])
        text = ("✅ <b>Imtihon tugadi.</b>\n\n"
                "Mavsumdagi ballingiz: <b>%d / %d</b>" % (
                    stats["points"], stats["max_points"]))
        if message:
            try:
                await message.edit_text(text, parse_mode="HTML")
                return
            except TelegramBadRequest:
                pass
        await bot.send_message(user_id, text, parse_mode="HTML")
        return

    q = qs[0]
    header = "%d-qism · %d ta savol qoldi" % (film_part, len(qs))
    text = _question_text(q, header)
    kb = _question_kb("hpa:%d" % film_part, q)

    if message:
        try:
            await message.edit_text(text, parse_mode="HTML", reply_markup=kb)
            return
        except TelegramBadRequest:
            pass
    await bot.send_message(user_id, text, parse_mode="HTML", reply_markup=kb)


# ---------------------------------------------------------- kunlik savol

async def send_daily(bot, user_id, message=None):
    q = await hpcup.daily_question()
    if not q:
        await bot.send_message(user_id, "Bugunga savol tayyorlanmagan.")
        return

    season = await hpcup.current_season()
    if await hpcup.already_answered(user_id, season["id"], q["id"]):
        stats = await hpcup.user_stats(user_id, season["id"])
        await bot.send_message(
            user_id,
            "Bugungi savolga javob bergansiz.\n"
            "Mavsumdagi ballingiz: <b>%d / %d</b>\n\nErtaga yangi savol bo'ladi."
            % (stats["points"], stats["max_points"]), parse_mode="HTML")
        return

    text = _question_text(q, "📅 <b>Bugungi savol</b> — %d ball" % hpcup.PTS_DAILY)
    kb = _question_kb("hpd", q)
    if message:
        try:
            await message.edit_text(text, parse_mode="HTML", reply_markup=kb)
            return
        except TelegramBadRequest:
            pass
    await bot.send_message(user_id, text, parse_mode="HTML", reply_markup=kb)


# ---------------------------------------------------------- reyting matni

def format_table(table):
    lines = ["📊 <b>Reyting</b>\n"]
    place = 0
    for row in table:
        name = HOUSE_NAME.get(row["house"], row["house"])
        place += 1
        lines.append("<b>%d. %s</b> — %d ball (%d a'zo)" % (
            place, name, row["total_points"], row["active_members"]))
    lines.append("\n<i>Fakultet bali — a'zolari to'plagan barcha ballar yig'indisi.</i>")
    return "\n".join(lines)


# ---------------------------------------------------------- mavsum yopuvchi

async def _announce(bot, result):
    if not ANNOUNCE or not _cfg["channel_id"]:
        return
    winner = result["winner_house"]
    if winner:
        head = "🏆 <b>Hafta g'olibi — %s!</b>\n" % HOUSE_NAME.get(winner, winner)
    else:
        head = "🏆 <b>Hafta yakunlandi</b>\n\nBu hafta g'olib aniqlanmadi.\n"
    try:
        await bot.send_message(_cfg["channel_id"], head + "\n" +
                               format_table(result["table"]), parse_mode="HTML")
    except Exception as e:
        logging.error("Mavsum e'lonida xato: %s", e)


async def season_watcher(bot, interval=300):
    """Mavsum tugaganini kuzatadi va yopadi.

    Eslatma: hpcup._ensure_season ham eskirgan mavsumni to'liq yopadi
    (g'olib + nishonlar), shuning uchun bu yerda faqat e'lon qoladi.
    """
    await asyncio.sleep(10)
    last_seen = None
    while True:
        try:
            season = await hpcup.current_season()
            ends = datetime.strptime(season["ends_at"], "%Y-%m-%dT%H:%M:%SZ")
            now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

            if now_utc >= ends:
                logging.info("Mavsum %s yopilmoqda", season["id"])
                result = await hpcup.close_season(season["id"])
                if result:
                    logging.info("G'olib: %s, nishonlar: %d",
                                 result["winner_house"], len(result["badges"]))
                    await _announce(bot, result)
            elif last_seen is not None and season["id"] != last_seen:
                # Mavsum boshqa yo'l bilan almashgan (ball berish paytida).
                # E'lon yuborilmagan bo'lsa - shu yerda yuboriladi.
                closed = await hpcup.recount_season(last_seen)
                if closed:
                    logging.info("Mavsum %s almashgani aniqlandi, g'olib: %s",
                                 last_seen, closed["winner_house"])
                    await _announce(bot, closed)
            last_seen = season["id"]
        except Exception as e:
            logging.error("Mavsum kuzatuvchisida xato: %s", e)
        await asyncio.sleep(interval)


# ---------------------------------------------------------- muhlat xabari

GRACE_TEXT = (
    "Xogvarts kubogi ishga tushmoqda. Musobaqa adolatli bo'lishi uchun "
    "fakultet endi o'zgartirilmaydi — asardagi kabi, saralash bir marta "
    "bo'ladi.\n\n"
    "Agar fakultetingizni o'zgartirmoqchi bo'lsangiz, <b>%s</b> gacha "
    "ulguring. Undan keyin qayta saralanish yopiladi."
)


async def send_grace_notice(bot, webapp_url, days=7, dry_run=True):
    """Fakulteti bor foydalanuvchilarga muhlat haqida xabar.

    Umumiy tarqatma EMAS — faqat `users.house IS NOT NULL` bo'lganlarga.
    dry_run=True bo'lsa hech kimga yuborilmaydi, faqat ro'yxat qaytariladi.
    """
    people = await hpcup.sorted_users()
    if dry_run:
        return {"total": len(people), "sent": 0, "blocked": 0, "failed": 0,
                "until": None, "dry_run": True}

    until = await hpcup.open_resort_window(days)
    human = hpcup._parse_iso(until).astimezone(hpcup.TASHKENT).strftime("%d.%m.%Y")
    text = GRACE_TEXT % human

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="Fakultetni ko'rish", web_app=types.WebAppInfo(url=webapp_url))]])

    sent = blocked = failed = 0
    for uid, _house in people:
        try:
            await bot.send_message(uid, text, parse_mode="HTML", reply_markup=kb)
            sent += 1
        except TelegramForbiddenError:
            blocked += 1        # botni bloklagan yoki chatni o'chirgan
        except Exception as e:
            failed += 1
            logging.error("Muhlat xabari %s ga yetmadi: %s", uid, e)
        await asyncio.sleep(0.15)   # Telegram cheklovidan o'tmaslik uchun

    logging.info("Muhlat xabari: %d yuborildi, %d bloklagan, %d xato",
                 sent, blocked, failed)
    return {"total": len(people), "sent": sent, "blocked": blocked,
            "failed": failed, "until": until, "dry_run": False}


# ---------------------------------------------------------- API

def _web():
    from aiohttp import web
    return web


def _matn(d):
    """JSON matn (bayt). Katta javoblarda asyncio.to_thread ICHIDA chaqiriladi: matnga aylantirish paytida
    bot boshqa hech kimga javob bera olmasdi."""
    try:
        return json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError:               # ismda yarim belgi qolgan bo'lsa
        return json.dumps(d, separators=(",", ":")).encode("utf-8")


def _tayyor(web, matn):
    return web.Response(body=matn, content_type="application/json", charset="utf-8")


class _Kutish:
    """Xonada yangilanish kutayotganlar: ev - uyg'otish hodisasi, xabar - xabarlar necha marta o'zgargani."""
    def __init__(self):
        self.ev, self.xabar, self.soni = asyncio.Event(), 0, 0


def _init_data_from(request, body=None):
    head = request.headers.get("X-Telegram-Init-Data", "")
    if head:
        return head
    if body:
        return str(body.get("initData", ""))
    return ""


async def api_leaderboard(request):
    web = _web()
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))

    body = None
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = None

    user = _cfg["verify_init_data"](_init_data_from(request, body))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))

    first_name = user.get("first_name")
    username = user.get("username")
    if first_name or username:
        try:
            await hpcup.touch_user(user["id"], first_name, username)
        except Exception:
            pass

    season = await hpcup.current_season()
    table = await hpcup.leaderboard(season["id"])
    stats = await hpcup.user_stats(user["id"], season["id"])
    gap = hpcup.compute_gap(table, stats)
    allowed, until = await hpcup.can_resort(user["id"])
    exam_pending = await hpcup.exam_pending(user["id"], season["id"])
    hall = await hpcup.hall(stats.get("house"), user["id"], season["id"])
    feed = await hpcup.feed(limit=50)

    hpcup.presence_mark(user["id"], stats.get("house"))

    me = {
        "house": stats["house"],
        "points": stats["points"],
        "by": stats["by"],
        "caps": stats["caps"],
        "max_points": stats["max_points"],
        "is_active": stats["is_active"],
        "to_active": stats["to_active"],
        "house_rank": stats["house_rank"],
        "badges": stats["badges"],
        # Spetsifikatsiyada bu ikkisi /api/profile da, lekin shu yerga ham
        # qo'shildi: WebApp qayta saralanish tugmasini ko'rsatish uchun
        # ikkinchi so'rov yubormasin.
        "can_resort": allowed,
        "resort_until": until,
        "qayta": bool(allowed and until == hpcup.QAYTA_GACHA),     # testni qayta topshirish (19-sentabrgacha saralanganlar)
        "exam_pending": exam_pending,
        "sardor": hpcup.sardormi(user["id"]),
        "shogird": hpcup.shogird_fanlari(user["id"]),
    }
    if gap:
        me["gap"] = gap

    resp = {
        "season": {"id": season["id"], "ends_at": season["ends_at"],
                   "prev_winner": await hpcup.last_winner()},
        "houses": table,
        "me": me,
        "sardors": await asyncio.to_thread(hpcup.sardorlar),
    }
    if hall:
        resp["hall"] = hall
    if feed:
        resp["feed"] = feed

    return cors(web.json_response(resp))


async def api_referrals(request):
    """Ilovadagi "Do'stlar reytingi": TOP 10, o'z o'rni, daraja.

    Til so'rovda keladi (?lang=ru) - daraja nomlari shu tilda qaytadi.
    Nomlar faqat hpcup.RANK_NAMES da: bot xabari bilan bir xil bo'lsin.
    """
    web = _web()
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))

    user = _cfg["verify_init_data"](_init_data_from(request))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))

    lang = request.query.get("lang", "uz")
    if lang not in hpcup.RANK_NAMES:
        lang = "uz"
    board = await hpcup.referral_board(user["id"], lang)
    board["ok"] = True
    return cors(web.json_response(board))


async def api_cup_house(request):
    """Fakultet sahifasi: istalgan fakultet a'zolari va ballari manbalar bo'yicha."""
    web = _web()
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))

    user = _cfg["verify_init_data"](_init_data_from(request))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))

    house = request.query.get("house")
    if house not in hpcup.HOUSES:
        return cors(web.json_response({"ok": False, "error": "bad_house"}, status=400))
    board = await hpcup.house_board(house, user["id"])
    board["ok"] = True
    return cors(web.json_response(board))


async def api_cup_feed(request):
    """Saralanishlar tarixi to'liq (ilovadagi "Barcha tasmani ko'rish" sahifasi)."""
    web = _web()
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))

    user = _cfg["verify_init_data"](_init_data_from(request))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))

    return cors(web.json_response({"ok": True, "feed": await hpcup.feed(limit=FEED_FULL_LIMIT)}))


async def api_cup_history(request):
    """Kubok tarixi: barcha haftalar va har fakultet nechta kubok olgani."""
    web = _web()
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))

    user = _cfg["verify_init_data"](_init_data_from(request))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))

    history = await hpcup.cup_history()
    history["ok"] = True
    try:                                         # kubok marosimi: o'quvchining shu haftalardagi hissasi (egasi, 2026-10-19)
        history["me"] = await asyncio.to_thread(hpcup.kubok_men, int(user["id"]))
    except Exception as e:
        logging.error("Kubok hissasi olinmadi: %s", e)
    return cors(web.json_response(history))


async def api_presence(request):
    """Ilova ochiq - "shu yerdaman" belgisi. {"off": 1} - ilova yopildi."""
    web = _web()
    cors = _cfg["cors"]
    if request.method == "OPTIONS":
        return cors(web.Response(status=204))

    # Ilova text/plain yuboradi (brauzer oldindan ruxsat so'rovi yubormasin),
    # shuning uchun request.json() emas - matnni o'zimiz o'qiymiz.
    body = None
    if request.method == "POST":
        try:
            body = json.loads(await request.text())
        except Exception:
            body = None
        if not isinstance(body, dict):
            body = None

    user = _cfg["verify_init_data"](_init_data_from(request, body))
    if not user:
        return cors(web.json_response({"ok": False, "error": "bad_auth"}, status=403))

    if body and body.get("off"):
        hpcup.presence_leave(user["id"])
    else:
        hpcup.presence_mark(user["id"], await hpcup.get_house(user["id"]))
    return cors(web.json_response({"ok": True}))


async def profile_extra(user_id):
    """/api/profile javobiga qo'shiladigan kubok ma'lumotlari."""
    season = await hpcup.current_season()
    stats = await hpcup.user_stats(user_id, season["id"])
    allowed, until = await hpcup.can_resort(user_id)
    exam_pending = await hpcup.exam_pending(user_id, season["id"])
    return {
        "season": {"id": season["id"], "ends_at": season["ends_at"]},
        "house": stats["house"],
        "points": stats["points"],
        "max_points": stats["max_points"],
        "is_active": stats["is_active"],
        "to_active": stats["to_active"],
        "house_rank": stats["house_rank"],
        "badges": stats["badges"],
        "can_resort": allowed,
        "resort_until": until,
        "qayta": bool(allowed and until == hpcup.QAYTA_GACHA),     # testni qayta topshirish (19-sentabrgacha saralanganlar)
        "exam_pending": exam_pending,
        "sardor": hpcup.sardormi(user_id),
        "shogird": hpcup.shogird_fanlari(user_id),
    }


# ---------------------------------------------------------- ro'yxatdan o'tkazish

async def welcome_join(user_id, house):
    """Yangi saralangan o'quvchi - fakultet chatida xush kelibsiz kartasi."""
    message = await hpcup.post_join(house, user_id)
    if message and _cfg.get("chat_wake"):
        _cfg["chat_wake"](house)
    return message


def register(dp, bot, app, cfg):
    """main.py shu funksiyani chaqiradi."""
    _cfg.update(cfg)

    @dp.callback_query(F.data.startswith("hpq:go:"))
    async def _quiz_start(callback: types.CallbackQuery):
        if callback.from_user and callback.from_user.first_name:
            await hpcup.touch_user(callback.from_user.id, callback.from_user.first_name)
        try:
            part = int(callback.data.split(":")[2])
        except (IndexError, ValueError):
            await callback.answer()
            return
        await _send_next_film_question(bot, callback.from_user.id, part,
                                       callback.message)
        await callback.answer()

    @dp.callback_query(F.data.startswith("hpa:"))
    async def _quiz_answer(callback: types.CallbackQuery):
        if callback.from_user and callback.from_user.first_name:
            await hpcup.touch_user(callback.from_user.id, callback.from_user.first_name)
        parts = callback.data.split(":")
        try:
            film_part, qid, choice = int(parts[1]), int(parts[2]), int(parts[3])
        except (IndexError, ValueError):
            await callback.answer()
            return

        uid = callback.from_user.id
        season = await hpcup.current_season()

        qs = await hpcup.film_questions(uid, season["id"], film_part)
        target = next((q for q in qs if q["id"] == qid), None)
        if target is None:
            await callback.answer("Bu savolga javob berilgan.", show_alert=True)
            await _send_next_film_question(bot, uid, film_part, callback.message)
            return

        correct = (choice == target["correct_index"])
        fresh = await hpcup.record_answer(uid, season["id"], qid, correct)

        if correct and fresh and hpcup.EXAM_ON:
            await hpcup.award(uid, "film_quiz", str(qid), hpcup.PTS_FILM_QUIZ)
            await callback.answer("To'g'ri! +%d ball" % hpcup.PTS_FILM_QUIZ)
        else:
            right = target["options"][target["correct_index"]]
            await callback.answer("Noto'g'ri. To'g'ri javob: %s" % right,
                                  show_alert=True)

        await _send_next_film_question(bot, uid, film_part, callback.message)

    @dp.callback_query(F.data.startswith("hpd:"))
    async def _daily_answer(callback: types.CallbackQuery):
        if callback.from_user and callback.from_user.first_name:
            await hpcup.touch_user(callback.from_user.id, callback.from_user.first_name)
        parts = callback.data.split(":")
        try:
            qid, choice = int(parts[1]), int(parts[2])
        except (IndexError, ValueError):
            await callback.answer()
            return

        uid = callback.from_user.id
        season = await hpcup.current_season()
        q = await hpcup.daily_question()
        if not q or q["id"] != qid:
            await callback.answer("Bu savol eskirgan.", show_alert=True)
            return

        correct = (choice == q["correct_index"])
        fresh = await hpcup.record_answer(uid, season["id"], qid, correct)
        if not fresh:
            await callback.answer("Javob bergansiz.", show_alert=True)
            return

        if correct:
            await hpcup.award(uid, "daily", hpcup.today_tk(), hpcup.PTS_DAILY)
            tail = "✅ <b>To'g'ri!</b> +%d ball" % hpcup.PTS_DAILY
        else:
            tail = ("❌ <b>Noto'g'ri.</b> To'g'ri javob: %s"
                    % q["options"][q["correct_index"]])

        stats = await hpcup.user_stats(uid, season["id"])
        try:
            await callback.message.edit_text(
                "%s\n\nMavsumdagi ballingiz: <b>%d / %d</b>\n\nErtaga yangi savol bo'ladi."
                % (tail, stats["points"], stats["max_points"]), parse_mode="HTML")
        except TelegramBadRequest:
            pass
        await callback.answer()

    @dp.message(F.text == "/kunlik")
    async def _daily_cmd(message: types.Message):
        if message.from_user and message.from_user.first_name:
            await hpcup.touch_user(message.from_user.id, message.from_user.first_name)
        await send_daily(bot, message.from_user.id)

    @dp.message(F.text == "/reyting")
    async def _table_cmd(message: types.Message):
        if message.from_user and message.from_user.first_name:
            await hpcup.touch_user(message.from_user.id, message.from_user.first_name)
        season = await hpcup.current_season()
        table = await hpcup.leaderboard(season["id"])
        await message.answer(format_table(table), parse_mode="HTML")

    async def api_tasks(request):
        web = _web()
        cors = _cfg["cors"]
        if request.method == "OPTIONS":
            return cors(web.Response(status=204))

        try:
            body = await request.json() if request.method == "POST" else None
        except Exception:
            body = None

        user = _cfg["verify_init_data"](_init_data_from(request, body))
        if not user:
            return cors(web.json_response({"error": "unauthorized"}, status=403))
        uid = user["id"]

        # Savollar ilovadagi tilda (?lang=uz|ru|en); tarjima bo'lmasa o'zbekcha
        lang = request.query.get("lang") or ((body or {}).get("lang") if isinstance(body, dict) else None)
        tasks_data = await hpcup.get_user_tasks(uid, lang or "uz")
        return cors(web.json_response(tasks_data))

    async def api_submit_task(request):
        web = _web()
        cors = _cfg["cors"]
        if request.method == "OPTIONS":
            return cors(web.Response(status=204))
            
        try:
            body = await request.json()
        except Exception:
            return cors(web.json_response({"error": "invalid json"}, status=400))
            
        user = _cfg["verify_init_data"](_init_data_from(request, body))
        if not user:
            return cors(web.json_response({"error": "unauthorized"}, status=403))
        uid = user["id"]
            
        task_type = body.get("task_type")
        question_id = body.get("question_id")
        selected_index = body.get("selected_index")
        
        if not all([task_type, str(question_id).isdigit(), str(selected_index).isdigit()]):
            return cors(web.json_response({"error": "invalid parameters"}, status=400))
            
        res = await hpcup.submit_task_answer(uid, task_type, question_id, selected_index)
        return cors(web.json_response(res))

    app.router.add_route("*", "/api/tasks", api_tasks)
    app.router.add_route("*", "/api/tasks/submit", api_submit_task)
    app.router.add_route("*", "/api/leaderboard", api_leaderboard)
    app.router.add_route("*", "/api/referrals", api_referrals)
    app.router.add_route("*", "/api/cup/house", api_cup_house)
    app.router.add_route("*", "/api/cup/history", api_cup_history)
    app.router.add_route("*", "/api/cup/feed", api_cup_feed)
    app.router.add_route("*", "/api/presence", api_presence)

    # Chat "jonli": ilova "shu id dan keyingi xabar bormi?" deb so'raydi va
    # yangi xabar bo'lmasa javob CHAT_WAIT soniyagacha ushlab turiladi -
    # kimdir yozgan zahoti hamma kutib turganlarga darhol qaytadi.
    # Ilgari ilova har 4 soniyada butun ro'yxatni qayta so'rardi.
    CHAT_WAIT = 25
    CHAT_LIMIT, CHAT_WINDOW = 5, 10     # 10 soniyada 5 tadan ko'p xabar yo'q
    REACT_LIMIT = 15                    # reaksiya/tahrir/o'chirish - 10 soniyada 15 ta
    chat_events = {}                    # xona -> _Kutish (faqat hozir kutayotgan odam bor xonalar)
    chat_sent = {}                      # uid -> oxirgi xabarlar vaqti
    chat_acts = {}                      # uid -> oxirgi reaksiya/tahrir/o'chirish vaqti
    chat_cids = {}                      # (uid, cid) -> xabar; qayta yuborishda takror yo'q
    chat_cid_of = {}                    # xabar id -> (uid, cid); ilova o'z xabarini taniydi
    # "Yozmoqda" - bazaga yozilmaydi, faqat xotirada. "Onlayn" esa chatga
    # emas, ILOVAGA kirganlikka qarab (hpcup.presence_*, /api/presence).
    CHAT_TYPING = 6                     # "yozmoqda" belgisi 6 soniya yashaydi
    chat_typing = {}                    # xona -> {uid: (tugash vaqti, ism, fakultet)}
    chat_ban_cache = {}                 # uid -> until (None - butunlay); birinchi so'rovda yuklanadi
    chat_ban_loaded = []

    def chat_tag(messages):
        for m in messages:
            key = chat_cid_of.get(m["id"])
            if key:
                m["cid"] = key[1]
        return messages

    def chat_wake(target, faqat_yozish=False):
        """Xonada kutib turganlarni uyg'otadi. faqat_yozish - "yozmoqda" belgisi: xabarlar o'zgarmagan,
        uyg'onganlar bazani qayta so'ramaydi."""
        k = chat_events.get(target)
        if k:
            if not faqat_yozish:
                k.xabar += 1
            k.ev.set()
            k.ev = asyncio.Event()

    async def chat_kut(request, target, uid, wait, **qayerdan):
        """Yangi xabarlar; yo'q bo'lsa (wait) birortasi yozilguncha kutadi. None - ilova ulanishni uzib ketgan."""
        if not wait:
            return await hpcup.get_chat_messages(target, 100, viewer=uid, **qayerdan)
        # Hodisani so'rovdan OLDIN olamiz: so'rov paytidagi o'zgarish
        # ham shu hodisani uyg'otadi va yo'qolib qolmaydi.
        k = chat_events.setdefault(target, _Kutish())
        k.soni += 1
        ev, xabar = k.ev, k.xabar
        try:
            messages = await hpcup.get_chat_messages(target, 100, viewer=uid, **qayerdan)
            if messages:
                return messages
            uygondi = True
            try:
                await asyncio.wait_for(ev.wait(), CHAT_WAIT)
            except asyncio.TimeoutError:
                uygondi = False
            if getattr(request, "transport", True) is None:
                return None
            if uygondi and k.xabar == xabar:
                return []                   # faqat "yozmoqda" uyg'otdi
        finally:
            k.soni -= 1
            if k.soni <= 0 and chat_events.get(target) is k:
                del chat_events[target]
        return await hpcup.get_chat_messages(target, 100, viewer=uid, **qayerdan)

    _cfg["chat_wake"] = chat_wake

    def chat_slow(store, uid, limit):
        """Cheklovdan oshsa - necha soniya kutish kerakligi, aks holda None."""
        now = time.monotonic()
        sent = store.setdefault(uid, deque())
        while sent and now - sent[0] > CHAT_WINDOW:
            sent.popleft()
        if len(sent) >= limit:
            return max(1, math.ceil(CHAT_WINDOW - (now - sent[0])))
        sent.append(now)
        return None

    def chat_live(target, uid):
        """Xona a'zolaridan ilovada turganlar soni va hozir yozayotganlar (o'zidan tashqari)."""
        now = time.monotonic()
        typing = chat_typing.get(target, {})
        for k in [k for k, v in typing.items() if v[0] < now]:
            del typing[k]
        online = hpcup.presence_count(None if target == "global" or target.startswith("dm:") else target)
        live = {"online": max(1, online),
                "typing": [{"uid": k, "name": v[1], "house": v[2]} for k, v in typing.items() if k != uid]}
        if target.startswith("dm:"):
            peer_id = hpcup._dm_peer(target, uid)
            live["peer_online"] = chat_is_online(peer_id)
            live["peer_seen"] = hpcup.presence_seen(peer_id) if peer_id else None
        return live

    def chat_is_online(who):
        return hpcup.presence_online(who)

    def chat_target(room, uid, house, admin=False):
        """Ilova aytgan xona -> bazadagi nomi. "dm:<odam>" - ikki kishilik suhbat.
        "h:<fakultet>" - istalgan fakultet xonasi (faqat admin uchun)."""
        if room == "global":
            return "global"
        if room and room.startswith("h:"):
            other = room[2:]
            if other in hpcup.HOUSES and (admin or other == house):
                return other
            return None
        if room and room.startswith("dm:"):
            peer = chat_int(room[3:])
            if not peer or peer == uid:
                return None
            return "dm:%d:%d" % (min(uid, peer), max(uid, peer))
        if house == hpcup.DIREKTOR:
            return "global"
        return house

    async def chat_banned(uid):
        """Blok muddati (None - butunlay) yoki False - bloklanmagan."""
        if not chat_ban_loaded:
            chat_ban_cache.update(await hpcup.chat_bans())
            chat_ban_loaded.append(True)
        if uid not in chat_ban_cache:
            return False
        until = chat_ban_cache[uid]
        if until and until < hpcup._utc_iso(hpcup.now_tk()):
            del chat_ban_cache[uid]
            return False
        return until

    def chat_int(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    async def api_chat(request):
        web = _web()
        cors = _cfg["cors"]
        if request.method == "OPTIONS":
            return cors(web.Response(status=204))
            
        try:
            body = await request.json() if request.method == "POST" else None
        except Exception:
            body = None

        user = _cfg["verify_init_data"](_init_data_from(request, body))
        if not user:
            return cors(web.json_response({"error": "unauthorized"}, status=403))
            
        uid = user["id"]
        house = await hpcup.get_house(uid)      # chatga ballar hisobi kerak emas, faqat fakultet
        admin = uid in (_cfg.get("admin_ids") or ())
        banned = await chat_banned(uid)
        # O'qish so'rovi ikki yo'l bilan keladi: GET (?room=...) yoki POST {action: "get", room: ...} - ikkinchisida
        # brauzer har yangi manzil uchun oldindan ruxsat (OPTIONS) so'ramaydi. Javoblari bir xil.
        oqish = None
        if request.method == "GET":
            oqish = request.query
        elif request.method == "POST" and body and body.get("action") == "get":
            oqish = {k: str(v) for k, v in body.items() if v is not None and v is not False}
        # Panel uchun: chatni ochib turganlar (o'qilmaganlar sonini so'rash - chat emas)
        if oqish is None or not oqish.get("counts"):
            hpcup.chat_seen_mark(uid)

        if oqish is not None:
            hpcup.presence_mark(uid, house)
            if oqish.get("counts"):
                rooms = {"global": "global"}
                if house and house != hpcup.DIREKTOR:
                    rooms["house"] = house
                if admin:
                    for h in hpcup.HOUSES:
                        rooms["h:" + h] = h
                counts = await hpcup.chat_unread_counts(uid, rooms)
                # admin - ilova shu belgi uchun alohida Katta zal xabarlarini so'ramasin
                return cors(web.json_response({"ok": True, "counts": counts, "admin": bool(admin)}))
            if oqish.get("dms"):
                dms = await hpcup.chat_dm_list(uid)
                for d in dms:
                    d["peer"]["online"] = chat_is_online(d["peer"]["uid"])
                return cors(web.json_response(
                    {"ok": True, "dms": dms, "settings": await hpcup.dm_settings(uid)}))
            if oqish.get("members"):
                which = oqish.get("members")
                whose = None if which == "global" else chat_target(which, uid, house, admin) if which.startswith("h:") else house
                if which != "global" and not whose:
                    return cors(web.json_response({"error": "no_house"}, status=403))

                def _royxat():
                    members = hpcup.chat_members_hozir(whose, uid)
                    for m in members:
                        m["online"] = chat_is_online(m["uid"])
                    return _matn({"ok": True, "members": members})
                return cors(_tayyor(web, await asyncio.to_thread(_royxat)))
            room = oqish.get("room", "house")
            target = chat_target(room, uid, house, admin)
            if not target:
                return cors(web.json_response({"error": "no_house"}, status=403))
            peer_id = hpcup._dm_peer(target, uid) if target.startswith("dm:") else None
            after = chat_int(oqish.get("after"))
            before = chat_int(oqish.get("before"))
            since = chat_int(oqish.get("since"))
            if since is None and before is None and after is None:
                result = await hpcup.chat_ochish(target, uid, peer_id, bool(oqish.get("unread")))
                if result is None:
                    return cors(web.json_response({"error": "no_user"}, status=404))
                result.update({"ok": True, "admin": admin, "banned": banned})
                if admin:
                    result["bans"] = [{"uid": k, "until": v} for k, v in chat_ban_cache.items()]
                if peer_id is not None:
                    result["peer"]["online"] = chat_is_online(peer_id)
                result.update(chat_live(target, uid))
                chat_tag(result["messages"])
                return cors(web.json_response(result))
            if peer_id is not None and not await hpcup.chat_user(peer_id):
                return cors(web.json_response({"error": "no_user"}, status=404))
            if since is not None:
                messages = await chat_kut(request, target, uid, oqish.get("wait"), since=since)
                if messages is None:
                    return cors(web.Response(status=204))       # ulanish uzilgan - javobni hech kim olmaydi
                rev = max([m["rev"] for m in messages] + [since])
                result = {"ok": True, "messages": chat_tag(messages), "rev": rev,
                          "banned": await chat_banned(uid)}
                result.update(chat_live(target, uid))
                return cors(web.json_response(result))
            if before is not None:
                messages = await hpcup.get_chat_messages(target, 50, before=before, viewer=uid)
                return cors(web.json_response(
                    {"ok": True, "messages": chat_tag(messages), "more": len(messages) == 50}))
            messages = await chat_kut(request, target, uid, oqish.get("wait"), after=after)
            if messages is None:
                return cors(web.Response(status=204))
            return cors(web.json_response(
                {"ok": True, "messages": chat_tag(messages), "more_new": len(messages) == 100}))

        elif request.method == "POST":
            if not body:
                return cors(web.json_response({"error": "invalid json"}, status=400))
                
            room = body.get("room", "house")
            target = chat_target(room, uid, house, admin)
            if not target:
                return cors(web.json_response({"error": "no_house"}, status=403))
            action = body.get("action") or "send"
            if action == "dm_privacy":
                if body.get("value") not in hpcup.DM_PRIVACY:
                    return cors(web.json_response({"error": "invalid value"}, status=400))
                await hpcup.set_dm_privacy(uid, body["value"])
                return cors(web.json_response({"ok": True, "settings": await hpcup.dm_settings(uid)}))
            if action in ("block", "unblock"):
                who = chat_int(body.get("uid"))
                if not who or who == uid:
                    return cors(web.json_response({"error": "invalid id"}, status=400))
                await hpcup.dm_block(uid, who, action == "block")
                return cors(web.json_response({"ok": True, "settings": await hpcup.dm_settings(uid)}))
            if target.startswith("dm:") and action in ("send", "edit", "react", "typing", "chess", "duel", "tosh", "mjang", "poyga"):
                dm_peer = hpcup._dm_peer(target, uid)
                if action in ("send", "chess", "duel", "tosh", "mjang", "poyga") and not await hpcup.chat_user(dm_peer):
                    return cors(web.json_response({"error": "no_user"}, status=404))
                state = await hpcup.dm_state(uid, dm_peer, target)
                if state != "ok":
                    if action == "typing":
                        return cors(web.json_response({"ok": True}))
                    return cors(web.json_response({"error": "dm_" + state}, status=403))

            if action == "typing":
                if banned is False:
                    name = user.get("first_name") or "Sehrgar"
                    chat_typing.setdefault(target, {})[uid] = (
                        time.monotonic() + CHAT_TYPING, name, house)
                    chat_wake(target, faqat_yozish=True)
                return cors(web.json_response({"ok": True}))
            if action in ("ban", "unban"):
                who = chat_int(body.get("uid"))
                admins = _cfg.get("admin_ids") or ()
                if not admin or who is None or who == uid or who in admins:
                    return cors(web.json_response({"error": "forbidden"}, status=403))
                if action == "ban":
                    hours = chat_int(body.get("hours"))
                    chat_ban_cache[who] = await hpcup.chat_ban(who, uid, hours if hours and hours > 0 else None)
                else:
                    await hpcup.chat_unban(who)
                    chat_ban_cache.pop(who, None)
                for room_key in list(chat_events):
                    chat_wake(room_key)
                return cors(web.json_response(
                    {"ok": True, "bans": [{"uid": k, "until": v} for k, v in chat_ban_cache.items()]}))
            if action == "read":
                msg_id = chat_int(body.get("id"))
                if msg_id is None:
                    return cors(web.json_response({"error": "invalid id"}, status=400))
                await hpcup.mark_chat_read(target, uid, msg_id)
                if target.startswith("dm:"):
                    # Suhbatni ochdi - boyo'g'li pochtasidagi "falonchi yozdi" xati yopiladi
                    await hppochta.dm_oqidi(uid, hpcup._dm_peer(target, uid))
                return cors(web.json_response({"ok": True}))
            if action == "info":                      # kim o'qigan va kim reaksiya bosgan
                msg_id = chat_int(body.get("id"))
                if msg_id is None:
                    return cors(web.json_response({"error": "invalid id"}, status=400))
                info = await hpcup.chat_message_info(target, msg_id, uid, admin=bool(admin))
                if info is None:
                    return cors(web.json_response({"error": "not_found"}, status=404))
                info["ok"] = True
                return cors(web.json_response(info))
            if banned is not False and action in ("send", "edit", "react", "chess", "duel", "tosh", "mjang", "poyga"):
                return cors(web.json_response({"error": "banned", "until": banned}, status=403))
            if action in ("edit", "delete", "react"):
                msg_id = chat_int(body.get("id"))
                if msg_id is None:
                    return cors(web.json_response({"error": "invalid id"}, status=400))
                retry = chat_slow(chat_acts, uid, REACT_LIMIT)
                if retry:
                    return cors(web.json_response({"error": "slow", "retry": retry}, status=429))
                if action == "react":
                    emoji = body.get("emoji")
                    if emoji not in hpcup.CHAT_REACTIONS:
                        return cors(web.json_response({"error": "invalid emoji"}, status=400))
                    message = await hpcup.react_chat_message(target, uid, msg_id, emoji)
                elif action == "edit":
                    text = (body.get("text") or "").strip()
                    if not text or len(text) > 1000:
                        return cors(web.json_response({"error": "invalid message"}, status=400))
                    message = await hpcup.edit_chat_message(target, uid, msg_id, text)
                    if isinstance(message, str):
                        return cors(web.json_response({"error": message}, status=403))
                else:
                    message = await hpcup.delete_chat_message(target, uid, msg_id, admin=admin)
                    if message:
                        chat_wake(target)
                        return cors(web.json_response({"ok": True, "id": msg_id}))
                if not message:
                    return cors(web.json_response({"error": "not_found"}, status=404))
                chat_wake(target)
                return cors(web.json_response({"ok": True, "message": message}))
                
            if action == "chess":
                # Shaxmatga chaqirish: kutilayotgan o'yin + chatda karta (holati jonli).
                retry = chat_slow(chat_sent, uid, CHAT_LIMIT)
                if retry:
                    return cors(web.json_response({"error": "slow", "retry": retry}, status=429))
                try:
                    base, inc = int(body.get("base") or 300), int(body.get("inc") or 0)
                except (TypeError, ValueError):
                    base, inc = 300, 0
                game = await hpchess.create_game(uid, user.get("first_name"), base, inc)
                if not game.get("ok"):
                    return cors(web.json_response(game, status=409))
                gid = game["game_id"]
                # Eski ilova kartani bilmaydi - unga oddiy matn ko'rinadi.
                text = "♟️ Sehrgar shaxmati: jangga chaqiraman! (%d daq) Kod: %s" % (
                    game["game"]["base"] // 60, gid)
                message = await hpcup.post_chat_message(target, uid, text, None, chess=gid)
                await hpcup.eski_takliflarni_ochir(target, uid, message["id"])
                await hpcup.mark_chat_read(target, uid, message["id"])
                chat_wake(target)
                if target.startswith("dm:"):
                    hppochta.shaxsiy(dm_peer, uid, user.get("first_name"), text, target, message["id"], chess=True)
                return cors(web.json_response({"ok": True, "message": message, "game": game["game"]}))

            if action == "duel":
                # Duelga chaqirish: ochiq taklif + chatda karta (holati jonli). Ball va reytingga ta'sir qilmaydi.
                retry = chat_slow(chat_sent, uid, CHAT_LIMIT)
                if retry:
                    return cors(web.json_response({"error": "slow", "retry": retry}, status=429))
                mid = await hpduel.dost_yarat(uid)
                text = "⚔️ Duelga chaqiraman!"       # eski ilova kartani bilmaydi - unga oddiy matn ko'rinadi
                message = await hpcup.post_chat_message(target, uid, text, None, duel=mid)
                await hpcup.eski_takliflarni_ochir(target, uid, message["id"])
                await hpcup.mark_chat_read(target, uid, message["id"])
                chat_wake(target)
                await hpduel._dost_xabar()
                if target.startswith("dm:"):
                    hppochta.shaxsiy(dm_peer, uid, user.get("first_name"), text, target, message["id"])
                return cors(web.json_response({"ok": True, "message": message, "duel_id": mid}))

            if action in ("tosh", "mjang", "poyga"):
                # Toshchalar / Maxluqlar jangiga chaqirish (o'quvchilar taklifi, 2026-10-15): duel qolipida - ochiq taklif
                # + chatda karta (holati jonli); do'stona, ball yo'q. Birinchi «Qabul qilish» bosgan raqib bo'ladi.
                retry = chat_slow(chat_sent, uid, CHAT_LIMIT)
                if retry:
                    return cors(web.json_response({"error": "slow", "retry": retry}, status=429))
                modul = {"tosh": hptosh, "mjang": hpmjang, "poyga": hppoyga}[action]
                mid = await modul.dost_yarat(uid)
                # eski ilova kartani bilmaydi - unga oddiy matn ko'rinadi
                text = {"tosh": "🔮 Toshchalar o'yiniga chaqiraman!", "mjang": "🐉 Maxluqlar jangiga chaqiraman!",
                        "poyga": "🧹 Supurgi poygasiga chaqiraman!"}[action]
                message = await hpcup.post_chat_message(target, uid, text, None, **{action: mid})
                await hpcup.eski_takliflarni_ochir(target, uid, message["id"])
                await hpcup.mark_chat_read(target, uid, message["id"])
                chat_wake(target)
                if target.startswith("dm:"):
                    hppochta.shaxsiy(dm_peer, uid, user.get("first_name"), text, target, message["id"])
                return cors(web.json_response({"ok": True, "message": message, "game_id": mid}))

            text = (body.get("text") or "").strip()
            if not text or len(text) > 1000:
                return cors(web.json_response({"error": "invalid message"}, status=400))

            # Internet uzilib, ilova xabarni qayta yuborsa - ikkinchi nusxa yozilmaydi.
            cid = str(body.get("cid") or "")[:40]
            if cid and (uid, cid) in chat_cids:
                return cors(web.json_response({"ok": True, "message": chat_cids[(uid, cid)]}))

            retry = chat_slow(chat_sent, uid, CHAT_LIMIT)
            if retry:
                return cors(web.json_response({"error": "slow", "retry": retry}, status=429))
                
            try:
                await hpcup.touch_user(uid, user.get("first_name"), user.get("username"))
            except Exception:
                pass
                
            message = await hpcup.post_chat_message(target, uid, text, chat_int(body.get("reply_to")))
            chat_typing.get(target, {}).pop(uid, None)
            # Yozgan odam chatni ko'rib turibdi - o'z xabarigacha hammasi o'qilgan.
            await hpcup.mark_chat_read(target, uid, message["id"])
            if cid:
                message["cid"] = cid
                chat_cids[(uid, cid)] = message
                chat_cid_of[message["id"]] = (uid, cid)
                while len(chat_cid_of) > 500:
                    chat_cids.pop(chat_cid_of.pop(next(iter(chat_cid_of))), None)
            chat_wake(target)
            if target.startswith("dm:"):
                # 1 daqiqada o'qilmasa - boyo'g'li xat olib boradi; javob yozgan odamning o'z xati yopiladi
                hppochta.shaxsiy(dm_peer, uid, user.get("first_name"), text, target, message["id"])
                await hppochta.dm_oqidi(uid, dm_peer)
            result = {"ok": True, "message": message}
            if not body.get("v"):
                # Eski ilova butun ro'yxatni kutadi.
                result["messages"] = await hpcup.get_chat_messages(target, 50)
            return cors(web.json_response(result))

    app.router.add_route("*", "/api/chat", api_chat)

    # Shaxmat: jonli o'yinlarda hakam - server (hpchess.py). O'yin boshlansa
    # yoki tugasa, chatdagi taklif kartasi hamma uchun jonli yangilanadi.
    async def chess_changed(game_id):
        for room_key in await hpcup.chat_bump_chess(game_id):
            chat_wake(room_key)
    _cfg["chess_changed"] = chess_changed

    async def duel_changed(match_id):
        for room_key in await hpcup.chat_bump_duel(match_id):
            chat_wake(room_key)
    hpduel._cfg["dost_ozgardi"] = duel_changed

    def oyin_changed(kol):
        async def fn(match_id):
            for room_key in await hpcup.chat_bump_oyin(kol, match_id):
                chat_wake(room_key)
        return fn
    hptosh._cfg["dost_ozgardi"] = oyin_changed("tosh")
    hpmjang._cfg["dost_ozgardi"] = oyin_changed("mjang")
    hppoyga._cfg["dost_ozgardi"] = oyin_changed("poyga")
    hpchess.register(app, _cfg)

    logging.info("Xogvarts kubogi 3.0 ulandi (e'lon: %s)",
                 "yoqilgan" if ANNOUNCE else "o'chirilgan")
