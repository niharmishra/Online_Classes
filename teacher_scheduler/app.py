"""Streamlit front end.  Run with:  streamlit run app.py"""
from datetime import timedelta

import pandas as pd
import streamlit as st

import services as svc
from db import init_db

st.set_page_config(page_title="Teacher Scheduler", page_icon="📅", layout="wide")
init_db()

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def money(paise):
    return f"₹{paise / 100:,.2f}"


def day_label(d):
    return d.strftime("%a, %d %b %Y")


def flash(message):
    """Show a success message after the next rerun."""
    st.session_state["flash"] = message


def run_action(action, success):
    """Run a service call, show rule errors, and refresh on success."""
    try:
        action()
    except svc.SchedulerError as e:
        st.error(str(e))
    else:
        flash(success)
        st.rerun()


# ---------- shared widgets ----------
def month_calendar(slots, key, role):
    """Clickable calendar for the 31-day window. Returns the selected date."""
    days = list(slots)
    now = svc.now_local()
    if st.session_state.get(key) not in slots:
        st.session_state[key] = days[0]

    st.caption(f"{day_label(days[0])} → {day_label(days[-1])}")
    st.caption("🟢 has free hours  ·  🔴 fully booked  ·  ⚪ no free hours")
    for col, name in zip(st.columns(7), WEEKDAYS):
        col.markdown(f"**{name}**")

    cells = [None] * days[0].weekday() + days
    cells += [None] * (-len(cells) % 7)
    for week_start in range(0, len(cells), 7):
        for col, d in zip(st.columns(7), cells[week_start:week_start + 7]):
            if d is None:
                continue
            free = len(svc.free_hours(slots[d], d, now))
            booked = sum(1 for b in slots[d].values() if b is not None)
            icon = "🟢" if free else ("🔴" if booked else "⚪")
            detail = f"{free} free"
            if role == "teacher":
                detail += f" / {booked} booked"
            selected = st.session_state[key] == d
            if col.button(f"{icon} {d.strftime('%d %b')}", key=f"{key}_{d}", help=detail,
                          type="primary" if selected else "secondary"):
                st.session_state[key] = d
                st.rerun()
            col.caption(detail)
    return st.session_state[key]


def timetable(slots, bookings, role):
    """Hour-by-date grid for one week of the window."""
    days = list(slots)
    weeks = [days[i:i + 7] for i in range(0, len(days), 7)]
    index = st.selectbox("Week", range(len(weeks)), key=f"week_{role}",
                         format_func=lambda i: f"{weeks[i][0]:%d %b} – {weeks[i][-1]:%d %b}")
    week = weeks[index]
    hours = sorted({h for d in week for h in slots[d]})
    if not hours:
        st.info("No hours are open in this week.")
        return
    by_id = {b["id"]: b for b in bookings}
    now = svc.now_local()

    def cell(d, h):
        if h not in slots[d]:
            return ""
        booking_id = slots[d][h]
        if booking_id is None:
            return "🟢 Free" if svc.is_bookable_time(d, h, now) else "Past"
        if role == "teacher" and booking_id in by_id:
            b = by_id[booking_id]
            return f"🔴 {b['student']} ({b['subject']})"
        return "🔴 Booked"

    table = pd.DataFrame(
        {f"{d:%a %d %b}": [cell(d, h) for h in hours] for d in week},
        index=[svc.range_label(h, 1) for h in hours])
    st.dataframe(table)


def bookings_view(user):
    role = user["role"]
    other = "teacher" if role == "student" else "student"
    bookings = svc.list_bookings(user["id"], role)
    if not bookings:
        st.info("No bookings yet.")
        return
    st.dataframe(pd.DataFrame([{
        "ID": b["id"], "Date": b["slot_date"],
        "Time": svc.range_label(b["start_hour"], b["hours"]),
        other.title(): b[other], "Subject": b["subject"], "Hours": b["hours"],
        "Amount": money(b["amount_paise"]),
        "Status": b["status"] if b["status"] == "confirmed" else f"cancelled by {b['cancelled_by']}",
    } for b in bookings]), hide_index=True)

    cancellable = {b["id"]: b for b in bookings if svc.can_cancel(b, role)}
    if not cancellable:
        return
    st.markdown("**Cancel a class** (the student gets a full refund)")
    if role == "student":
        st.caption(f"Allowed up to {svc.CANCEL_NOTICE_HOURS} hours before the class starts.")
    chosen = st.selectbox(
        "Booking", list(cancellable), key="cancel_choice",
        format_func=lambda i: (f"#{i} · {cancellable[i]['slot_date']} "
                               f"{svc.range_label(cancellable[i]['start_hour'], cancellable[i]['hours'])} "
                               f"· {cancellable[i]['subject']} · {cancellable[i][other]}"))
    sure = st.checkbox("Yes, cancel this class", key=f"sure_{chosen}")
    if st.button("Cancel booking", disabled=not sure):
        run_action(lambda: svc.cancel_booking(chosen, user["id"]), "Booking cancelled and refunded.")


