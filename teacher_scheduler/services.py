"""All business rules. No Streamlit code here, so it can be tested on its own."""
import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from db import read, transaction

TIMEZONE = ZoneInfo(os.environ.get("SCHEDULER_TZ", "Asia/Kolkata"))
WINDOW_DAYS = 31           # today + the next 30 days
CANCEL_NOTICE_HOURS = 24   # students must cancel at least this early
MAX_TOPUP_PAISE = 100_000 * 100


class SchedulerError(Exception):
    """A rule was broken; the message is safe to show to the user."""


# ---------- time helpers ----------
def now_local():
    return datetime.now(TIMEZONE).replace(tzinfo=None)


def window_dates(now=None):
    today = (now or now_local()).date()
    return [today + timedelta(days=i) for i in range(WINDOW_DAYS)]


def slot_start(d, hour):
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return datetime.combine(d, time(hour))


def is_bookable_time(d, hour, now=None):
    now = now or now_local()
    return slot_start(d, hour) > now and d in window_dates(now)


def hour_label(hour):
    return f"{hour:02d}:00"


def range_label(start, hours):
    end = start + hours
    return f"{hour_label(start)}–{hour_label(end)}"


# ---------- accounts ----------
def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)


def register(username, full_name, password, role, path=None):
    username, full_name = username.strip(), full_name.strip()
    if role not in ("teacher", "student"):
        raise SchedulerError("Choose teacher or student.")
    if len(username) < 3 or not full_name:
        raise SchedulerError("Enter your name and a username of at least 3 characters.")
    if len(password) < 6:
        raise SchedulerError("Password must have at least 6 characters.")
    salt = secrets.token_bytes(16)
    try:
        with transaction(path) as c:
            return c.execute(
                "INSERT INTO users (username, full_name, role, password_hash, salt) VALUES (?,?,?,?,?)",
                (username, full_name, role, _hash(password, salt), salt),
            ).lastrowid
    except sqlite3.IntegrityError:
        raise SchedulerError("That username is already taken.") from None


def login(username, password, path=None):
    with read(path) as c:
        u = c.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
    if not u or not hmac.compare_digest(u["password_hash"], _hash(password, u["salt"])):
        raise SchedulerError("Wrong username or password.")
    return {"id": u["id"], "full_name": u["full_name"], "role": u["role"]}


# ---------- subjects and rates ----------
def save_subject(teacher_id, name, rate_paise, path=None):
    """Add a subject, or update the rate of an existing one (also re-activates it)."""
    name = " ".join(name.split())
    if not name:
        raise SchedulerError("Enter a subject name.")
    if rate_paise <= 0:
        raise SchedulerError("Rate must be more than zero.")
    with transaction(path) as c:
        _require_role(c, teacher_id, "teacher")
        c.execute(
            """INSERT INTO subjects (teacher_id, name, rate_paise) VALUES (?,?,?)
               ON CONFLICT (teacher_id, name) DO UPDATE SET rate_paise = excluded.rate_paise, active = 1""",
            (teacher_id, name, rate_paise),
        )


def remove_subject(teacher_id, subject_id, path=None):
    """Hide a subject from new bookings. Existing bookings are kept."""
    with transaction(path) as c:
        c.execute("UPDATE subjects SET active = 0 WHERE id = ? AND teacher_id = ?", (subject_id, teacher_id))


def list_subjects(teacher_id, path=None):
    with read(path) as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM subjects WHERE teacher_id = ? AND active = 1 ORDER BY name", (teacher_id,))]


def list_bookable_teachers(path=None):
    with read(path) as c:
        return [dict(r) for r in c.execute(
            """SELECT DISTINCT u.id, u.full_name, u.username FROM users u
               JOIN subjects s ON s.teacher_id = u.id AND s.active = 1
               WHERE u.role = 'teacher' ORDER BY u.full_name""")]


# ---------- availability ----------
def add_availability(teacher_id, dates, hours, now=None, path=None):
    """Open each hour on each date. Skips past/out-of-window/existing ones. Returns number added."""
    now = now or now_local()
    added = 0
    with transaction(path) as c:
        _require_role(c, teacher_id, "teacher")
        for d in dates:
            for h in hours:
                if is_bookable_time(d, h, now):
                    added += c.execute(
                        "INSERT OR IGNORE INTO slots (teacher_id, slot_date, hour) VALUES (?,?,?)",
                        (teacher_id, d.isoformat(), h)).rowcount
    return added


