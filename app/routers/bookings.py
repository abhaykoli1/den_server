"""Table slot bookings — members reserve future IST slots, owners manage all.

Additive module (member-web v3): creates/cancels `bookings` docs only.
No billing, wallet, due or pass logic lives here — the counter still bills
played frames through the existing sessions/frames flow.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from .. import db as db_mod
from ..auth import current_user, is_master
from ..models import In
from ..services import deny_staff_admin, get_club, payment_log, write_log
from ..util import IST, fmt, iso, money, now_iso, now_utc, parse_iso, uid

router = APIRouter(prefix="/clubs/{club_id}/bookings", tags=["bookings"])

MAX_DAYS_AHEAD = 14
MAX_ACTIVE_PER_MEMBER = 3
MIN_MINUTES = 30
MAX_MINUTES = 240
OPEN_HOUR = 8            # first slot may START at 08:00 IST
CLOSE_HOUR, CLOSE_MIN = 23, 30  # last slot must END by 23:30 IST

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class BookingIn(In):
    tableId: str
    date: str                      # YYYY-MM-DD, club-local (IST)
    start: str                     # HH:MM 24h IST
    end: str                       # HH:MM 24h IST
    players: int = 2
    notes: str = ""
    memberId: Optional[str] = None    # owner/staff booking on someone's behalf
    useWalletDeposit: bool = False


def _member_id(user: dict) -> Optional[str]:
    return user.get("memberId") or (user.get("id") if user.get("role") == "member" else None)


def _clean(doc: dict) -> dict:
    doc = dict(doc)
    doc.pop("_id", None)
    return doc


def _parse_slot(date_s: str, hm_s: str) -> datetime:
    """Club-local IST wall time -> aware datetime. 400 on any bad shape."""
    m = HM_RE.match((hm_s or "").strip())
    if not DATE_RE.match((date_s or "").strip()) or not m:
        raise HTTPException(400, "Pick a valid date and time (HH:MM, 24-hour)")
    hh, mm = int(m.group(1)), int(m.group(2))
    if mm not in (0, 30):
        raise HTTPException(400, "Slots start and end on the hour or half hour")
    try:
        day = datetime.strptime(date_s.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, "That date doesn't look right (use YYYY-MM-DD)")
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)


async def _sweep(db, club_id: str):
    """Lazy-complete past bookings on every read — no cron needed."""
    expired = await db.bookings.find({
        "clubId": club_id, "status": "upcoming", "endAt": {"$lt": now_iso()},
    }).to_list(None)
    await db.bookings.update_many(
        {"clubId": club_id, "status": "upcoming", "endAt": {"$lt": now_iso()}},
        {"$set": {"status": "completed"}})
    for booking in expired:
        await db.booking_slot_locks.delete_many({"bookingId": booking["id"]})


@router.get("")
async def list_bookings(club_id: str, mine: bool = False, table_id: str = "",
                        user: dict = Depends(current_user)):
    """Members always see only their own bookings; owner/staff see the club's."""
    club = await get_club(user, club_id, allow_member=True)
    db = await db_mod.get_db()
    await _sweep(db, club["id"])
    query: dict = {"clubId": club["id"]}
    if user.get("role") == "member" or mine:
        mid = _member_id(user)
        if not mid:
            raise HTTPException(403, "This account is not linked to a club member profile")
        query["memberId"] = mid
    if table_id:
        query["tableId"] = table_id
    rows = [_clean(b) for b in await db.bookings.find(query).to_list(500)]
    rows.sort(key=lambda b: b.get("startAt", ""))
    return {"bookings": rows}


