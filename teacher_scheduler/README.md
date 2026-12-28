# Teacher Scheduler (Streamlit + SQLite)

## Run
Needs Python 3.9 or newer.

    python -m venv .venv
    source .venv/bin/activate        # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    python seed_demo.py              # optional demo data
    streamlit run app.py

Demo logins (after seeding), password `demo123`:
`asha` and `ravi` (teachers), `student1` (student, ₹5,000 in wallet).
Skip seeding, or delete `scheduler.db`, for anything other than a local demo.

To try both sides at once, log in as teacher in one browser tab and as student in another.
Refreshing a tab logs you out. Click any button or change tabs to see the other user's latest changes.

## Teacher
1. **Subjects & rates:** set an hourly rate for each subject.
2. **Availability:** open or close hours in bulk (date range, weekdays, times), or click a calendar day to edit it.
3. **Timetable / My classes:** see who booked what, and cancel if needed.

## Student
1. **Wallet:** add money (simulated).
2. **Book a class:** teacher, subject, date, start time, hours, then pay.
   The hours offered are limited by both the free consecutive hours and the wallet balance.
3. **My bookings:** view or cancel.

## Rules
- The calendar is a rolling 31 days (today plus 30).
- Slots are whole hours, starting on the hour.
- A teacher's hour can be booked once; a student can't have two classes at the same time.
- Payment and reservation happen in one database transaction.
- Students can cancel up to 24 hours ahead. Teachers can cancel any time before the class starts.
  Both give a full refund. A teacher cancellation also closes those hours.
- A rate change doesn't affect existing bookings.
- Availability is date-specific. As the window moves forward, the teacher opens the new days.

Settings: `SCHEDULER_TZ` (default `Asia/Kolkata`), `SCHEDULER_DB` (database path).
`WINDOW_DAYS` and `CANCEL_NOTICE_HOURS` are in `services.py`. Currency is ₹.

## Files
`app.py` (screens), `services.py` (rules), `db.py` (schema), `seed_demo.py`, `tests/`.

## Tests
    pip install pytest
    python -m pytest

## Before real use
- Replace `top_up` with a payment gateway (e.g. Razorpay or Stripe) and credit the wallet
  only after server-side verification. The demo lets any student add money for free.
- Anyone can register as a teacher: add approval.
- Add HTTPS, login rate limiting, password reset, persistent sessions and database backups.
- Teacher payouts and reminders are not included.