def remove_availability(teacher_id, dates, hours, path=None):
    """Close free hours. Booked hours are never removed. Returns number removed."""
    removed = 0
    with transaction(path) as c:
        for d in dates:
            for h in hours:
                removed += c.execute(
                    "DELETE FROM slots WHERE teacher_id=? AND slot_date=? AND hour=? AND booking_id IS NULL",
                    (teacher_id, d.isoformat(), h)).rowcount
    return removed


def set_day_availability(teacher_id, d, open_hours, now=None, path=None):
    """Make the free future hours on one day match open_hours exactly."""
    now = now or now_local()
    wanted = {h for h in open_hours if is_bookable_time(d, h, now)}
    with transaction(path) as c:
        _require_role(c, teacher_id, "teacher")
        rows = c.execute("SELECT hour, booking_id FROM slots WHERE teacher_id=? AND slot_date=?",
                         (teacher_id, d.isoformat())).fetchall()
        existing = {r["hour"] for r in rows}
        free_future = {r["hour"] for r in rows
                       if r["booking_id"] is None and is_bookable_time(d, r["hour"], now)}
        for h in free_future - wanted:
            c.execute("DELETE FROM slots WHERE teacher_id=? AND slot_date=? AND hour=?",
                      (teacher_id, d.isoformat(), h))
        for h in wanted - existing:
            c.execute("INSERT INTO slots (teacher_id, slot_date, hour) VALUES (?,?,?)",
                      (teacher_id, d.isoformat(), h))


def month_slots(teacher_id, now=None, path=None):
    """{date: {hour: booking_id or None}} for the booking window."""
    days = window_dates(now)
    result = {d: {} for d in days}
    with read(path) as c:
        for r in c.execute(
                "SELECT slot_date, hour, booking_id FROM slots "
                "WHERE teacher_id=? AND slot_date BETWEEN ? AND ? ORDER BY slot_date, hour",
                (teacher_id, days[0].isoformat(), days[-1].isoformat())):
            result[date.fromisoformat(r["slot_date"])][r["hour"]] = r["booking_id"]
    return result


def free_hours(day_slots, d, now=None):
    return sorted(h for h, b in day_slots.items() if b is None and is_bookable_time(d, h, now))


def max_consecutive(free, start):
    n = 0
    while start + n in free:
        n += 1
    return n


# ---------- payments ----------
def top_up(student_id, amount_paise, path=None):
    """SIMULATED payment. In production, call this only after your payment
    gateway has verified the payment on the server."""
    if not 0 < amount_paise <= MAX_TOPUP_PAISE:
        raise SchedulerError("Enter an amount between ₹1 and ₹1,00,000.")
    ref = "DEMO-" + secrets.token_hex(5).upper()
    with transaction(path) as c:
        _require_role(c, student_id, "student")
        c.execute("UPDATE users SET wallet_paise = wallet_paise + ? WHERE id = ?", (amount_paise, student_id))
        _log(c, student_id, None, "topup", amount_paise, ref)
    return ref


def wallet_balance(student_id, path=None):
    with read(path) as c:
        return c.execute("SELECT wallet_paise FROM users WHERE id=?", (student_id,)).fetchone()[0]


def list_transactions(student_id, path=None):
    with read(path) as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM transactions WHERE student_id=? ORDER BY id DESC", (student_id,))]


