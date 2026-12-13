"""HAX_NON_ROOT Telegram bot — independent implementation for Nacer_22."""
from __future__ import annotations

import asyncio
import base64
import html
import hashlib
import io
import ipaddress
import json
import logging
import time
from datetime import datetime

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import BadRequest, NetworkError
from telegram.request import HTTPXRequest
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, filters

from config import ADMIN_IDS, BOT_BRAND, OWNER_BRAND, SUPPORT_CHANNEL, BOT_TOKEN
from hax_api import hax_api, HaxApiError
import storage as db

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
log = logging.getLogger(BOT_BRAND)


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def esc(value: object) -> str:
    return html.escape(str(value or ""), quote=False)


def fmt(value: object) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def duration_label(seconds: int) -> str:
    seconds = int(seconds)
    units = ((2592000, "شهر"), (604800, "أسبوع"), (86400, "يوم"), (3600, "ساعة"), (60, "دقيقة"), (1, "ثانية"))
    for size, label in units:
        if seconds >= size and seconds % size == 0:
            n = seconds // size
            if label == "ساعة" and n == 1: return "ساعة واحدة"
            if label == "يوم" and n == 1: return "يوم واحد"
            return f"{n} {label}"
    return f"{seconds} ثانية"



def find_code_owner(code: str) -> str:
    target = str(code or "").strip().casefold()
    if not target:
        return "غير معروف"
    for user_id, profile in db.all_users().items():
        for owned in profile.get("keys", []):
            if str(owned.get("code", "")).strip().casefold() == target:
                name = str(profile.get("first_name") or "مستخدم")[:60]
                username = str(profile.get("username") or "").strip()
                suffix = f" (@{username})" if username else ""
                return f"{name}{suffix} · Telegram ID {user_id}"
    return "غير مسجل كملكية في البوت"


def server_key_owner(key: dict) -> str:
    owner = find_code_owner(key.get("code", ""))
    if owner != "غير مسجل كملكية في البوت":
        return owner
    return str(key.get("resellerLabel") or "الإدارة / لوحة الموقع")


def code_fingerprint(code: str) -> str:
    return hashlib.sha256(str(code or "").encode("utf-8")).hexdigest()[:20]


def main_keyboard(uid: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🔑 شراء مفتاح", callback_data="menu:buy"), InlineKeyboardButton("💎 مفاتيحي", callback_data="menu:keys")],
        [InlineKeyboardButton("🛍️ المتجر", callback_data="menu:shop"), InlineKeyboardButton("🎒 مشترياتي", callback_data="menu:purchases")],
        [InlineKeyboardButton("♻️ إعادة ضبط المفتاح", callback_data="menu:reset")],
        [InlineKeyboardButton("🎁 الهدية اليومية", callback_data="menu:daily"), InlineKeyboardButton("💰 رصيدي", callback_data="menu:balance")],
        [InlineKeyboardButton("👥 دعوة الأصدقاء", callback_data="menu:referral"), InlineKeyboardButton("📊 إحصائياتي", callback_data="menu:stats")],
    ]
    if SUPPORT_CHANNEL:
        rows.append([InlineKeyboardButton("📢 قناة الدعم", url=SUPPORT_CHANNEL)])
    if is_admin(uid):
        rows.append([InlineKeyboardButton("⚙️ لوحة إدارة HAX_NON_ROOT", callback_data="admin:panel")])
    return InlineKeyboardMarkup(rows)


def back_keyboard(target: str = "menu:home") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ رجوع", callback_data=target)]])


def admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎁 إنشاء رابط هدية 🌐", callback_data="admin:gift:create")],
        [InlineKeyboardButton("🌍 زوار الموقع والحظر", callback_data="admin:site")],
        [InlineKeyboardButton("🗂️ إدارة ملف اشتراك 7WAY.json", callback_data="admin:subscription:upload")],
        [InlineKeyboardButton("🔐 مفاتيح موقع HAPP REDLINE", callback_data="admin:happ-site")],
        [InlineKeyboardButton("📈 نظرة عامة", callback_data="admin:overview"), InlineKeyboardButton("🔑 إنشاء مفاتيح", callback_data="admin:create")],
        [InlineKeyboardButton("📋 جميع المفاتيح", callback_data="admin:keys"), InlineKeyboardButton("🔎 فحص كود", callback_data="admin:check")],
        [InlineKeyboardButton("🔧 صيانة التطبيق", callback_data="admin:maintenance"), InlineKeyboardButton("📢 القنوات المطلوبة", callback_data="admin:channels")],
        [InlineKeyboardButton("👥 المستخدمون", callback_data="admin:users"), InlineKeyboardButton("💰 تعديل النقاط", callback_data="admin:give")],
        [InlineKeyboardButton("🛍️ إضافة منتج", callback_data="admin:addproduct"), InlineKeyboardButton("📦 إدارة المنتجات", callback_data="admin:products")],
        [InlineKeyboardButton("📣 رسالة جماعية", callback_data="admin:broadcast"), InlineKeyboardButton("💾 نسخة احتياطية", callback_data="admin:backup")],
        [InlineKeyboardButton("🛡️ مركز الحماية", callback_data="admin:security"),
         InlineKeyboardButton("📊 إحصائيات البوت", callback_data="admin:stats")],
        [InlineKeyboardButton("⬅️ القائمة الرئيسية", callback_data="menu:home")],
    ])