@router.post("", status_code=201)
async def create_booking(club_id: str, payload: BookingIn,
                         user: dict = Depends(current_user)):
    club = await get_club(user, club_id, allow_member=True)
    db = await db_mod.get_db()
    await _sweep(db, club["id"])
    role = user.get("role")
    if role == "member":
        mid = _member_id(user)
        member = await db.members.find_one({"id": mid, "clubId": club["id"]}) if mid else None
        if not member or member.get("active") is False:
            raise HTTPException(403, "This account is not linked to an active club membership")
        booker_mid, booker_name = member["id"], member.get("name", "Member")
        deposit_amount = money((club.get("settings") or {}).get("bookingDepositAmount") or 0) if payload.useWalletDeposit else 0
        if payload.useWalletDeposit and deposit_amount <= 0:
            raise HTTPException(400, "The club has not enabled booking deposits")
        if deposit_amount > money(member.get("walletBalance") or 0):
            raise HTTPException(400, f"Wallet balance is short for the ₹{fmt(deposit_amount)} booking deposit")
    elif role in ("owner", "staff") or is_master(user):
        deposit_amount = 0
        if payload.memberId:
            member = await db.members.find_one({"id": payload.memberId, "clubId": club["id"]})
            if not member:
                raise HTTPException(404, "Player not found")
            booker_mid, booker_name = member["id"], member.get("name", "Member")
        else:
            booker_mid, booker_name = user["id"], user.get("name", "Staff")
    else:
        raise HTTPException(403, "You don't have access to this club")

    table = await db.tables.find_one({"id": payload.tableId, "clubId": club["id"],
                                      "active": {"$ne": False}})
    if not table:
        raise HTTPException(404, "Table not found (or inactive)")

    start_local = _parse_slot(payload.date, payload.start)
    end_local = _parse_slot(payload.date, payload.end)
    if end_local <= start_local:
        raise HTTPException(400, "End time must be after start time")
    minutes = int((end_local - start_local).total_seconds() // 60)
    if minutes < MIN_MINUTES:
        raise HTTPException(400, f"Minimum slot is {MIN_MINUTES} minutes")
    if minutes > MAX_MINUTES:
        raise HTTPException(400, "Maximum slot is 4 hours — split longer sessions")
    if start_local.hour < OPEN_HOUR or (end_local.hour, end_local.minute) > (CLOSE_HOUR, CLOSE_MIN):
        raise HTTPException(400, "Slots run between 08:00 and 23:30")
    if start_local.astimezone(timezone.utc) <= now_utc():
        raise HTTPException(400, "That slot is in the past — pick a future time")
    days_out = (start_local.date() - now_utc().astimezone(IST).date()).days
    if days_out > MAX_DAYS_AHEAD:
        raise HTTPException(400, f"Bookings open only {MAX_DAYS_AHEAD} days ahead")

    start_iso = iso(start_local.astimezone(timezone.utc))
    end_iso = iso(end_local.astimezone(timezone.utc))

    existing = await db.bookings.find({"clubId": club["id"], "tableId": table["id"],
                                       "status": "upcoming"}).to_list(500)
    for other in existing:
        if other.get("startAt", "") < end_iso and other.get("endAt", "") > start_iso:
            raise HTTPException(
                400, f"That slot overlaps {other.get('memberName', 'another')} booking "
                     f"({other.get('startIST', '')}–{other.get('endIST', '')})")

    if role == "member":
        active = await db.bookings.count_documents({"clubId": club["id"], "memberId": booker_mid,
                                                    "status": "upcoming"})
        if active >= MAX_ACTIVE_PER_MEMBER:
            raise HTTPException(400, "You already have 3 upcoming bookings — cancel one to book again")
        recent_no_shows = await db.bookings.count_documents({
            "clubId": club["id"], "memberId": booker_mid, "status": "no_show",
            "noShowAt": {"$gte": iso(now_utc() - timedelta(days=30))},
        })
        if recent_no_shows >= 2:
            raise HTTPException(403, "Two no-shows in the last 30 days: contact the club to book your next table")

    booking = {
        "id": uid("bk"), "clubId": club["id"], "tableId": table["id"],
        "tableName": table.get("name", "Table"),
        "memberId": booker_mid, "memberName": booker_name,
        "dateIST": payload.date.strip(), "startIST": payload.start.strip(),
        "endIST": payload.end.strip(),
        "startAt": start_iso, "endAt": end_iso, "minutes": minutes,
        "players": max(1, min(8, int(payload.players or 2))),
        "notes": (payload.notes or "").strip()[:120],
        "status": "upcoming", "createdAt": now_iso(), "createdBy": user.get("name", ""),
        "depositAmount": deposit_amount, "depositStatus": "paid" if deposit_amount else "none",
    }
    # Claim each half-hour atomically. The unique index closes the race left by
    # the friendly overlap check above when two requests arrive together.
    cursor = start_local.astimezone(timezone.utc)
    lock_keys = []
    while cursor < end_local.astimezone(timezone.utc):
        lock_keys.append(cursor.strftime("%Y-%m-%dT%H:%MZ"))
        cursor += timedelta(minutes=30)
    debited = False
    try:
        for slot_key in lock_keys:
            await db.booking_slot_locks.insert_one({
                "id": uid("bsl"), "clubId": club["id"], "tableId": table["id"],
                "slotKey": slot_key, "bookingId": booking["id"],
            })
        if deposit_amount:
            debited_member = await db.members.find_one_and_update(
                {"id": booker_mid, "clubId": club["id"], "walletBalance": {"$gte": deposit_amount}},
                {"$inc": {"walletBalance": -deposit_amount}, "$set": {"updatedAt": now_iso()}},
            )
            if not debited_member:
                raise HTTPException(400, "Wallet balance changed — top up and try again")
            debited = True
        await db.bookings.insert_one(booking)
        await db.table_waitlist.update_many(
            {"clubId": club["id"], "tableId": table["id"], "dateIST": booking["dateIST"],
             "startIST": booking["startIST"], "endIST": booking["endIST"], "status": "slot_open"},
            {"$set": {"status": "taken", "takenAt": now_iso()}},
        )
    except Exception as exc:
        await db.booking_slot_locks.delete_many({"bookingId": booking["id"]})
        if debited:
            await db.members.update_one({"id": booker_mid, "clubId": club["id"]},
                                        {"$inc": {"walletBalance": deposit_amount}})
        if getattr(exc, "code", None) == 11000 or "duplicate key" in str(exc).lower():
            raise HTTPException(409, "Someone just booked that slot — choose another time") from exc
        raise
    if deposit_amount:
        await payment_log(club["id"], "bookings", deposit_amount, "wallet",
                          f"Booking deposit · {booking['tableName']} · ₹{fmt(deposit_amount)}",
                          actor=booker_name, member_id=booker_mid,
                          ref_type="booking", ref_id=booking["id"])
    return {"booking": _clean(booking)}


@router.delete("/{booking_id}")
async def cancel_booking(club_id: str, booking_id: str,
                         user: dict = Depends(current_user)):
    club = await get_club(user, club_id, allow_member=True)
    db = await db_mod.get_db()
    booking = await db.bookings.find_one({"id": booking_id, "clubId": club["id"]})
    if not booking:
        raise HTTPException(404, "Booking not found")
    if user.get("role") == "member" and booking.get("memberId") != _member_id(user):
        raise HTTPException(403, "You can only cancel your own bookings")
    if booking.get("status") != "upcoming":
        raise HTTPException(400, "Only upcoming bookings can be cancelled")
    if (booking.get("startAt") or "") <= now_iso():
        raise HTTPException(400, "This slot has already started — ask the counter")
    if user.get("role") == "member":
        cutoff = int((club.get("settings") or {}).get("bookingCancelCutoffMinutes", 120))
        minutes_left = (parse_iso(booking["startAt"]) - now_utc()).total_seconds() / 60
        if minutes_left < cutoff:
            raise HTTPException(400, f"Bookings must be cancelled at least {cutoff} minutes before the slot")
    updated = await db.bookings.find_one_and_update(
        {"id": booking_id, "clubId": club["id"], "status": "upcoming"},
        {"$set": {"status": "cancelled", "cancelledAt": now_iso(),
                  "cancelledBy": user.get("name", "")}})
    if not updated:
        raise HTTPException(409, "Booking changed — refresh and try again")
    deposit = money(booking.get("depositAmount") or 0)
    if deposit and booking.get("depositStatus") == "paid":
        await db.members.update_one({"id": booking["memberId"], "clubId": club["id"]},
                                    {"$inc": {"walletBalance": deposit}, "$set": {"updatedAt": now_iso()}})
        await db.bookings.update_one({"id": booking_id, "clubId": club["id"]},
                                     {"$set": {"depositStatus": "refunded",
                                                "depositRefundedAt": now_iso()}})
    await db.booking_slot_locks.delete_many({"bookingId": booking_id})
    # Release the slot and promote the oldest matching waitlist request.
    waiting = await db.table_waitlist.find({
        "clubId": club["id"], "tableId": booking.get("tableId"), "status": "waiting",
        "dateIST": booking.get("dateIST"), "startIST": booking.get("startIST"),
        "endIST": booking.get("endIST"),
    }).to_list(100)
    waiting.sort(key=lambda row: row.get("createdAt", ""))
    if waiting:
        promoted = waiting[0]
        await db.table_waitlist.update_one(
            {"id": promoted["id"], "status": "waiting"},
            {"$set": {"status": "slot_open", "notifiedAt": now_iso(),
                      "slotStart": booking.get("startIST"), "slotEnd": booking.get("endIST")}})
        await db.members.update_one(
            {"id": promoted.get("memberId"), "clubId": club["id"]},
            {"$set": {"lastWaitlistNotice": {
                "tableName": booking.get("tableName"), "dateIST": booking.get("dateIST"),
                "tableId": booking.get("tableId"),
                "start": booking.get("startIST"), "end": booking.get("endIST"),
                "at": now_iso(), "waitlistId": promoted["id"],
            }}})
    return {"ok": True, "booking": _clean(updated)}


@router.post("/{booking_id}/no-show")
async def mark_no_show(club_id: str, booking_id: str, user: dict = Depends(current_user)):
    club = await get_club(user, club_id)
    deny_staff_admin(user)
    db = await db_mod.get_db()
    booking = await db.bookings.find_one({"id": booking_id, "clubId": club["id"]})
    if not booking:
        raise HTTPException(404, "Booking not found")
    if booking.get("status") not in ("upcoming", "completed") or (booking.get("endAt") or "") > now_iso():
        raise HTTPException(400, "Only an elapsed booking can be marked no-show")
    updated = await db.bookings.find_one_and_update(
        {"id": booking_id, "clubId": club["id"], "status": {"$in": ["upcoming", "completed"]}},
        {"$set": {"status": "no_show", "noShowAt": now_iso(), "noShowBy": user.get("name", "")}})
    await write_log(club["id"], "ADMIN", f"Booking marked no-show · {booking.get('memberName')} · {booking.get('tableName')}",
                    actor=user.get("name", ""), member_id=booking.get("memberId"),
                    ref_type="booking", ref_id=booking_id)
    return {"booking": _clean(updated), "message": "Booking marked no-show"}
