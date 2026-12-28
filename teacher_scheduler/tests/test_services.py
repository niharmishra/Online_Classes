import threading
from datetime import datetime, timedelta

import pytest

import services as svc
from db import init_db, read

NOW = datetime(2026, 11, 30, 10, 30)
TOMORROW = NOW.date() + timedelta(days=1)
LATER = NOW.date() + timedelta(days=5)


@pytest.fixture
def env(tmp_path):
    p = str(tmp_path / "t.db")
    init_db(p)
    t = svc.register("teach", "T One", "secret1", "teacher", path=p)
    s = svc.register("stud", "S One", "secret1", "student", path=p)
    svc.save_subject(t, "Maths", 500_00, path=p)
    sub = svc.list_subjects(t, path=p)[0]["id"]
    svc.add_availability(t, [LATER, TOMORROW], range(9, 13), now=NOW, path=p)
    svc.top_up(s, 2000_00, path=p)
    return dict(p=p, t=t, s=s, sub=sub)


def do_book(e, d=LATER, start=9, hours=2, student=None, **kw):
    return svc.book(student or e["s"], e["t"], e["sub"], d, start, hours, now=NOW, path=e["p"], **kw)


def free(e, d=LATER):
    return svc.free_hours(svc.month_slots(e["t"], NOW, e["p"])[d], d, NOW)


def test_window_is_31_days():
    days = svc.window_dates(NOW)
    assert len(days) == 31 and days[0] == NOW.date() and days[-1] == NOW.date() + timedelta(30)


def test_past_and_out_of_window_hours_not_opened(env):
    today = NOW.date()
    assert svc.add_availability(env["t"], [today], [9, 10, 11], now=NOW, path=env["p"]) == 1
    assert svc.add_availability(env["t"], [today + timedelta(31)], [9], now=NOW, path=env["p"]) == 0


def test_login_and_duplicate_username(env):
    assert svc.login("STUD", "secret1", env["p"])["role"] == "student"
    with pytest.raises(svc.SchedulerError):
        svc.login("stud", "wrong", env["p"])
    with pytest.raises(svc.SchedulerError):
        svc.register("Stud", "X", "secret1", "student", env["p"])


def test_booking_charges_and_reserves(env):
    do_book(env)
    assert svc.wallet_balance(env["s"], env["p"]) == 1000_00
    assert free(env) == [11, 12]


@pytest.mark.parametrize("kw", [
    dict(hours=5),                    # runs past availability
    dict(start=8),                    # hour not open
    dict(hours=0),
    dict(d=NOW.date(), start=9),      # past
    dict(expected_rate_paise=1),      # stale price
])
def test_invalid_booking_changes_nothing(env, kw):
    with pytest.raises(svc.SchedulerError):
        do_book(env, **kw)
    assert svc.wallet_balance(env["s"], env["p"]) == 2000_00
    assert free(env) == [9, 10, 11, 12]


def test_payment_limits_hours(env):
    do_book(env, hours=4)  # exactly spends the balance
    with pytest.raises(svc.SchedulerError, match="balance"):
        do_book(env, d=TOMORROW, hours=1)


def test_student_cannot_overlap_across_teachers(env):
    p = env["p"]
    t2 = svc.register("teach2", "T Two", "secret1", "teacher", p)
    svc.save_subject(t2, "English", 100_00, p)
    svc.add_availability(t2, [LATER], [10], now=NOW, path=p)
    do_book(env)
    with pytest.raises(svc.SchedulerError, match="another class"):
        svc.book(env["s"], t2, svc.list_subjects(t2, p)[0]["id"], LATER, 10, 1, now=NOW, path=p)


def test_concurrent_students_only_one_wins(env):
    p = env["p"]
    others = []
    for i in range(8):
        s = svc.register(f"other{i}", "O", "secret1", "student", p)
        svc.top_up(s, 1000_00, p)
        others.append(s)
    results = []

    def attempt(s):
        try:
            do_book(env, student=s)
            results.append("ok")
        except svc.SchedulerError:
            results.append("no")

    threads = [threading.Thread(target=attempt, args=(s,)) for s in others]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["no"] * 7 + ["ok"]
    assert sum(svc.wallet_balance(s, p) for s in others) == 7000_00


@pytest.mark.parametrize("who,expected_free", [("s", [9, 10, 11, 12]), ("t", [11, 12])])
def test_cancel_refunds_once(env, who, expected_free):
    b = do_book(env)
    svc.cancel_booking(b, env[who], now=NOW, path=env["p"])
    assert svc.wallet_balance(env["s"], env["p"]) == 2000_00
    assert free(env) == expected_free
    with pytest.raises(svc.SchedulerError):
        svc.cancel_booking(b, env[who], now=NOW, path=env["p"])


def test_cancel_notice_and_ownership(env):
    b = do_book(env, d=TOMORROW)  # 22.5 hours away
    stranger = svc.register("stranger", "X", "secret1", "student", env["p"])
    for user in (env["s"], stranger):
        with pytest.raises(svc.SchedulerError):
            svc.cancel_booking(b, user, now=NOW, path=env["p"])
    svc.cancel_booking(b, env["t"], now=NOW, path=env["p"])


def test_editing_availability_keeps_booked_hours(env):
    do_book(env)
    svc.set_day_availability(env["t"], LATER, [14], now=NOW, path=env["p"])
    day = svc.month_slots(env["t"], NOW, env["p"])[LATER]
    assert sorted(day) == [9, 10, 14] and day[9] and day[10] and day[14] is None
    assert svc.remove_availability(env["t"], [LATER], range(24), path=env["p"]) == 1


def test_rate_change_and_ledger(env):
    do_book(env, hours=1)
    svc.save_subject(env["t"], "maths", 900_00, env["p"])
    assert svc.list_bookings(env["s"], "student", env["p"])[0]["amount_paise"] == 500_00
    assert len(svc.list_subjects(env["t"], env["p"])) == 1
    total = sum(t["amount_paise"] for t in svc.list_transactions(env["s"], env["p"]))
    assert total == svc.wallet_balance(env["s"], env["p"])


def test_max_consecutive():
    assert svc.max_consecutive([9, 10, 12], 9) == 2