async def send_home(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    info = db.get_user(user.id) or {}
    text = (
        f"👋 أهلاً <b>{esc(user.first_name)}</b>\n\n"
        f"<b>{BOT_BRAND}</b> · {OWNER_BRAND}\n"
        f"💰 رصيدك: <b>{fmt(info.get('points', 0))}</b> نقطة\n"
        f"🔑 مفاتيحك: <b>{len(info.get('keys', []))}</b>\n\n"
        "اختر الخدمة من القائمة:"
    )
    markup = main_keyboard(user.id)
    if update.callback_query:
        await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    elif update.message:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def check_required_channels(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> tuple[bool, list[dict]]:
    """Verify membership in every required Telegram channel/group.

    Invalid entries pointing to this bot itself are removed from persistent
    settings. This avoids an old @bot_username entry blocking every user.
    """
    settings = db.get_settings()
    configured = settings.get("required_channels", [])
    try:
        bot_info = await context.bot.get_me()
        bot_id = bot_info.id
        bot_username = (bot_info.username or "").lstrip("@").lower()
    except Exception as exc:
        log.warning("Could not resolve bot identity before membership check: %s", exc)
        bot_id = getattr(context.bot, "id", None)
        bot_username = (getattr(context.bot, "username", "") or "").lstrip("@").lower()

    channels = []
    removed_self = 0
    missing = []

    for ch in configured:
        if not isinstance(ch, dict):
            missing.append({"title": "إعداد قناة غير صالح", "_check_error": True})
            log.error("Invalid required channel entry (expected object): %r", ch)
            continue

        raw_chat_id = str(ch.get("chat_id", "")).strip()
        normalized = raw_chat_id.lstrip("@").lower()
        if normalized.startswith(("https://t.me/", "http://t.me/", "https://telegram.me/")):
            normalized = normalized.rsplit("/", 1)[-1].split("?", 1)[0].lstrip("@").lower()

        is_self = (
            (bot_id is not None and raw_chat_id == str(bot_id))
            or (bool(bot_username) and normalized == bot_username)
        )
        if is_self:
            removed_self += 1
            log.error("Removing invalid required-subscription entry pointing to this bot: %s", raw_chat_id)
            continue

        channels.append(ch)

    if removed_self:
        db.update_settings({"required_channels": channels})
        log.warning("Removed %s invalid self-bot subscription entr%s from settings",
                    removed_self, "y" if removed_self == 1 else "ies")

    for ch in channels:
        chat_id = ch.get("chat_id")
        if chat_id is None or str(chat_id).strip() == "":
            problem = dict(ch)
            problem["_check_error"] = True
            missing.append(problem)
            log.error("A required channel/group has no chat_id: %r", ch)
            continue

        try:
            member = await context.bot.get_chat_member(chat_id, user_id)
            raw_status = getattr(member, "status", "")
            status_value = getattr(raw_status, "value", None)
            status_name = getattr(raw_status, "name", None)
            status = str(status_value or status_name or raw_status).lower()
            joined = status in ("creator", "owner", "administrator", "member")
            if status == "restricted":
                joined = bool(getattr(member, "is_member", False))
            if not joined:
                missing.append(dict(ch))
                log.info("Required membership missing: chat=%s user=%s status=%s",
                         chat_id, user_id, status)
        except Exception as exc:
            log.warning("Membership check failed for chat %s (user %s): %s",
                        chat_id, user_id, exc)
            problem = dict(ch)
            problem["_check_error"] = True
            missing.append(problem)

    return not missing, missing

def channel_check_message(missing: list[dict]) -> str:
    if any(ch.get("_self_bot") for ch in missing):
        return (
            "⚠️ إعداد الاشتراك الإجباري غير صحيح: الرابط المحفوظ يفتح البوت نفسه "
            "بدلاً من القناة أو المجموعة المطلوبة.\n\n"
            "يجب على مالك البوت حذف الرابط الخاطئ وإضافة مجموعة HAX NON ROOT "
            "باستخدام الأمر /addchannel من داخل المجموعة بعد ترقية البوت إلى مشرف."
        )
    if any(ch.get("_check_error") for ch in missing):
        return (
            "⚠️ تعذّر على البوت فحص العضوية في قناة أو مجموعة مطلوبة.\n\n"
            "يجب أن يكون البوت مشرفاً في كل قناة أو مجموعة مطلوبة، "
            "ثم يعيد مالك البوت إضافتها من الأمر /addchannel. "
            "هذا خطأ في إعدادات الفحص وليس دليلاً على أنك لم تشترك."
        )
    return "❌ لم يكتمل اشتراكك في جميع القنوات والمجموعات المطلوبة. اشترك أولاً ثم اضغط تحقق."


def channel_keyboard(channels: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for channel in channels:
        url = str(channel.get("url") or "").strip()
        if not url:
            chat_id = str(channel.get("chat_id", "")).strip()
            if chat_id.startswith("@"):
                url = f"https://t.me/{chat_id[1:]}"
        if url.startswith(("https://t.me/", "https://telegram.me/")):
            rows.append([InlineKeyboardButton("📢 " + str(channel.get("title", "قناة/مجموعة"))[:50], url=url)])
    rows.append([InlineKeyboardButton("✅ تحقّق من الاشتراك", callback_data="user:checksub")])
    return InlineKeyboardMarkup(rows)



def gift_claim_message(result: dict) -> str:
    status = result.get("status")
    if status == "claimed":
        return (
            "🎉 <b>مبروك! استلمت هديتك بنجاح</b>\n\n"
            f"🎁 تمت إضافة <b>{fmt(result.get('points', 0))}</b> نقطة إلى رصيدك.\n"
            f"💰 رصيدك الآن: <b>{fmt(result.get('balance', 0))}</b> نقطة."
        )
    if status == "already_claimed":
        return "💛 لقد استلمت هذه الهدية من قبل. لا يمكن استخدام الرابط نفسه أكثر من مرة للحساب الواحد."
    if status == "expired":
        return "⛔ انتهى هذا الرابط! اكتمل عدد المستفيدين المحدد لهذه الهدية. 🎁"
    if status == "user_not_found":
        return "⚠️ تعذر العثور على حسابك. أرسل /start ثم افتح رابط الهدية مجدداً."
    return "⚠️ رابط الهدية غير صالح أو لم يعد موجوداً."


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or update.message is None or context.user_data is None:
        return
    start_arg = context.args[0] if context.args else ""
    gift_token = start_arg[5:] if start_arg.startswith("gift_") else ""
    if gift_token:
        context.user_data["pending_gift_token"] = gift_token
    ref_code = "" if gift_token else start_arg
    profile, created, referrer = db.register_user(user.id, user.first_name or "", user.username or "", ref_code)
    if created and referrer:
        try:
            await context.bot.send_message(referrer, f"🎉 انضم مستخدم عبر رابطك! حصلت على نقاط الإحالة.\nرصيدك الآن: {fmt((db.get_user(referrer) or {}).get('points', 0))}")
        except Exception:
            pass
    if profile.get("is_banned") and not is_admin(user.id):
        await update.message.reply_text("🚫 حسابك محظور من استخدام البوت.")
        return
    if not is_admin(user.id):
        try:
            state = await asyncio.to_thread(hax_api.maintenance)
            if state.get("maintenance", {}).get("client"):
                await update.message.reply_text(db.get_settings().get("maintenance_message", "البوت تحت الصيانة."))
                return
        except HaxApiError as exc:
            log.warning("Maintenance status check failed: %s", exc)
        ok, missing = await check_required_channels(user.id, context)
        if not ok:
            await update.message.reply_text(channel_check_message(missing), reply_markup=channel_keyboard(missing))
            return
    pending_gift = context.user_data.pop("pending_gift_token", None)
    if pending_gift:
        result = db.claim_gift(pending_gift, user.id)
        await update.message.reply_text(gift_claim_message(result), parse_mode=ParseMode.HTML,
                                        reply_markup=main_keyboard(user.id))
        return
    if created:
        for aid in ADMIN_IDS:
            if aid != user.id:
                try:
                    await context.bot.send_message(aid, f"🆕 مستخدم جديد في {BOT_BRAND}\n👤 {esc(user.first_name)}\n🆔 <code>{user.id}</code>", parse_mode=ParseMode.HTML)
                except Exception:
                    pass
    await send_home(update, context)


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or update.message is None:
        return
    if not is_admin(user.id):
        await update.message.reply_text("⛔ هذا الأمر للإدارة فقط.")
        return
    await update.message.reply_text("⚙️ لوحة إدارة HAX_NON_ROOT", reply_markup=admin_keyboard())


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    try:
        await q.answer()
    except NetworkError as exc:
        log.warning("Could not acknowledge callback query; continuing handler: %s", exc)
    uid = q.from_user.id
    data = q.data or ""
    user = db.get_user(uid)
    if user and user.get("is_banned") and not is_admin(uid):
        await q.edit_message_text("🚫 حسابك محظور.")
        return

    if data == "menu:home":
        await send_home(update, context)
        return
    if data == "user:checksub":
        ok, missing = await check_required_channels(uid, context)
        if ok:
            pending_gift = context.user_data.pop("pending_gift_token", None)
            if pending_gift:
                result = db.claim_gift(pending_gift, uid)
                await q.edit_message_text(gift_claim_message(result), parse_mode=ParseMode.HTML,
                                          reply_markup=main_keyboard(uid))
                return
            try:
                await q.edit_message_text("✅ تم التحقق من الاشتراك.")
            except BadRequest as exc:
                if "Message is not modified" not in str(exc):
                    raise
            await send_home(update, context)
        else:
            try:
                await q.edit_message_text(channel_check_message(missing), reply_markup=channel_keyboard(missing))
            except BadRequest as exc:
                if "Message is not modified" not in str(exc):
                    raise
        return

    if data == "menu:buy":
        settings = db.get_settings()
        durations = settings.get("key_durations", {})
        rows = []
        for seconds, price in sorted(durations.items(), key=lambda item: int(item[0])):
            rows.append([InlineKeyboardButton(f"⏱ {duration_label(int(seconds))} — {fmt(price)} نقطة", callback_data=f"buy:{seconds}")])
        rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home")])
        await q.edit_message_text(f"🔑 <b>شراء مفتاح HAX</b>\nرصيدك الحالي: <b>{fmt((user or {}).get('points', 0))}</b> نقطة\nاختر المدة:", parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("buy:"):
        debited = False
        api_key_created = False
        price = -1
        try:
            seconds = int(data.split(":", 1)[1])
            price = int(db.get_settings().get("key_durations", {}).get(str(seconds), -1))
            if price < 0 or not db.debit_points(uid, price):
                await q.edit_message_text("❌ رصيدك غير كافٍ أو هذه المدة غير متاحة.", reply_markup=back_keyboard("menu:buy"))
                return
            debited = True
            keys = await asyncio.to_thread(hax_api.create_keys, seconds * 1000, 1, 1)
            if not keys:
                raise HaxApiError("لم يُرجع الخادم أي مفتاح.")
            api_key_created = True
            key = keys[0]
            db.add_owned_key(uid, {"id": key["id"], "code": key["code"], "duration_ms": seconds * 1000, "duration_label": duration_label(seconds), "created_at": key.get("createdAt", ""), "last_reset": 0})
            await q.edit_message_text(
                "✅ <b>تم إنشاء مفتاحك بنجاح!</b>\n\n"
                f"🔑 الكود: <code>{esc(key['code'])}</code>\n"
                f"⏱ المدة: <b>{duration_label(seconds)}</b>\n"
                "⌛ يبدأ احتساب الصلاحية عند أول تفعيل وفق نظام خادمك.\n\nاحتفظ بالكود ولا تشاركه.",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💎 مفاتيحي", callback_data="menu:keys")], [InlineKeyboardButton("⬅️ القائمة", callback_data="menu:home")]]),
            )
        except HaxApiError as exc:
            if debited and not api_key_created:
                db.add_points(uid, price)
            await q.edit_message_text(f"⚠️ تعذر إنشاء المفتاح: {esc(exc)}", reply_markup=back_keyboard("menu:buy"), parse_mode=ParseMode.HTML)
        except Exception:
            log.exception("Key purchase failed")
            await q.edit_message_text("حدث خطأ أثناء شراء المفتاح. إن خُصم رصيدك ولم يصلك الكود، تواصل مع الإدارة.", reply_markup=back_keyboard("menu:buy"))
        return

    if data == "menu:keys":
        owned = (user or {}).get("keys", [])
        if not owned:
            await q.edit_message_text("📭 لا تملك مفاتيح بعد.", reply_markup=back_keyboard())
            return
        rows = []
        text = "💎 <b>مفاتيحك</b>\n\n"
        for key in owned[-15:][::-1]:
            text += f"🔑 <code>{esc(key.get('code'))}</code>\n⏱ {esc(key.get('duration_label', ''))}\n\n"
            rows.append([InlineKeyboardButton("♻️ إعادة ضبط " + str(key.get("code", ""))[:12], callback_data=f"reset:{key.get('id')}")])
        rows.append([InlineKeyboardButton("⬅️ القائمة", callback_data="menu:home")])
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))
        return

    if data == "menu:reset":
        owned = (user or {}).get("keys", [])
        rows = [[InlineKeyboardButton(str(k.get("code", "مفتاح"))[:22], callback_data=f"reset:{k.get('id')}")] for k in owned[-20:]]
        rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home")])
        await q.edit_message_text("اختر المفتاح الذي تريد إزالة أجهزته المسجلة منه:", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("reset:"):
        key_id = data.split(":", 1)[1]
        own = next((k for k in (user or {}).get("keys", []) if k.get("id") == key_id), None)
        if not own:
            await q.edit_message_text("❌ لا يمكن العثور على هذا المفتاح في حسابك.", reply_markup=back_keyboard())
            return
        last_reset = int(own.get("last_reset", 0))
        wait = 12 * 3600 - (int(time.time()) - last_reset)
        if wait > 0 and not is_admin(uid):
            await q.edit_message_text(f"⏳ يمكنك إعادة ضبط هذا المفتاح بعد {wait // 3600} ساعة و{(wait % 3600) // 60} دقيقة.", reply_markup=back_keyboard("menu:keys"))
            return
        try:
            result = await asyncio.to_thread(hax_api.reset_key, key_id)
            def update_reset(data_store):
                for item in data_store["users"].get(str(uid), {}).get("keys", []):
                    if item.get("id") == key_id:
                        item["last_reset"] = int(time.time())
                        break
            db.mutate(update_reset)
            await q.edit_message_text(f"✅ تمت إعادة ضبط المفتاح.\nعدد الأجهزة التي أزيلت: {fmt(result.get('resetDevices', 0))}", reply_markup=back_keyboard("menu:keys"))
        except HaxApiError as exc:
            await q.edit_message_text(f"❌ فشلت إعادة الضبط: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("menu:keys"))
        return

    if data == "menu:balance":
        await q.edit_message_text(f"💰 رصيدك الحالي: <b>{fmt((user or {}).get('points', 0))}</b> نقطة", parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
        return
    if data == "menu:daily":
        settings = db.get_settings()
        cooldown = int(settings.get("daily_gift_cooldown", 86400))
        last = int((user or {}).get("last_daily_gift", 0))
        remaining = cooldown - (int(time.time()) - last)
        if remaining > 0:
            await q.edit_message_text(f"🎁 حصلت على هديتك بالفعل.\nالعودة بعد {remaining // 3600} ساعة و{(remaining % 3600) // 60} دقيقة.", reply_markup=back_keyboard())
            return
        amount = 1  # قيمة الهدية اليومية ثابتة: نقطة واحدة
        def claim(data_store):
            item = data_store["users"].get(str(uid))
            if not item or int(item.get("last_daily_gift", 0)) + cooldown > int(time.time()):
                return False
            item["last_daily_gift"] = int(time.time())
            item["points"] = int(item.get("points", 0)) + amount
            data_store["stats"]["points_issued"] += amount
            return True
        if db.mutate(claim):
            await q.edit_message_text(f"🎉 استلمت هديتك اليومية: <b>+{amount}</b> نقطة!", parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
        else:
            await q.edit_message_text("لقد استلمت الهدية بالفعل.", reply_markup=back_keyboard())
        return
    if data == "menu:referral":
        code = (user or {}).get("referral_code", "")
        bot_username = (await context.bot.get_me()).username
        link = f"https://t.me/{bot_username}?start={code}"
        await q.edit_message_text(f"👥 <b>رابط دعوتك</b>\n\n<code>{link}</code>\n\nمكافأة الإحالة: {fmt(db.get_settings().get('referral_points', 5))} نقطة عن كل مستخدم جديد.", parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
        return
    if data == "menu:stats":
        await q.edit_message_text(f"📊 <b>إحصائياتك</b>\nعدد الإحالات: {fmt((user or {}).get('total_referrals', 0))}\nعدد المفاتيح: {len((user or {}).get('keys', []))}\nعدد المشتريات: {len((user or {}).get('purchases', []))}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
        return
    if data == "menu:shop":
        products = db.all_products()
        active = [(pid, p) for pid, p in products.items() if p.get("active", True)]
        if not active:
            await q.edit_message_text("🛍️ المتجر لا يحتوي على منتجات حالياً.", reply_markup=back_keyboard())
            return
        rows = [[InlineKeyboardButton(f"{p['name'][:30]} — {fmt(p['price'])} نقطة", callback_data=f"product:{pid}")] for pid, p in active]
        rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home")])
        await q.edit_message_text("🛍️ <b>المتجر</b>\nاختر المنتج:", parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))
        return
    if data.startswith("product:"):
        product_id = data.split(":", 1)[1]
        product = db.all_products().get(product_id)
        if not product or not product.get("active", True):
            await q.edit_message_text("المنتج غير متاح.", reply_markup=back_keyboard("menu:shop"))
            return
        price = int(product.get("price", 0))
        if not db.debit_points(uid, price):
            await q.edit_message_text("رصيدك غير كافٍ لشراء هذا المنتج.", reply_markup=back_keyboard("menu:shop"))
            return
        db.record_product_sale(uid, product_id)
        await q.edit_message_text(f"✅ تم شراء <b>{esc(product['name'])}</b>\n\n{esc(product.get('description', ''))}\n\n<b>محتوى المنتج:</b>\n<code>{esc(product.get('content', ''))}</code>", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("menu:shop"))
        return
    if data == "menu:purchases":
        purchases = (user or {}).get("purchases", [])
        if not purchases:
            await q.edit_message_text("لم تقم بأي عملية شراء بعد.", reply_markup=back_keyboard())
            return
        lines = [f"• {esc(p.get('name', 'منتج'))} — {datetime.fromtimestamp(int(p.get('at', 0))).strftime('%Y-%m-%d')}" for p in purchases[-15:][::-1]]
        await q.edit_message_text("🎒 <b>مشترياتك</b>\n\n" + "\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
        return

    if data.startswith("admin:") and not is_admin(uid):
        await q.edit_message_text("⛔ ليس لديك صلاحية الإدارة.")
        return
    if data == "admin:panel":
        await q.edit_message_text("⚙️ <b>لوحة إدارة HAX_NON_ROOT</b>", parse_mode=ParseMode.HTML, reply_markup=admin_keyboard())
        return

    if data in ("admin:security", "admin:security:refresh"):
        try:
            health, overview = await asyncio.gather(
                asyncio.to_thread(hax_api.health),
                asyncio.to_thread(hax_api.security_overview)
            )
            latest = overview.get("latestBackup") or {}
            latest_label = str(latest.get("createdAt") or "لا توجد نسخة بعد")
            status = "🟢 متصل" if health.get("ok") else "🔴 غير متاح"
            text = (
                "🛡️ <b>مركز حماية HAX_NON_ROOT</b>\\n\\n"
                f"🌐 خادم المفاتيح: <b>{status}</b>\\n"
                f"🔑 المفاتيح: <b>{fmt(overview.get('keys', 0))}</b>\\n"
                f"✅ النشطة: <b>{fmt(overview.get('activeKeys', 0))}</b>\\n"
                f"📱 أجهزة Happ المرتبطة: <b>{fmt(overview.get('deviceBound', 0))}</b>\\n"
                f"⚠️ محاولات فاشلة خلال 24 ساعة: <b>{fmt(overview.get('recentFailedAttempts', 0))}</b>\\n"
                f"🧾 سجلات التدقيق: <b>{fmt(overview.get('auditCount', 0))}</b>\\n"
                f"🔔 تنبيهات Telegram: <b>{'مفعلة' if overview.get('telegramConfigured') else 'غير مضبوطة'}</b>\\n"
                f"💾 تشفير النسخ الاحتياطية: <b>{'مفعل' if overview.get('backupConfigured') else 'غير مضبوط'}</b>\\n"
                f"🗄️ أحدث نسخة: <code>{esc(latest_label)}</code>\\n"
                f"🧹 الاحتفاظ بالنسخ: <b>{fmt(overview.get('backupRetention', 30))}</b>"
            )
            await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📱 الأجهزة والارتباطات", callback_data="admin:security:devices")],
                [InlineKeyboardButton("🧾 سجل تغييرات الإدارة", callback_data="admin:security:events")],
                [InlineKeyboardButton("💾 إنشاء نسخة احتياطية مشفرة", callback_data="admin:security:backup")],
                [InlineKeyboardButton("🔄 تحديث الحالة", callback_data="admin:security:refresh")],
                [InlineKeyboardButton("⬅️ لوحة الإدارة", callback_data="admin:panel")]
            ]))
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر فتح مركز الحماية: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel")
            )
        return

    if data == "admin:security:devices":
        try:
            devices = await asyncio.to_thread(hax_api.security_devices)
            if not devices:
                await q.edit_message_text(
                    "📱 <b>الأجهزة والارتباطات</b>\\nلا توجد مفاتيح أو أجهزة مسجلة حالياً.",
                    parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security")
                )
                return
            lines = ["📱 <b>الأجهزة المرتبطة بالمفاتيح</b>"]
            rows = []
            for item in devices[:12]:
                suffix = str(item.get("keySuffix") or "----")
                state = str(item.get("status") or "غير معروف")
                model = str(item.get("deviceModel") or "لم يتم تفعيل المفتاح")
                platform = str(item.get("platform") or "")
                last_seen = str(item.get("lastSeenAt") or item.get("activatedAt") or "لم يُستخدم بعد")
                hwid = "🔐 ربط Happ مؤكد" if item.get("happHwidBound") else "🟡 لم يُربط HWID بعد"
                lines.append(
                    f"🔑 المفتاح: <code>••••{esc(suffix)}</code> · {esc(state)}\\n"
                    f"📱 الجهاز: <b>{esc(model[:90])}</b>{(' · ' + esc(platform)) if platform else ''}\\n"
                    f"{hwid}\\n"
                    f"🕒 آخر استخدام: {esc(last_seen)}"
                )
                if item.get("id") and item.get("deviceModel"):
                    rows.append([InlineKeyboardButton(
                        "♻️ إلغاء ربط الجهاز للمفتاح ••••" + suffix,
                        callback_data="admin:security:unlink:" + str(item["id"])
                    )])
            rows.extend([
                [InlineKeyboardButton("🔄 تحديث", callback_data="admin:security:devices")],
                [InlineKeyboardButton("⬅️ مركز الحماية", callback_data="admin:security")]
            ])
            await q.edit_message_text(
                "\\n\\n".join(lines)[:3900],
                parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر جلب الأجهزة: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security")
            )
        return

    if data.startswith("admin:security:unlink:"):
        key_id = data.split(":", 3)[3]
        await q.edit_message_text(
            "⚠️ <b>تأكيد إلغاء ربط الجهاز</b>\\n"
            "سيُلغى تفعيل الجهاز الحالي ويُبطل رابط Happ القديم. سيحتاج صاحب المفتاح إلى إدخاله وتفعيله من جديد.\\n"
            "هل تريد المتابعة؟",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ نعم، إلغاء الربط", callback_data="admin:security:unlinkconfirm:" + key_id)],
                [InlineKeyboardButton("❌ تراجع", callback_data="admin:security:devices")]
            ])
        )
        return

    if data.startswith("admin:security:unlinkconfirm:"):
        key_id = data.split(":", 3)[3]
        try:
            result = await asyncio.to_thread(hax_api.unlink_security_device, key_id)
            await q.edit_message_text(
                f"✅ تم إلغاء ربط الجهاز.\\nعدد التفعيلات المحذوفة: <b>{fmt(result.get('unlinkedDevices', 0))}</b>",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security:devices")
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر إلغاء ربط الجهاز: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security:devices")
            )
        return

    if data == "admin:security:events":
        try:
            events = await asyncio.to_thread(hax_api.security_events, 20)
            if not events:
                await q.edit_message_text(
                    "🧾 <b>سجل تغييرات الإدارة</b>\\nلا توجد أحداث مسجلة.",
                    parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security")
                )
                return
            lines = ["🧾 <b>آخر تغييرات الإدارة والنظام</b>"]
            for item in events[:16]:
                actor = str(item.get("actorRole") or "system")
                event = str(item.get("eventType") or "event")
                target = str(item.get("targetType") or "system")
                stamp = str(item.get("at") or "")
                metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
                extra = []
                if metadata.get("keySuffix"):
                    extra.append("المفتاح ••••" + str(metadata["keySuffix"]))
                if metadata.get("reason"):
                    extra.append("السبب " + str(metadata["reason"]))
                lines.append(
                    f"• <b>{esc(event)}</b>\\n"
                    f"👤 المنفذ: {esc(actor)} · الهدف: {esc(target)}\\n"
                    f"🕒 {esc(stamp)}" +
                    (("\\nℹ️ " + esc(" · ".join(extra))) if extra else "")
                )
            await q.edit_message_text(
                "\\n\\n".join(lines)[:3900],
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security")
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر جلب سجل التغييرات: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security")
            )
        return

    if data == "admin:security:backup":
        try:
            backup = await asyncio.to_thread(hax_api.create_security_backup)
            await q.edit_message_text(
                "✅ <b>تم إنشاء نسخة احتياطية مشفرة لخادم HAX</b>\\n\\n"
                f"🗂️ الملف: <code>{esc(backup.get('id', 'غير معروف'))}</code>\\n"
                f"📦 الحجم: <b>{fmt(backup.get('sizeBytes', 0))}</b> بايت\\n"
                f"🕒 الوقت: {esc(backup.get('createdAt', ''))}\\n\\n"
                "🔐 النسخة محفوظة في تخزين الخادم ومشفرة. يمكنك متابعة حالتها من مركز الحماية.",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security")
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر إنشاء النسخة الاحتياطية: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:security")
            )
        return
    if data in ("admin:site", "admin:site:refresh"):
        try:
            overview = await asyncio.to_thread(hax_api.site_overview)
            text = (
                "🌍 <b>إدارة زوار موقع HAX_NON_ROOT</b>\\n\\n"
                f"👁️ الزوار المسجلون: <b>{fmt(overview.get('uniqueVisitors', 0))}</b>\\n"
                f"📊 الزيارات: <b>{fmt(overview.get('visits', 0))}</b>\\n"
                f"🗓️ زوار اليوم: <b>{fmt(overview.get('visitorsToday', 0))}</b>\\n"
                f"⏱️ آخر 24 ساعة: <b>{fmt(overview.get('visitorsLast24Hours', 0))}</b>\\n"
                f"🚫 عناوين IP المحظورة: <b>{fmt(overview.get('bannedIps', 0))}</b>\n"
                f"🔒 الزوار المحظورون: <b>{fmt(overview.get('bannedVisitors', 0))}</b>"
            )
            await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👁️ آخر الزوار", callback_data="admin:site:visitors"),
                 InlineKeyboardButton("🚫 قائمة المحظورين", callback_data="admin:site:bans")],
                [InlineKeyboardButton("📱 الأجهزة المحظورة مع IP والكود", callback_data="admin:site:blocked_devices")],
                [InlineKeyboardButton("🔎 البحث عن زائر", callback_data="admin:site:search")],
                [InlineKeyboardButton("🔓 رفع حظر IP بالعنوان", callback_data="admin:site:unban_ip"),
                 InlineKeyboardButton("🔑 المفاتيح المعطلة", callback_data="admin:keys:disabled")],
                [InlineKeyboardButton("🛡️ سجل الهجمات", callback_data="admin:site:attacks")],
                [InlineKeyboardButton("➕ حظر IP يدوياً", callback_data="admin:site:ban"),
                 InlineKeyboardButton("🔄 تحديث", callback_data="admin:site:refresh")],
                [InlineKeyboardButton("⬅️ لوحة الإدارة", callback_data="admin:panel")]
            ]))
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر جلب إحصائيات الموقع: {esc(exc)}", parse_mode=ParseMode.HTML,
                                      reply_markup=back_keyboard("admin:panel"))
        return

    if data == "admin:site:visitors":
        try:
            visitors = await asyncio.to_thread(hax_api.site_visitors, 8)
            if not visitors:
                await q.edit_message_text(
                    "👁️ <b>زوار الموقع</b>\\nلا توجد زيارات مسجلة حتى الآن. تأكد من رفع ملفات ربط التتبع إلى استضافة الموقع.",
                    parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
                )
                return
            lines = []
            rows = []
            for item in visitors[:8]:
                ip = str(item.get("ip", ""))
                lines.append(
                    f"• <code>{esc(ip)}</code> — {fmt(item.get('visitCount', 1))} زيارة\\n"
                    f"  آخر ظهور: {esc(item.get('lastSeenAt', 'غير معروف'))}\\n"
                    f"  الجهاز: {esc(item.get('deviceModel') or item.get('userAgent', 'غير معروف')[:90])} · {esc(item.get('platform') or '')}"
                )
                if item.get("id"):
                    rows.append([InlineKeyboardButton(
                        "ℹ️ تفاصيل الزائر والأكواد " + ip[:24],
                        callback_data="admin:site:visitor:" + str(item["id"])
                    )])
                    if not item.get("isBanned"):
                        rows.append([InlineKeyboardButton(
                            "🚫 حظر " + ip[:35],
                            callback_data="admin:site:banv:" + str(item["id"])
                        )])
            rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:site")])
            await q.edit_message_text(
                "👁️ <b>آخر زوار الموقع</b>\\n\\n" + "\\n\\n".join(lines),
                parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
            )
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر جلب الزوار: {esc(exc)}", parse_mode=ParseMode.HTML,
                                      reply_markup=back_keyboard("admin:site"))
        return


    if data.startswith("admin:site:visitor:"):
        visitor_id = data.split(":", 3)[3]
        try:
            visitors = await asyncio.to_thread(hax_api.site_visitors, 100)
            visitor = next((item for item in visitors if str(item.get("id")) == visitor_id), None)
            if not visitor:
                await q.edit_message_text("لم أعد أجد سجل هذا الزائر. حدّث قائمة الزوار.", reply_markup=back_keyboard("admin:site:visitors"))
                return
            ip = str(visitor.get("ip", ""))
            attacks = await asyncio.to_thread(hax_api.site_attacks, 200)
            keys = await asyncio.to_thread(hax_api.list_keys)
            related = [item for item in attacks if str(item.get("ip", "")) == ip and item.get("keyFingerprint")]
            matched = []
            seen = set()
            for attack in related:
                fingerprint = str(attack.get("keyFingerprint") or "")
                key = next((item for item in keys if code_fingerprint(item.get("code", "")) == fingerprint), None)
                if key and key.get("id") not in seen:
                    seen.add(key.get("id"))
                    matched.append(key)
            lines = [
                "👤 <b>تفاصيل زائر الموقع</b>",
                f"🌐 IP: <code>{esc(ip)}</code>",
                f"📱 الجهاز: {esc(visitor.get('deviceModel') or visitor.get('userAgent', 'غير معروف')[:140])}",
                f"🧭 النظام: {esc(visitor.get('platform') or 'غير معروف')}",
                f"📄 الصفحة: <code>{esc(visitor.get('page', '/'))}</code>",
                f"👁️ الزيارات: <b>{fmt(visitor.get('visitCount', 1))}</b>",
                f"🕒 آخر ظهور: {esc(visitor.get('lastSeenAt', 'غير معروف'))}",
                f"🚦 الحالة: {'🚫 محظور' if visitor.get('isBanned') else '🟢 غير محظور'}",
                "", "🔑 <b>الأكواد التي رُصد إرسالها من هذا العنوان:</b>"
            ]
            for key in matched[:8]:
                lines.append(
                    f"• <code>{esc(key.get('code', ''))}</code>\n"
                    f"  المالك: <b>{esc(server_key_owner(key))}</b>\n"
                    f"  الحالة: {esc(key.get('status', 'غير معروف'))}"
                )
            if not matched:
                lines.append("لا توجد محاولة أُرسل فيها كود معروف من هذا العنوان ضمن سجل الهجمات المتاح.")
            rows = []
            if ip and not visitor.get("isBanned"):
                rows.append([InlineKeyboardButton("🚫 حظر هذا IP", callback_data="admin:site:banip:" + ip)])
            for key in matched[:8]:
                if key.get("id"):
                    rows.append([InlineKeyboardButton(
                        "⛔ إظهار رسالة انتهاء المفتاح " + str(key.get("code", ""))[-4:],
                        callback_data="admin:key:disable:" + str(key["id"])
                    )])
            rows.extend([
                [InlineKeyboardButton("🚫 قائمة المحظورين / رفع الحظر", callback_data="admin:site:bans")],
                [InlineKeyboardButton("⬅️ آخر الزوار", callback_data="admin:site:visitors")]
            ])
            await q.edit_message_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر جلب تفاصيل الزائر: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site:visitors"))
        return

    if data == "admin:site:blocked_devices":
        try:
            devices = await asyncio.to_thread(hax_api.site_blocked_devices)
            if not devices:
                await q.edit_message_text(
                    "📱 <b>الأجهزة المحظورة</b>\nلا توجد أجهزة مرتبطة بحظر نشط حالياً.",
                    parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
                )
                return
            lines = ["📱 <b>جميع الأجهزة المحظورة</b>"]
            rows = []
            for item in devices[:12]:
                ip = str(item.get("ip") or "غير متاح")
                device = str(item.get("deviceName") or "جهاز غير معروف")[:100]
                platform = str(item.get("platform") or "")[:50]
                code = str(item.get("code") or "")
                owner = str(item.get("codeOwner") or "")
                lines.append(
                    f"📱 <b>{esc(device)}</b>{(' · ' + esc(platform)) if platform else ''}\n"
                    f"🌐 IP: <code>{esc(ip)}</code>\n"
                    f"🔑 الكود: <code>{esc(code)}</code>" if code else
                    f"📱 <b>{esc(device)}</b>{(' · ' + esc(platform)) if platform else ''}\n"
                    f"🌐 IP: <code>{esc(ip)}</code>\n🔑 الكود: غير مسجل"
                )
                if code and owner:
                    lines.append(f"👤 مالك الكود: <b>{esc(owner)}</b>")
                lines.append(
                    f"🚫 السبب: {esc(item.get('reason') or 'حظر أمني')}\n"
                    f"🕒 تاريخ الحظر: {esc(item.get('bannedAt') or item.get('createdAt') or 'غير معروف')}"
                )
                if item.get("banId"):
                    rows.append([InlineKeyboardButton(
                        "🔓 رفع حظر " + ip[:28],
                        callback_data="admin:site:unban:" + str(item["banId"])
                    )])
            rows.append([InlineKeyboardButton("🔄 تحديث القائمة", callback_data="admin:site:blocked_devices")])
            rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:site")])
            await q.edit_message_text("\n\n".join(lines)[:3900], parse_mode=ParseMode.HTML,
                                      reply_markup=InlineKeyboardMarkup(rows))
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر جلب الأجهزة المحظورة: {esc(exc)}",
                                      parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site"))
        return

    if data == "admin:site:bans":
        try:
            bans = await asyncio.to_thread(hax_api.site_bans)
            rows = []
            lines = []
            for item in bans[:20]:
                ip = str(item.get("ip", ""))
                lines.append(
                    f"🚫 <code>{esc(ip)}</code>\\n"
                    f"السبب: {esc(item.get('reason', 'حظر إداري'))}\\n"
                    f"التاريخ: {esc(item.get('createdAt', ''))}"
                )
                rows.append([InlineKeyboardButton(
                    "✅ رفع الحظر عن " + ip[:30],
                    callback_data="admin:site:unban:" + str(item.get("id", ""))
                )])
            rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:site")])
            await q.edit_message_text(
                "🚫 <b>عناوين IP المحظورة</b>\\n\\n" + ("\\n\\n".join(lines) if lines else "لا توجد عناوين محظورة."),
                parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
            )
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر جلب قائمة الحظر: {esc(exc)}", parse_mode=ParseMode.HTML,
                                      reply_markup=back_keyboard("admin:site"))
        return


    if data == "admin:site:attacks":
        try:
            attacks = await asyncio.to_thread(hax_api.site_attacks, 12)
            if not attacks:
                await q.edit_message_text(
                    "🛡️ <b>سجل الهجمات</b>\nلا توجد محاولات مصنفة حالياً.",
                    parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
                )
                return
            lines = []
            rows = []
            for item in attacks[:12]:
                ip = str(item.get("ip", ""))
                category = str(item.get("category", "unknown"))
                severity = str(item.get("severity", "info"))
                route = str(item.get("method", "GET")) + " " + str(item.get("route", "/"))
                device = str(item.get("userAgent", "غير متاح"))[:110]
                model = str(item.get("deviceModel", "") or item.get("platform", ""))[:80]
                key = str(item.get("attemptedKey") or "لم يُرسل مفتاح")
                registered_device = str(item.get("registeredDeviceModel") or "غير متاح")
                lines.append(
                    f"🚨 <b>{esc(category)}</b> · {esc(severity)}\n"
                    f"🌐 IP: <code>{esc(ip)}</code>\n"
                    f"📡 الطلب: <code>{esc(route[:130])}</code>\n"
                    f"📱 الجهاز المسجل على المفتاح: {esc(registered_device)}\n"
                    f"📱 جهاز المحاولة: {esc(model or 'غير متاح')}\n"
                    f"🧭 المتصفح: {esc(device)}\n"
                    f"🔑 المفتاح الكامل: <code>{esc(key)}</code>\n"
                    f"🕒 الوقت: {esc(item.get('at', ''))}\n"
                    f"الحالة: {'🚫 محظور' if item.get('banned') or item.get('autoBanned') else '🟡 مسجل'}"
                )
                if ip and not item.get("banned"):
                    rows.append([InlineKeyboardButton(
                        "🚫 حظر IP " + ip[:32],
                        callback_data="admin:site:banip:" + ip
                    )])
                if item.get("matchedKeyId"):
                    rows.append([InlineKeyboardButton(
                        "⛔ إظهار رسالة انتهاء المفتاح " + str(item.get("keySuffix") or "")[-4:],
                        callback_data="admin:site:banattackkey:" + str(item.get("id") or "")
                    )])
            rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:site")])
            await q.edit_message_text(
                "🛡️ <b>أحدث محاولات الهجوم</b>\n\n" + "\n\n".join(lines),
                parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر جلب سجل الهجمات: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
            )
        return

    if data.startswith("admin:site:banattackkey:"):
        attack_id = data.split(":", 3)[3]
        try:
            result = await asyncio.to_thread(hax_api.ban_site_attack_key, attack_id)
            code = str(result.get("code") or "مفتاح غير معروف")
            owner = str(result.get("owner") or "غير معروف")
            await q.edit_message_text(
                "⛔ <b>تم تفعيل رسالة انتهاء الصلاحية للمفتاح</b>\\n\\n"
                f"🔑 المفتاح: <code>{esc(code)}</code>\\n"
                f"👤 المالك: <b>{esc(owner)}</b>\\n"
                "لم تتغير حالة تفعيل المفتاح. ستظهر رسالة الانتهاء الفرنسية عند محاولة استخدامه.",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site:attacks")
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر ربط رسالة الانتهاء بالمفتاح: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site:attacks")
            )
        return

    if data.startswith("admin:site:banattack:"):
        attack_id = data.split(":", 3)[3]
        try:
            result = await asyncio.to_thread(hax_api.ban_site_attack, attack_id)
            ip = str(result.get("ip") or result.get("ban", {}).get("ip") or "عنوان غير معروف")
            await q.edit_message_text(
                f"✅ تم حظر عنوان IP <code>{esc(ip)}</code> حظراً دائماً.\\n"
                "لن ينتهي هذا الحظر تلقائياً بعد 24 ساعة. يمكن رفعه يدوياً من قائمة المحظورين.",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site:bans")
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر تنفيذ الحظر الدائم: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site:attacks")
            )
        return

    if data.startswith("admin:site:banip:"):
        ip = data.split(":", 3)[3]
        try:
            ipaddress.ip_address(ip)
            await asyncio.to_thread(hax_api.ban_site_ip, ip, "حظر من سجل الهجمات")
            await q.edit_message_text(
                f"✅ تم حظر <code>{esc(ip)}</code> من الموقع ولوحات الإدارة.",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
            )
        except ValueError:
            await q.edit_message_text("عنوان IP غير صالح.", reply_markup=back_keyboard("admin:site:attacks"))
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر الحظر: {esc(exc)}", parse_mode=ParseMode.HTML,
                                      reply_markup=back_keyboard("admin:site:attacks"))
        return

    if data == "admin:site:search":
        context.user_data.clear()
        context.user_data["flow"] = "admin_site_search"
        await q.edit_message_text(
            "🔎 <b>البحث عن زائر</b>\\nأرسل عنوان IP أو جزءاً من اسم المتصفح/الجهاز:",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
        )
        return


    if data == "admin:site:unban_ip":
        context.user_data.clear()
        context.user_data["flow"] = "admin_site_unban_ip"
        await q.edit_message_text(
            "🔓 <b>رفع حظر عنوان IP</b>\nأرسل عنوان IP الذي تريد السماح له بالدخول مجدداً:",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
        )
        return

    if data == "admin:site:ban":
        context.user_data.clear()
        context.user_data["flow"] = "admin_site_ban_ip"
        await q.edit_message_text(
            "🚫 <b>حظر عنوان IP</b>\\nأرسل عنوان IP ثم يمكن إضافة السبب بعد الرمز |\\n\\n"
            "<code>192.0.2.10 | محاولات إساءة استخدام</code>",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
        )
        return

    if data.startswith("admin:site:banv:"):
        visitor_id = data.split(":", 3)[3]
        try:
            result = await asyncio.to_thread(hax_api.ban_site_visitor, visitor_id)
            ip = result.get("ban", {}).get("ip", "الزائر")
            await q.edit_message_text(
                f"✅ تم حظر <code>{esc(ip)}</code> من دخول الموقع عبر عنوان IP.",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
            )
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر حظر الزائر: {esc(exc)}", parse_mode=ParseMode.HTML,
                                      reply_markup=back_keyboard("admin:site:visitors"))
        return

    if data.startswith("admin:site:unban:"):
        ban_id = data.split(":", 3)[3]
        try:
            result = await asyncio.to_thread(hax_api.unban_site_ip, ban_id)
            await q.edit_message_text(
                f"✅ تم رفع الحظر عن <code>{esc(result.get('ip', ''))}</code>.",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site:bans")
            )
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر رفع الحظر: {esc(exc)}", parse_mode=ParseMode.HTML,
                                      reply_markup=back_keyboard("admin:site:bans"))
        return


    if data == "admin:subscription:upload":
        if not is_admin(uid):
            await q.edit_message_text("⛔ هذا الإجراء للإدارة فقط.")
            return
        context.user_data.clear()
        context.user_data["flow"] = "admin_subscription_file_upload"
        await q.edit_message_text(
            "🗂️ <b>استبدال محتوى ملف الاشتراك</b>\n\n"
            "أرسل أي ملف كمستند، بأي اسم أو امتداد.\n"
            "📁 سيُحفظ محتوى أي مستند ترسله كما هو في ملف الاشتراك النشط <code>7WAY.json</code>.\n"
            "🔒 تُحفظ نسخة احتياطية مشفّرة تلقائياً قبل الاستبدال."
            "📦 الحد الأقصى: 4 ميغابايت.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("❌ إلغاء", callback_data="admin:subscription:cancel")
            ]])
        )
        return

    if data == "admin:subscription:cancel":
        if not is_admin(uid):
            await q.edit_message_text("⛔ هذا الإجراء للإدارة فقط.")
            return
        context.user_data.clear()
        await q.edit_message_text("تم إلغاء تحديث ملف الاشتراك.", reply_markup=admin_keyboard())
        return

    if data == "admin:subscription:confirm":
        if not is_admin(uid):
            await q.edit_message_text("⛔ هذا الإجراء للإدارة فقط.")
            return
        pending = context.user_data.get("pending_subscription_file_b64")
        filename = str(context.user_data.get("pending_subscription_filename") or "uploaded-file.bin")
        content_type = str(context.user_data.get("pending_subscription_mime") or "application/octet-stream")
        pending_at = float(context.user_data.get("pending_subscription_at") or 0)
        if not isinstance(pending, str) or not pending or time.time() - pending_at > 600:
            context.user_data.clear()
            await q.edit_message_text(
                "انتهت صلاحية الملف المعلّق. أرسل الملف من جديد.",
                reply_markup=admin_keyboard()
            )
            return
        context.user_data.pop("pending_subscription_file_b64", None)
        context.user_data.pop("pending_subscription_filename", None)
        context.user_data.pop("pending_subscription_mime", None)
        context.user_data.pop("pending_subscription_at", None)
        context.user_data["flow"] = "admin_subscription_file_uploading"
        await q.edit_message_text(
            "⏳ جارٍ حفظ نسخة احتياطية مشفّرة ثم استبدال محتوى <code>7WAY.json</code>...",
            parse_mode=ParseMode.HTML
        )
        try:
            result = await asyncio.to_thread(
                hax_api.replace_subscription_config, pending, filename, content_type
            )
            context.user_data.clear()
            await q.edit_message_text(
                "✅ <b>تم استبدال محتوى الملف بنجاح</b>\n\n"
                f"📁 الملف المستلم: <code>{esc(filename[:100])}</code>\n"
                f"📁 مكان الحفظ: <code>{esc(result.get('path', '7WAY.json'))}</code>\n"
                f"📦 الحجم: <b>{fmt(result.get('sizeBytes', 0))}</b> بايت\n"
                f"💾 النسخة الاحتياطية المشفّرة: <code>{esc(result.get('backupId', 'تم إنشاؤها'))}</code>\n"
                "✅ تم حفظ المحتوى الأصلي على التخزين الدائم وأصبح الملف النشط الذي تُقدّمه بوابة HAPP.",
                parse_mode=ParseMode.HTML,
                reply_markup=admin_keyboard()
            )
        except HaxApiError as exc:
            context.user_data.clear()
            await q.edit_message_text(
                f"⚠️ <b>لم يتم استبدال الملف</b>\n{esc(exc)}",
                parse_mode=ParseMode.HTML,
                reply_markup=admin_keyboard()
            )
        return

    if data == "admin:gift:create":
        context.user_data.clear()
        context.user_data["flow"] = "admin_gift_points"
        await q.edit_message_text(
            "🎁 <b>إنشاء رابط هدية جديد</b>\n\n"
            "🌟 أرسل عدد النقاط التي سيحصل عليها كل شخص يستخدم الرابط.\n"
            "مثال: 25",
            parse_mode=ParseMode.HTML,
            reply_markup=back_keyboard("admin:panel")
        )
        return
    if data == "admin:overview":
        try:
            result = await asyncio.to_thread(hax_api.overview)
            await q.edit_message_text(f"📈 <b>نظرة عامة على HAX</b>\nالموزعون: {fmt(result.get('resellers', 0))}\nالمفاتيح: {fmt(result.get('keys', 0))}\nالمفاتيح النشطة: {fmt(result.get('activeKeys', 0))}\nالرصيد الكلي للموزعين: {fmt(result.get('balance', 0))}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر جلب الإحصائيات: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:happ-site":
        try:
            keys = await asyncio.to_thread(hax_api.list_happ_site_keys)
            active = sum(1 for item in keys if item.get("isActive") and item.get("status") != "EXPIRED")
            await q.edit_message_text(
                "🔐 <b>مفاتيح موقع HAPP REDLINE فقط</b>\\n\\n"
                f"إجمالي الأكواد: <b>{fmt(len(keys))}</b>\\n"
                f"الأكواد المتاحة/النشطة: <b>{fmt(active)}</b>\\n\\n"
                "الصيغة: <code>HAX-XXXX-XXXX</code>\\n"
                "هذه الأكواد لا تعمل في مشروع HAX_NON_ROOT ولا تظهر للموزعين.",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ إنشاء أكواد للموقع", callback_data="admin:happ:create")],
                    [InlineKeyboardButton("📋 إدارة أكواد الموقع", callback_data="admin:happ:keys")],
                    [InlineKeyboardButton("🔄 تحديث", callback_data="admin:happ-site")],
                    [InlineKeyboardButton("⬅️ لوحة الإدارة", callback_data="admin:panel")]
                ])
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر فتح مفاتيح HAPP: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel")
            )
        return

    if data == "admin:happ:create":
        durations = db.get_settings().get("key_durations", {})
        rows = [[InlineKeyboardButton(duration_label(int(sec)), callback_data=f"admin:happ:duration:{sec}")]
                for sec in sorted(durations, key=int)]
        rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:happ-site")])
        await q.edit_message_text(
            "➕ <b>إنشاء أكواد HAPP REDLINE</b>\\nاختر مدة المفتاح. تبدأ المدة من أول استخدام.",
            parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
        )
        return

    if data.startswith("admin:happ:duration:"):
        seconds = int(data.rsplit(":", 1)[1])
        context.user_data["flow"] = "admin_happ_create_quantity"
        context.user_data["happ_duration_seconds"] = seconds
        await q.edit_message_text(
            f"المدة: <b>{esc(duration_label(seconds))}</b>\\nأرسل عدد الأكواد (1 إلى 50):\\n"
            "سيتم إنشاء أكواد بصيغة HAX-XXXX-XXXX خاصة بموقع فك التشفير فقط.",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:happ:create")
        )
        return

    if data == "admin:happ:keys":
        try:
            keys = await asyncio.to_thread(hax_api.list_happ_site_keys)
            if not keys:
                await q.edit_message_text(
                    "لا توجد أكواد HAPP REDLINE حتى الآن.",
                    reply_markup=back_keyboard("admin:happ-site")
                )
                return
            lines = ["🔐 <b>أكواد HAPP REDLINE — آخر المفاتيح</b>"]
            rows = []
            for item in keys[:12]:
                status = "منتهي" if item.get("status") == "EXPIRED" else (
                    "موقوف" if item.get("isActive") is False else (
                        "نشط" if item.get("started") else "لم يبدأ"
                    )
                )
                suffix = str(item.get("codeSuffix") or "----")
                lines.append(
                    f"• <code>HAX-****-{esc(suffix)}</code> — {esc(status)}\\n"
                    f"  المدة: {esc(item.get('durationLabel') or 'غير معروفة')}\\n"
                    f"  الانتهاء: {esc(item.get('expiresAt') or 'يبدأ عند أول تفعيل')}"
                )
                if item.get("id"):
                    if item.get("status") != "EXPIRED":
                        rows.append([InlineKeyboardButton(
                            ("⛔ إيقاف" if item.get("isActive") else "✅ تفعيل") + " ••••" + suffix,
                            callback_data="admin:happ:toggle:" + str(item["id"]) + ":" + ("0" if item.get("isActive") else "1")
                        )])
                    rows.append([InlineKeyboardButton(
                        "🗑 حذف ••••" + suffix,
                        callback_data="admin:happ:delete:" + str(item["id"])
                    )])
            rows.append([InlineKeyboardButton("🔄 تحديث القائمة", callback_data="admin:happ:keys")])
            rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:happ-site")])
            await q.edit_message_text(
                "\\n\\n".join(lines)[:3900],
                parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر جلب أكواد HAPP: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:happ-site")
            )
        return

    if data.startswith("admin:happ:toggle:"):
        parts = data.split(":")
        if len(parts) != 5:
            await q.answer("طلب غير صالح.", show_alert=True)
            return
        key_id, active = parts[3], parts[4] == "1"
        try:
            await asyncio.to_thread(hax_api.set_happ_site_key_active, key_id, active)
            await q.edit_message_text(
                "✅ تم تحديث حالة كود HAPP." if active else "⛔ تم إيقاف كود HAPP.",
                reply_markup=back_keyboard("admin:happ:keys")
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر تحديث الكود: {esc(exc)}", parse_mode=ParseMode.HTML,
                reply_markup=back_keyboard("admin:happ:keys")
            )
        return

    if data.startswith("admin:happ:delete:"):
        key_id = data.split(":", 3)[3]
        await q.edit_message_text(
            "⚠️ <b>تأكيد حذف كود HAPP</b>\\nسيُمنع هذا الكود من فتح موقع فك التشفير نهائياً.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ تأكيد الحذف", callback_data="admin:happ:deleteconfirm:" + key_id)],
                [InlineKeyboardButton("❌ إلغاء", callback_data="admin:happ:keys")]
            ])
        )
        return

    if data.startswith("admin:happ:deleteconfirm:"):
        key_id = data.split(":", 3)[3]
        try:
            await asyncio.to_thread(hax_api.delete_happ_site_key, key_id)
            await q.edit_message_text("✅ تم حذف كود HAPP نهائياً.", reply_markup=back_keyboard("admin:happ:keys"))
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر حذف الكود: {esc(exc)}", parse_mode=ParseMode.HTML,
                reply_markup=back_keyboard("admin:happ:keys")
            )
        return

    if data == "admin:create":
        durations = db.get_settings().get("key_durations", {})
        rows = [[InlineKeyboardButton(duration_label(int(sec)), callback_data=f"admin:duration:{sec}")] for sec in sorted(durations, key=int)]
        rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:panel")])
        await q.edit_message_text("🔑 اختر مدة المفاتيح التي تريد إنشاءها مباشرة على خادم HAX:", reply_markup=InlineKeyboardMarkup(rows))
        return
    if data.startswith("admin:duration:"):
        seconds = int(data.rsplit(":", 1)[1])
        context.user_data["flow"] = "admin_create_quantity"
        context.user_data["duration_seconds"] = seconds
        await q.edit_message_text(f"المدة: {duration_label(seconds)}\nأرسل عدد المفاتيح (1 إلى 50):", reply_markup=back_keyboard("admin:create"))
        return

    if data == "admin:keys:disabled":
        try:
            keys = await asyncio.to_thread(hax_api.list_keys)
            disabled = [item for item in keys if item.get("isActive") is False or item.get("accessMessageBlocked") or str(item.get("status", "")).lower() in ("disabled", "banned", "inactive")]
            if not disabled:
                await q.edit_message_text("✅ لا توجد مفاتيح موقوفة أو مرتبطة برسالة رفض حالياً.", reply_markup=back_keyboard("admin:site"))
                return
            rows = []
            lines = ["🔑 <b>المفاتيح الموقوفة / رسائل الرفض</b>"]
            for item in disabled[:20]:
                code = str(item.get("code", ""))
                state = "رسالة انتهاء مخصصة" if item.get("accessMessageBlocked") else "تعطيل عادي"
                lines.append(f"• <code>{esc(code)}</code>\nالمالك: <b>{esc(server_key_owner(item))}</b>\nالحالة: {esc(state)}")
                rows.append([InlineKeyboardButton("♻️ إزالة الرفض / إعادة السماح " + code[-8:], callback_data="admin:key:enable:" + str(item.get("id", "")) )])
            rows.append([InlineKeyboardButton("⬅️ زوار الموقع", callback_data="admin:site")])
            await q.edit_message_text("\n\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر جلب المفاتيح: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site"))
        return

    if data.startswith("admin:key:disable:"):
        key_id = data.split(":", 3)[3]
        try:
            result = await asyncio.to_thread(hax_api.set_key_expired_message, key_id)
            key = result.get("key", {})
            await q.edit_message_text(
                "⛔ <b>تم ربط المفتاح برسالة انتهاء الصلاحية</b>\\n"
                f"🔑 المفتاح: <code>{esc(key.get('code', key_id))}</code>\\n"
                f"👤 المالك: <b>{esc(server_key_owner(key))}</b>\\n"
                "✅ لم تتغير حالة تفعيل المفتاح. ستظهر الرسالة التالية عند محاولة استخدامه:\\n"
                "<code>Votre clé a expiré. Veuillez en acheter une nouvelle ⛔</code>",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site:attacks")
            )
        except HaxApiError as exc:
            await q.edit_message_text(
                f"تعذر تعطيل المفتاح: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site:visitor")
            )
        return

    if data.startswith("admin:key:enable:"):
        key_id = data.split(":", 3)[3]
        try:
            result = await asyncio.to_thread(hax_api.set_key_active, key_id, True)
            key = result.get("key", {})
            await q.edit_message_text(
                f"✅ تمت إزالة رسالة الرفض وإعادة السماح بالكود <code>{esc(key.get('code', key_id))}</code>.\nالمالك: <b>{esc(server_key_owner(key))}</b>",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:keys:disabled")
            )
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر تفعيل الكود: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:keys:disabled"))
        return

    if data == "admin:keys":
        try:
            keys = await asyncio.to_thread(hax_api.list_keys)
            if not keys:
                await q.edit_message_text("لا توجد مفاتيح في خادم HAX.", reply_markup=back_keyboard("admin:panel"))
                return
            lines = []
            for item in keys[:15]:
                lines.append(
                    f"• <code>{esc(item.get('code', ''))}</code> — {esc(item.get('status', 'UNKNOWN'))} — {esc(item.get('durationLabel', ''))}\n"
                    f"  المالك: <b>{esc(server_key_owner(item))}</b>"
                )
            await q.edit_message_text("📋 <b>أحدث المفاتيح في خادمك</b>\n\n" + "\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر جلب المفاتيح: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:check":
        context.user_data["flow"] = "admin_check_code"
        await q.edit_message_text("أرسل الكود الذي تريد فحصه:", reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:maintenance":
        try:
            state = await asyncio.to_thread(hax_api.maintenance)
            active = bool(state.get("maintenance", {}).get("client"))
            await q.edit_message_text(f"حالة صيانة التطبيق: {'🔴 مفعلة' if active else '🟢 متوقفة'}", reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔴 تفعيل الصيانة" if not active else "🟢 إيقاف الصيانة", callback_data=f"admin:mainttoggle:{0 if active else 1}")],
                [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:panel")],
            ]))
        except HaxApiError as exc:
            await q.edit_message_text(f"تعذر قراءة حالة الصيانة: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        return
    if data.startswith("admin:mainttoggle:"):
        active = data.endswith(":1")
        try:
            await asyncio.to_thread(hax_api.set_maintenance, active)
            await q.edit_message_text(f"✅ {'تم تفعيل' if active else 'تم إيقاف'} صيانة التطبيق على خادم HAX.", reply_markup=back_keyboard("admin:panel"))
        except HaxApiError as exc:
            await q.edit_message_text(f"فشل تحديث الصيانة: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:users":
        users = db.all_users()
        recent = sorted(users.values(), key=lambda x: x.get("joined_at", 0), reverse=True)[:12]
        lines = [f"• {esc(u.get('first_name', 'مستخدم'))} — <code>{u['user_id']}</code> — {fmt(u.get('points', 0))} نقطة" for u in recent]
        await q.edit_message_text(f"👥 <b>المستخدمون: {len(users)}</b>\n\n" + ("\n".join(lines) if lines else "لا يوجد مستخدمون."), parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:give":
        context.user_data["flow"] = "admin_give_user"
        await q.edit_message_text("أرسل Telegram ID للمستخدم:", reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:broadcast":
        context.user_data["flow"] = "admin_broadcast"
        await q.edit_message_text("أرسل نص الرسالة الجماعية:", reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:backup":
        snapshot = json.dumps({"users": db.all_users(), "products": db.all_products(), "settings": db.get_settings(), "stats": db.stats()}, ensure_ascii=False, indent=2).encode("utf-8")
        document = io.BytesIO(snapshot)
        document.name = "HAX_NON_ROOT_backup.json"
        await context.bot.send_document(uid, document=document, caption="💾 نسخة احتياطية من بيانات البوت (لا تحتوي على أسرار الخادم).")
        return
    if data == "admin:stats":
        s = db.stats()
        await q.edit_message_text(f"📊 <b>إحصائيات {BOT_BRAND}</b>\nالمستخدمون: {fmt(s.get('total_users', 0))}\nالمنتجات: {fmt(s.get('total_products', 0))}\nالمفاتيح التي أنشأها البوت: {fmt(s.get('keys_created', 0))}\nالمنتجات المباعة: {fmt(s.get('products_sold', 0))}\nالنقاط الممنوحة: {fmt(s.get('points_issued', 0))}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:addproduct":
        context.user_data["flow"] = "product_name"
        await q.edit_message_text("أرسل اسم المنتج:", reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:products":
        products = db.all_products()
        if not products:
            await q.edit_message_text("لا توجد منتجات في المتجر.", reply_markup=back_keyboard("admin:panel"))
            return
        lines = [f"• {esc(p.get('name'))} — {fmt(p.get('price'))} نقطة — مبيعات: {fmt(p.get('sold_count', 0))}" for p in products.values()]
        await q.edit_message_text("🛍️ <b>منتجات المتجر</b>\n\n" + "\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        return
    if data == "admin:channels":
        channels = db.get_settings().get("required_channels", [])
        lines = [f"• {esc(c.get('title'))}: <code>{esc(c.get('chat_id'))}</code>" for c in channels]
        await q.edit_message_text("📢 <b>القنوات المطلوبة</b>\n\n" + ("\n".join(lines) if lines else "لا توجد قنوات مطلوبة.") + "\n\nلإضافة قناة أرسل /addchannel متبوعاً بمعرفها.", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:panel"))
        return



async def on_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Accept any file sent as a Telegram document from an authorized admin."""
    user = update.effective_user
    if not user or not is_admin(user.id):
        if update.message:
            await update.message.reply_text("⛔ رفع الملفات متاح للإدارة فقط.")
        return

    if context.user_data.get("flow") != "admin_subscription_file_upload":
        return

    document = update.message.document if update.message else None
    if document is None:
        return

    filename = str(document.file_name or "uploaded-file.bin").replace("\\", "_").replace("/", "_")[:160]
    if document.file_size is not None and document.file_size > 4 * 1024 * 1024:
        await update.message.reply_text("حجم الملف يتجاوز الحد المسموح (4 ميغابايت).")
        return

    try:
        telegram_file = await context.bot.get_file(document.file_id)
        raw_bytes = bytes(await telegram_file.download_as_bytearray())
        if not raw_bytes:
            await update.message.reply_text("الملف فارغ، أرسل ملفاً آخر.")
            return
        if len(raw_bytes) > 4 * 1024 * 1024:
            await update.message.reply_text("حجم الملف يتجاوز الحد المسموح (4 ميغابايت).")
            return

        file_b64 = base64.b64encode(raw_bytes).decode("ascii")
        content_type = str(document.mime_type or "application/octet-stream")[:120]
        digest = __import__("hashlib").sha256(raw_bytes).hexdigest()[:16]
        context.user_data["pending_subscription_file_b64"] = file_b64
        context.user_data["pending_subscription_filename"] = filename
        context.user_data["pending_subscription_mime"] = content_type
        context.user_data["pending_subscription_at"] = time.time()
        context.user_data["flow"] = "admin_subscription_file_confirm"

        await update.message.reply_text(
            "📥 <b>تم استلام الملف</b>\n\n"
            f"📄 الاسم: <code>{esc(filename)}</code>\n"
            f"🧾 النوع: <code>{esc(content_type)}</code>\n"
            f"📦 الحجم: <b>{fmt(len(raw_bytes))}</b> بايت\n"
            f"🔐 البصمة: <code>{digest}</code>\n\n"
            "سيُنسخ محتوى هذا الملف كما هو إلى <code>7WAY.json</code>، "
            "مع حفظ نسخة احتياطية مشفّرة من المحتوى السابق.\n\n"
            "هل تؤكد الاستبدال؟",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ تأكيد واستبدال 7WAY.json", callback_data="admin:subscription:confirm")],
                [InlineKeyboardButton("❌ إلغاء", callback_data="admin:subscription:cancel")]
            ])
        )
    except Exception as exc:
        log.exception("Could not receive subscription file")
        await update.message.reply_text(
            f"⚠️ تعذر استلام الملف: {esc(exc)}",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_keyboard()
        )


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or update.message is None or context.user_data is None:
        return
    flow = context.user_data.get("flow")
    if not flow:
        return
    uid = user.id
    message = (update.message.text or "").strip()
    if flow.startswith("admin_") or flow.startswith("product_"):
        if not is_admin(uid):
            context.user_data.clear()
            await update.message.reply_text("⛔ غير مصرح.")
            return
    if message.lower() in ("الغاء", "إلغاء", "/cancel"):
        context.user_data.clear()
        await update.message.reply_text("تم إلغاء العملية.", reply_markup=main_keyboard(uid))
        return

    if flow == "admin_happ_create_quantity":
        if not message.isdigit() or not 1 <= int(message) <= 50:
            await update.message.reply_text("أرسل رقماً من 1 إلى 50.", reply_markup=back_keyboard("admin:happ:create"))
            return
        quantity = int(message)
        seconds = int(context.user_data.get("happ_duration_seconds", 86400))
        context.user_data.clear()
        try:
            keys = await asyncio.to_thread(hax_api.create_happ_site_keys, seconds * 1000, quantity)
            if not keys:
                raise HaxApiError("لم يُرجع الخادم أكواد HAPP.")
            lines = [f"{index}. <code>{esc(item.get('code'))}</code>" for index, item in enumerate(keys, 1)]
            await update.message.reply_text(
                f"✅ <b>تم إنشاء {len(keys)} كود خاص بموقع HAPP REDLINE</b>\\n"
                f"⏳ المدة: {esc(duration_label(seconds))} من أول تفعيل\\n"
                "🔒 لا تعمل هذه الأكواد في HAX_NON_ROOT أو لوحة الموزعين.\\n\\n"
                + "\\n".join(lines)
                + "\\n\\n⚠️ احفظ الأكواد الآن؛ لن يعرضها النظام كاملة مرة أخرى.",
                parse_mode=ParseMode.HTML, reply_markup=admin_keyboard()
            )
        except HaxApiError as exc:
            await update.message.reply_text(
                f"⚠️ فشل إنشاء أكواد HAPP: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=admin_keyboard()
            )
        return

    if flow == "admin_create_quantity":
        if not message.isdigit() or not 1 <= int(message) <= 50:
            await update.message.reply_text("أرسل رقماً من 1 إلى 50.")
            return
        context.user_data["create_quantity"] = int(message)
        context.user_data["flow"] = "admin_create_devices"
        await update.message.reply_text("أرسل عدد الأجهزة المسموح بها لكل مفتاح (1 أو 2 أو 3 أو 5):")
        return
    if flow == "admin_create_devices":
        if message not in ("1", "2", "3", "5"):
            await update.message.reply_text("القيم المقبولة: 1 أو 2 أو 3 أو 5.")
            return
        seconds = int(context.user_data.get("duration_seconds", 3600))
        quantity = int(context.user_data.get("create_quantity", 1))
        context.user_data.clear()
        try:
            keys = await asyncio.to_thread(hax_api.create_keys, seconds * 1000, quantity, int(message))
            if not keys:
                raise HaxApiError("لم يُرجع الخادم مفاتيح.")
            lines = [f"<code>{esc(k.get('code'))}</code>" for k in keys]
            await update.message.reply_text(f"✅ تم إنشاء {len(keys)} مفتاحاً على خادم HAX.\n\n" + "\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=admin_keyboard())
        except HaxApiError as exc:
            await update.message.reply_text(f"فشل إنشاء المفاتيح: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=admin_keyboard())
        return
    if flow == "admin_gift_points":
        if not message.isdigit() or not 1 <= int(message) <= 1000000:
            await update.message.reply_text("⚠️ أرسل عدداً صحيحاً من 1 إلى 1000000 نقطة.")
            return
        context.user_data["gift_points"] = int(message)
        context.user_data["flow"] = "admin_gift_limit"
        await update.message.reply_text(
            "👥 كم شخصاً كحد أقصى يمكنه استلام الهدية؟\n\n"
            "مثال: 100 — بعد استلام 100 شخص، ينتهي الرابط تلقائياً. 🎁"
        )
        return
    if flow == "admin_gift_limit":
        if not message.isdigit() or not 1 <= int(message) <= 100000:
            await update.message.reply_text("⚠️ أرسل عدداً صحيحاً من 1 إلى 100000 مستفيد.")
            return
        points = int(context.user_data.get("gift_points", 0))
        max_claims = int(message)
        context.user_data.clear()
        try:
            token = db.create_gift(points, max_claims)
            bot_username = (await context.bot.get_me()).username
            if not bot_username:
                raise RuntimeError("تعذر تحديد اسم مستخدم البوت لإنشاء رابط الهدية.")
            gift_url = f"https://t.me/{bot_username}?start=gift_{token}"
            await update.message.reply_text(
                "✅ <b>تم إنشاء رابط الهدية بنجاح!</b> 🎉\n\n"
                f"🎁 الهدية لكل شخص: <b>{fmt(points)}</b> نقطة\n"
                f"👥 الحد الأقصى للمستفيدين: <b>{fmt(max_claims)}</b> شخص\n"
                "🔐 كل حساب يستطيع الاستلام مرة واحدة فقط.\n"
                "⛔ بعد اكتمال العدد، سيظهر للآخرين أن الرابط انتهى.\\n\\n"
                f"🎁 <a href=\"{esc(gift_url)}\">اضغط هنا لفتح رابط الهدية واستلامها 🌐</a>",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ لوحة الإدارة", callback_data="admin:panel")]
                ])
            )
        except Exception as exc:
            log.exception("Gift link creation failed")
            await update.message.reply_text(
                f"⚠️ تعذر إنشاء رابط الهدية: {esc(exc)}",
                parse_mode=ParseMode.HTML,
                reply_markup=admin_keyboard()
            )
        return
    if flow == "admin_site_search":
        context.user_data.clear()
        query = message[:100]
        try:
            visitors = await asyncio.to_thread(hax_api.site_visitors, 20, query)
            if not visitors:
                await update.message.reply_text(
                    "لم أجد زواراً يطابقون البحث.",
                    reply_markup=back_keyboard("admin:site")
                )
                return
            lines = []
            rows = []
            for item in visitors[:20]:
                ip = str(item.get("ip", ""))
                lines.append(
                    f"• <code>{esc(ip)}</code> — {fmt(item.get('visitCount', 1))} زيارة\\n"
                    f"آخر ظهور: {esc(item.get('lastSeenAt', ''))}\\n"
                    f"الجهاز: {esc(item.get('userAgent', 'غير معروف')[:100])}\\n"
                    f"الحالة: {'🚫 محظور' if item.get('isBanned') else '🟢 غير محظور'}"
                )
                if not item.get("isBanned") and item.get("id"):
                    rows.append([InlineKeyboardButton(
                        "🚫 حظر " + ip[:35],
                        callback_data="admin:site:banv:" + str(item["id"])
                    )])
            rows.append([InlineKeyboardButton("⬅️ إدارة الزوار", callback_data="admin:site")])
            await update.message.reply_text(
                "🔎 <b>نتائج البحث</b>\\n\\n" + "\\n\\n".join(lines),
                parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
            )
        except HaxApiError as exc:
            await update.message.reply_text(
                f"تعذر البحث: {esc(exc)}", parse_mode=ParseMode.HTML,
                reply_markup=back_keyboard("admin:site")
            )
        return

    if flow == "admin_site_ban_ip":
        parts = message.split("|", 1)
        ip = parts[0].strip()
        reason = (parts[1].strip() if len(parts) > 1 else "حظر إداري").strip() or "حظر إداري"
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            await update.message.reply_text("⚠️ عنوان IP غير صالح. أرسل IPv4 أو IPv6 صحيحاً.")
            return
        context.user_data.clear()
        try:
            result = await asyncio.to_thread(hax_api.ban_site_ip, ip, reason[:200])
            ban = result.get("ban", {})
            await update.message.reply_text(
                f"✅ تم حظر عنوان IP: <code>{esc(ban.get('ip', ip))}</code>\\n"
                f"السبب: {esc(ban.get('reason', reason))}\\n"
                "سيُمنع هذا العنوان من استخدام الموقع وخدمات التحقق.",
                parse_mode=ParseMode.HTML, reply_markup=admin_keyboard()
            )
        except HaxApiError as exc:
            await update.message.reply_text(
                f"⚠️ تعذر حظر العنوان: {esc(exc)}",
                parse_mode=ParseMode.HTML, reply_markup=admin_keyboard()
            )
        return


    if flow == "admin_site_unban_ip":
        ip = message.strip()
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            await update.message.reply_text("⚠️ عنوان IP غير صالح. أرسل IPv4 أو IPv6 صحيحاً.")
            return
        context.user_data.clear()
        try:
            bans = await asyncio.to_thread(hax_api.site_bans)
            matching = [item for item in bans if str(item.get("ip", "")) == ip]
            if not matching:
                await update.message.reply_text("ℹ️ لا يوجد حظر نشط لهذا العنوان.", reply_markup=back_keyboard("admin:site"))
                return
            for item in matching:
                await asyncio.to_thread(hax_api.unban_site_ip, str(item.get("id", "")))
            await update.message.reply_text(
                f"✅ تم رفع الحظر عن <code>{esc(ip)}</code> بنجاح.\nيمكنك الآن فتح الموقع من هذا الاتصال مجدداً.",
                parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site")
            )
        except HaxApiError as exc:
            await update.message.reply_text(f"⚠️ تعذر رفع الحظر: {esc(exc)}", parse_mode=ParseMode.HTML, reply_markup=back_keyboard("admin:site"))
        return

    if flow == "admin_check_code":
        context.user_data.clear()
        try:
            result = await asyncio.to_thread(hax_api.check_key, message)
            labels = {"invalid_format": "صيغة الكود غير صحيحة", "code_not_found": "الكود غير موجود", "code_disabled": "الكود معطل", "code_expired": "الكود منتهي", "maintenance": "التطبيق تحت الصيانة"}
            if result.get("valid"):
                text = f"✅ الكود صالح\nبدأ التفعيل: {'نعم' if result.get('started') else 'لا'}\nتاريخ الانتهاء: {esc(result.get('expires_at') or 'لم يبدأ بعد')}"
            else:
                text = "❌ " + labels.get(result.get("reason", ""), str(result.get("reason", "غير صالح")))
            await update.message.reply_text(text, reply_markup=admin_keyboard())
        except HaxApiError as exc:
            await update.message.reply_text(f"خطأ في الفحص: {esc(exc)}", reply_markup=admin_keyboard(), parse_mode=ParseMode.HTML)
        return
    if flow == "admin_give_user":
        if not message.isdigit() or not db.get_user(int(message)):
            await update.message.reply_text("لم أجد مستخدماً بهذا المعرف. أرسل Telegram ID صحيحاً.")
            return
        context.user_data["target_user"] = int(message)
        context.user_data["flow"] = "admin_give_amount"
        await update.message.reply_text("أرسل عدد النقاط (استخدم رقماً سالباً للخصم):")
        return
    if flow == "admin_give_amount":
        try:
            amount = int(message)
            if amount == 0 or abs(amount) > 1000000:
                raise ValueError
        except ValueError:
            await update.message.reply_text("أرسل رقماً غير صفري لا يتجاوز مليوناً بالقيمة المطلقة.")
            return
        target = int(context.user_data["target_user"])
        context.user_data.clear()
        db.add_points(target, amount)
        await update.message.reply_text(f"✅ تم تحديث رصيد المستخدم إلى {fmt((db.get_user(target) or {}).get('points', 0))} نقطة.", reply_markup=admin_keyboard())
        try:
            await context.bot.send_message(target, f"تم تحديث رصيدك بمقدار {amount:+d} نقطة.")
        except Exception:
            pass
        return
    if flow == "admin_broadcast":
        context.user_data.clear()
        users = db.all_users()
        sent = failed = 0
        await update.message.reply_text("بدأ إرسال الرسالة الجماعية...")
        for target in list(users):
            try:
                await context.bot.send_message(int(target), message)
                sent += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.04)
        await update.message.reply_text(f"✅ اكتمل البث.\nتم الإرسال: {sent}\nتعذر الإرسال: {failed}", reply_markup=admin_keyboard())
        return
    if flow == "product_name":
        context.user_data["product_name"] = message[:80]
        context.user_data["flow"] = "product_price"
        await update.message.reply_text("أرسل سعر المنتج بالنقاط:")
        return
    if flow == "product_price":
        if not message.isdigit() or not 0 <= int(message) <= 1000000:
            await update.message.reply_text("السعر يجب أن يكون رقماً من 0 إلى 1000000.")
            return
        context.user_data["product_price"] = int(message)
        context.user_data["flow"] = "product_description"
        await update.message.reply_text("أرسل وصف المنتج:")
        return
    if flow == "product_description":
        context.user_data["product_description"] = message[:500]
        context.user_data["flow"] = "product_content"
        await update.message.reply_text("أرسل محتوى المنتج الذي سيحصل عليه المشتري:")
        return
    if flow == "product_content":
        values = dict(context.user_data)
        context.user_data.clear()
        pid = db.add_product(values["product_name"], values["product_price"], values["product_description"], message)
        await update.message.reply_text(f"✅ تمت إضافة المنتج إلى متجر HAX_NON_ROOT.\nالمعرف: <code>{pid}</code>", parse_mode=ParseMode.HTML, reply_markup=admin_keyboard())
        return


async def add_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        return

    current_chat = update.effective_chat
    use_current_chat = (
        not context.args
        and current_chat is not None
        and str(getattr(current_chat, "type", "")) in ("group", "supergroup")
    )

    if not context.args and not use_current_chat:
        await update.message.reply_text(
            "لإضافة مجموعة: أرسل /addchannel داخل المجموعة بعد ترقية البوت إلى مشرف.\\n"
            "أو أرسل في الخاص: /addchannel @publicgroup\\n"
            "وللمجموعة الخاصة: /addchannel -1001234567890 https://t.me/+InviteLink"
        )
        return

    invite_url = ""
    try:
        if use_current_chat:
            chat = current_chat
        else:
            chat_id = context.args[0]
            invite_url = context.args[1] if len(context.args) > 1 else ""
            if invite_url and not invite_url.startswith(("https://t.me/", "https://telegram.me/")):
                await update.message.reply_text("رابط الدعوة يجب أن يبدأ بـ https://t.me/ أو https://telegram.me/.")
                return
            chat = await context.bot.get_chat(chat_id)

        if str(chat.type) not in ("group", "supergroup", "channel"):
            await update.message.reply_text(
                "⛔ هذا ليس رابط قناة أو مجموعة صالحاً للاشتراك الإجباري. "
                "لا تستخدم اسم البوت أو رابط المحادثة الخاصة به."
            )
            return

        bot_member = await context.bot.get_chat_member(chat.id, context.bot.id)
        if str(getattr(bot_member.status, "value", bot_member.status)).lower() not in ("administrator", "creator"):
            await update.message.reply_text(
                "⛔ يجب ترقية البوت إلى مشرف في هذه المجموعة/القناة أولاً، "
                "ثم أعد إرسال /addchannel."
            )
            return

        url = f"https://t.me/{chat.username}" if getattr(chat, "username", None) else invite_url
        if not url:
            url = getattr(chat, "invite_link", "") or ""
        if not url:
            try:
                invite = await context.bot.create_chat_invite_link(
                    chat_id=chat.id,
                    name="HAX required subscription"
                )
                url = invite.invite_link
            except Exception as invite_error:
                log.warning("Could not create invite link for chat %s: %s", chat.id, invite_error)

        if not url:
            await update.message.reply_text(
                "تم العثور على المجموعة لكن لم أستطع إنشاء رابط دعوة لها. "
                "امنح البوت صلاحية دعوة المستخدمين أو أرسل رابط الدعوة مع الأمر."
            )
            return

        channel = {"chat_id": chat.id, "title": chat.title or str(chat.id), "url": url}
        bot_info = await context.bot.get_me()
        bot_username = (bot_info.username or "").lstrip("@").lower()
        bot_id = bot_info.id

        settings = db.get_settings()
        original_channels = settings.get("required_channels", [])
        channels = []
        removed_self = 0
        for item in original_channels:
            if not isinstance(item, dict):
                channels.append(item)
                continue
            raw_chat_id = str(item.get("chat_id", "")).strip()
            normalized = raw_chat_id.lstrip("@").lower()
            if normalized.startswith(("https://t.me/", "http://t.me/", "https://telegram.me/")):
                normalized = normalized.rsplit("/", 1)[-1].split("?", 1)[0].lstrip("@").lower()
            if raw_chat_id == str(bot_id) or (bot_username and normalized == bot_username):
                removed_self += 1
                continue
            channels.append(item)

        if not any(isinstance(item, dict) and str(item.get("chat_id")) == str(chat.id) for item in channels):
            channels.append(channel)
            db.update_settings({"required_channels": channels})
            await update.message.reply_text(
                f"✅ تمت إضافة المجموعة/القناة المطلوبة: {esc(channel['title'])}\\n"
                "أصبح زر الاشتراك يفتح الوجهة الصحيحة."
                + ("\\n🧹 تم أيضاً حذف إدخال قديم كان يشير إلى البوت نفسه." if removed_self else "")
            )
        else:
            changed = bool(removed_self)
            for item in channels:
                if isinstance(item, dict) and str(item.get("chat_id")) == str(chat.id):
                    if item.get("url") != url:
                        item["url"] = url
                        changed = True
                    if item.get("title") != channel["title"]:
                        item["title"] = channel["title"]
                        changed = True
            if changed:
                # Important: persist cleanup even when the requested group already exists.
                db.update_settings({"required_channels": channels})
            await update.message.reply_text(
                "ℹ️ هذه المجموعة موجودة بالفعل في قائمة الاشتراك الإجباري. "
                + ("تم تحديث إعداداتها وحذف الإدخال الخاطئ الذي كان يشير إلى البوت." if removed_self
                   else ("تم تحديث إعداداتها." if changed else "لم تتغير إعداداتها."))
            )
    except Exception as exc:
        log.warning("Could not add required chat: %s", exc)
        await update.message.reply_text(
            "تعذرت إضافة القناة/المجموعة. تأكد من أن البوت موجود فيها ومرفوع إلى مشرف، "
            "ثم حاول مجدداً.\\n" + esc(exc)
        )


async def remove_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("الاستخدام: /removechannel @channel أو -100...")
        return
    target = context.args[0]
    settings = db.get_settings()
    channels = [c for c in settings.get("required_channels", []) if str(c.get("chat_id")) != target]
    db.update_settings({"required_channels": channels})
    await update.message.reply_text("✅ تم تحديث قائمة القنوات.")


async def cancel_flow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or update.message is None or context.user_data is None:
        return
    context.user_data.clear()
    await update.message.reply_text("تم إلغاء العملية.", reply_markup=main_keyboard(user.id))


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.exception("Unhandled bot error", exc_info=context.error)


def main() -> None:
    storage_info = db.initialize()
    log.info("Persistent storage ready via %s; users=%s", storage_info["mode"], storage_info["users"])
    bot_request = HTTPXRequest(connect_timeout=20, read_timeout=30, write_timeout=30, pool_timeout=10)
    polling_request = HTTPXRequest(connect_timeout=20, read_timeout=40, write_timeout=30, pool_timeout=10)
    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(bot_request)
        .get_updates_request(polling_request)
        .build()
    )
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("admin", admin_command))
    application.add_handler(CommandHandler("addchannel", add_channel))
    application.add_handler(CommandHandler("removechannel", remove_channel))
    application.add_handler(CommandHandler("cancel", cancel_flow))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.Document.ALL, on_document))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    application.add_error_handler(error_handler)
    log.info("Starting %s for %s", BOT_BRAND, OWNER_BRAND)
    application.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
