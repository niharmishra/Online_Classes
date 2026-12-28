"""Optional demo data:  python seed_demo.py"""
import services as svc
from db import init_db

PASSWORD = "demo123"


def main():
    init_db()
    try:
        asha = svc.register("asha", "Asha Sharma", PASSWORD, "teacher")
        ravi = svc.register("ravi", "Ravi Kumar", PASSWORD, "teacher")
        student = svc.register("student1", "Priya Student", PASSWORD, "student")
    except svc.SchedulerError as e:
        print(f"Demo data not added: {e}")
        return
    svc.save_subject(asha, "Mathematics", 600_00)
    svc.save_subject(asha, "Physics", 700_00)
    svc.save_subject(ravi, "English", 450_00)
    days = svc.window_dates()
    svc.add_availability(asha, [d for d in days if d.weekday() < 5], range(16, 20))
    svc.add_availability(ravi, [d for d in days if d.weekday() >= 5], range(9, 13))
    svc.top_up(student, 5000_00)
    print(f"Demo users: asha, ravi (teachers), student1 (student). Password: {PASSWORD}")


if __name__ == "__main__":
    main()