# ---------- login ----------
def auth_page():
    st.title("📅 Teacher Scheduler")
    sign_in, sign_up = st.tabs(["Log in", "Create account"])
    with sign_in, st.form("login"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Log in"):
            try:
                st.session_state["user"] = svc.login(username, password)
            except svc.SchedulerError as e:
                st.error(str(e))
            else:
                st.rerun()
    with sign_up, st.form("register"):
        role = st.radio("I am a", ["student", "teacher"], horizontal=True, format_func=str.title)
        full_name = st.text_input("Full name")
        new_username = st.text_input("Choose a username")
        new_password = st.text_input("Choose a password (6+ characters)", type="password")
        if st.form_submit_button("Create account"):
            try:
                svc.register(new_username, full_name, new_password, role)
            except svc.SchedulerError as e:
                st.error(str(e))
            else:
                st.success("Account created. You can log in now.")


# ---------- teacher ----------
def teacher_page(user):
    tid = user["id"]
    tab_rates, tab_avail, tab_table, tab_bookings = st.tabs(
        ["💰 Subjects & rates", "🗓️ Availability", "📋 Timetable", "📚 My classes"])
    bookings = svc.list_bookings(tid, "teacher")

    with tab_rates:
        subjects = svc.list_subjects(tid)
        if subjects:
            st.dataframe(pd.DataFrame(
                [{"Subject": s["name"], "Rate per hour": money(s["rate_paise"])} for s in subjects]),
                hide_index=True)
        else:
            st.warning("Add at least one subject so students can find you.")
        with st.form("subject", clear_on_submit=True):
            st.markdown("**Add a subject, or enter an existing name to change its rate**")
            name = st.text_input("Subject")
            rate = st.number_input("Rate per hour (₹)", min_value=1, max_value=100000, value=500, step=50)
            if st.form_submit_button("Save"):
                run_action(lambda: svc.save_subject(tid, name, int(rate) * 100), "Subject saved.")
        if subjects:
            names = {s["id"]: s["name"] for s in subjects}
            victim = st.selectbox("Stop offering", list(names), format_func=names.get)
            if st.button("Remove subject"):
                run_action(lambda: svc.remove_subject(tid, victim),
                           "Subject removed. Existing bookings are unchanged.")

    with tab_avail:
        days = svc.window_dates()
        st.subheader("Set many days at once")
        with st.form("bulk"):
            c1, c2 = st.columns(2)
            first = c1.date_input("From", value=days[0], min_value=days[0], max_value=days[-1])
            last = c2.date_input("To", value=days[-1], min_value=days[0], max_value=days[-1])
            weekdays = st.multiselect("Days of the week", WEEKDAYS, default=WEEKDAYS[:5])
            c3, c4 = st.columns(2)
            start = c3.selectbox("Start time", range(24), index=9, format_func=svc.hour_label)
            end = c4.selectbox("End time", range(1, 25), index=16, format_func=svc.hour_label)
            mode = st.radio("Action", ["Open these hours", "Close these hours"], horizontal=True)
            if st.form_submit_button("Apply"):
                if first > last or start >= end or not weekdays:
                    st.error("Check the date range, the times and the selected weekdays.")
                else:
                    chosen = [first + timedelta(days=i) for i in range((last - first).days + 1)]
                    chosen = [d for d in chosen if WEEKDAYS[d.weekday()] in weekdays]
                    try:
                        if mode == "Open these hours":
                            n = svc.add_availability(tid, chosen, range(start, end))
                            flash(f"Opened {n} new hourly slot(s).")
                        else:
                            n = svc.remove_availability(tid, chosen, range(start, end))
                            flash(f"Closed {n} free slot(s). Booked classes were not changed.")
                    except svc.SchedulerError as e:
                        st.error(str(e))
                    else:
                        st.rerun()

        st.subheader("One-month calendar (click a day to edit it)")
        slots = svc.month_slots(tid)
        selected = month_calendar(slots, "teacher_day", "teacher")
        st.markdown(f"#### Edit {day_label(selected)}")
        booked = [h for h, b in slots[selected].items() if b is not None]
        if booked:
            st.write("Booked (locked): " + ", ".join(svc.range_label(h, 1) for h in booked))
        options = [h for h in range(24)
                   if svc.is_bookable_time(selected, h) and h not in booked]
        current = svc.free_hours(slots[selected], selected)
        if options:
            # The key includes the saved state so the widget resets after bulk edits.
            picked = st.multiselect("Free hours", options, default=current,
                                    format_func=lambda h: svc.range_label(h, 1),
                                    key=f"edit_{selected}_{'-'.join(map(str, current))}")
            if st.button("Save this day", type="primary"):
                run_action(lambda: svc.set_day_availability(tid, selected, picked),
                           "Availability saved.")
        else:
            st.info("There are no editable hours left on this day.")

    with tab_table:
        timetable(svc.month_slots(tid), bookings, "teacher")

    with tab_bookings:
        earned = sum(b["amount_paise"] for b in bookings if b["status"] == "confirmed")
        st.metric("Value of confirmed bookings", money(earned))
        bookings_view(user)


# ---------- student ----------
def student_page(user):
    sid = user["id"]
    st.sidebar.metric("Wallet balance", money(svc.wallet_balance(sid)))
    tab_book, tab_wallet, tab_bookings = st.tabs(["🗓️ Book a class", "💳 Wallet", "📚 My bookings"])

    with tab_book:
        book_tab(sid)

    with tab_wallet:
        st.warning("Demo payment only: no real money moves and no card details are collected.")
        with st.form("topup"):
            amount = st.number_input("Amount (₹)", min_value=1, max_value=100000, value=1000, step=500)
            if st.form_submit_button("Simulate payment"):
                run_action(lambda: svc.top_up(sid, int(amount) * 100), f"₹{int(amount):,} added.")
        history = svc.list_transactions(sid)
        if history:
            st.dataframe(pd.DataFrame([{
                "When": t["created_at"].replace("T", " "), "Type": t["kind"],
                "Amount": money(t["amount_paise"]), "Booking": str(t["booking_id"] or ""),
                "Reference": t["reference"] or "",
            } for t in history]), hide_index=True)

    with tab_bookings:
        bookings_view({"id": sid, "role": "student"})


def book_tab(sid):
    teachers = {t["id"]: t for t in svc.list_bookable_teachers()}
    if not teachers:
        st.info("No teachers are offering classes yet.")
        return
    c1, c2 = st.columns(2)
    tid = c1.selectbox("1. Teacher", list(teachers),
                       format_func=lambda i: f"{teachers[i]['full_name']} (@{teachers[i]['username']})")
    subjects = {s["id"]: s for s in svc.list_subjects(tid)}
    if not subjects:
        st.info("This teacher has no subjects right now.")
        return
    subject_id = c2.selectbox(
        "2. Subject", list(subjects), key=f"subject_{tid}",
        format_func=lambda i: f"{subjects[i]['name']} · {money(subjects[i]['rate_paise'])}/hour")
    rate = subjects[subject_id]["rate_paise"]

    st.markdown("**3. Pick a date**")
    slots = svc.month_slots(tid)
    selected = month_calendar(slots, "student_day", "student")
    with st.expander("See the weekly timetable"):
        timetable(slots, [], "student")

    free = svc.free_hours(slots[selected], selected)
    st.markdown(f"#### {day_label(selected)}")
    if not free:
        st.info("No free hours on this day. Choose a 🟢 day.")
        return
    c3, c4 = st.columns(2)
    start = c3.selectbox("4. Start time", free, format_func=svc.hour_label,
                         key=f"start_{tid}_{selected}")
    available = svc.max_consecutive(free, start)
    balance = svc.wallet_balance(sid)
    affordable = balance // rate
    limit = min(available, affordable)
    c4.write(f"Free in a row: **{available} h**  \nYour balance covers: **{affordable} h**")
    if limit < 1:
        st.warning(f"Add at least {money(rate - balance)} in the Wallet tab to book one hour.")
        return
    hours = c4.selectbox("5. Number of hours", range(1, limit + 1),
                         key=f"hours_{tid}_{subject_id}_{selected}_{start}_{limit}")
    total = rate * hours
    st.info(f"**{subjects[subject_id]['name']}** with **{teachers[tid]['full_name']}**, "
            f"{day_label(selected)}, {svc.range_label(start, hours)}  \n"
            f"Total **{money(total)}** · Balance after booking **{money(balance - total)}**")
    # The price shown is passed along, so a changed rate is never charged silently.
    shown_key = f"{tid}_{subject_id}_{selected}_{start}_{hours}_{rate}"
    if st.button("Pay from wallet & book", type="primary", key=f"book_{shown_key}"):
        run_action(lambda: svc.book(sid, tid, subject_id, selected, start, hours,
                                    expected_rate_paise=rate),
                   "Class booked!")


def main():
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    user = st.session_state.get("user")
    if not user:
        auth_page()
        return
    st.sidebar.markdown(f"**{user['full_name']}**  \n{user['role'].title()}")
    if st.sidebar.button("Log out"):
        st.session_state.clear()
        st.rerun()
    st.title("Teacher dashboard" if user["role"] == "teacher" else "Student dashboard")
    st.caption(f"All times are in {svc.TIMEZONE.key}.")
    (teacher_page if user["role"] == "teacher" else student_page)(user)


main()