# ---------- bookings ----------
def book(student_id, teacher_id, subject_id, d, start_hour, hours,
         expected_rate_paise=None, now=None, path=None):
    """Check everything, charge the wallet and reserve the hours in one transaction."""
    now = now or now_local()
    if hours < 1 or start_hour < 0 or start_hour + hours > 24:
        raise SchedulerError("Invalid time or number of hours.")
    wanted = list(range(start_hour, start_hour + hours))
    if not all(is_bookable_time(d, h, now) for h in wanted):
        raise SchedulerError("That time is in the past or outside the one-month booking window.")
    day = d.isoformat()
    with transaction(path) as c:
        _require_role(c, student_id, "student")
        subject = c.execute("SELECT * FROM subjects WHERE id=? AND teacher_id=? AND active=1",
                            (subject_id, teacher_id)).fetchone()
        if not subject:
            raise SchedulerError("This teacher no longer offers that subject.")
        rate = subject["rate_paise"]
        if expected_rate_paise is not None and rate != expected_rate_paise:
            raise SchedulerError("The teacher changed the rate. Please check the new price.")
        marks = ",".join("?" * hours)
        free = c.execute(
            f"SELECT COUNT(*) FROM slots WHERE teacher_id=? AND slot_date=? AND booking_id IS NULL "
            f"AND hour IN ({marks})", (teacher_id, day, *wanted)).fetchone()[0]
        if free != hours:
            raise SchedulerError("One or more of those hours is no longer available.")
        clash = c.execute(
            "SELECT 1 FROM bookings WHERE student_id=? AND slot_date=? AND status='confirmed' "
            "AND start_hour < ? AND start_hour + hours > ?",
            (student_id, day, start_hour + hours, start_hour)).fetchone()
        if clash:
            raise SchedulerError("You already have another class at that time.")
        amount = rate * hours
        paid = c.execute(
            "UPDATE users SET wallet_paise = wallet_paise - ? WHERE id=? AND wallet_paise >= ?",
            (amount, student_id, amount)).rowcount
        if not paid:
            raise SchedulerError("Not enough wallet balance. Add money or book fewer hours.")
        booking_id = c.execute(
            "INSERT INTO bookings (student_id, teacher_id, subject_id, slot_date, start_hour, hours,"
            " rate_paise, amount_paise, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (student_id, teacher_id, subject_id, day, start_hour, hours, rate, amount,
             now.isoformat(timespec="seconds"))).lastrowid
        c.execute(
            f"UPDATE slots SET booking_id=? WHERE teacher_id=? AND slot_date=? AND hour IN ({marks})",
            (booking_id, teacher_id, day, *wanted))
        _log(c, student_id, booking_id, "booking", -amount, None)
    return booking_id


def can_cancel(booking, role, now=None):
    if booking["status"] != "confirmed":
        return False
    notice = timedelta(hours=CANCEL_NOTICE_HOURS if role == "student" else 0)
    left = slot_start(booking["slot_date"], booking["start_hour"]) - (now or now_local())
    return left > timedelta(0) and left >= notice


def cancel_booking(booking_id, user_id, now=None, path=None):
    """Full refund. A student's cancellation re-opens the hours; a teacher's closes them."""
    now = now or now_local()
    with transaction(path) as c:
        b = c.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not b or user_id not in (b["student_id"], b["teacher_id"]):
            raise SchedulerError("Booking not found.")
        role = "student" if user_id == b["student_id"] else "teacher"
        if not can_cancel(b, role, now):
            raise SchedulerError(
                f"This class can't be cancelled. Students need {CANCEL_NOTICE_HOURS} hours' notice.")
        c.execute("UPDATE bookings SET status='cancelled', cancelled_by=? WHERE id=?", (role, booking_id))
        if role == "student":
            c.execute("UPDATE slots SET booking_id=NULL WHERE booking_id=?", (booking_id,))
        else:
            c.execute("DELETE FROM slots WHERE booking_id=?", (booking_id,))
        c.execute("UPDATE users SET wallet_paise = wallet_paise + ? WHERE id=?",
                  (b["amount_paise"], b["student_id"]))
        _log(c, b["student_id"], booking_id, "refund", b["amount_paise"], None)


def list_bookings(user_id, role, path=None):
    column = {"student": "b.student_id", "teacher": "b.teacher_id"}[role]
    with read(path) as c:
        return [dict(r) for r in c.execute(
            f"""SELECT b.*, s.name AS subject, t.full_name AS teacher, st.full_name AS student
                FROM bookings b
                JOIN subjects s ON s.id = b.subject_id
                JOIN users t ON t.id = b.teacher_id
                JOIN users st ON st.id = b.student_id
                WHERE {column} = ? ORDER BY b.slot_date, b.start_hour""", (user_id,))]


# ---------- internal ----------
def _require_role(c, user_id, role):
    if not c.execute("SELECT 1 FROM users WHERE id=? AND role=?", (user_id, role)).fetchone():
        raise SchedulerError(f"A {role} account is required.")


def _log(c, student_id, booking_id, kind, amount, ref):
    c.execute(
        "INSERT INTO transactions (student_id, booking_id, kind, amount_paise, reference, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (student_id, booking_id, kind, amount, ref, now_local().isoformat(timespec="seconds")))
