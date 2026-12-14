"""Slots, booking, confirmation, reminders and the calendar file."""

from datetime import date, datetime, timedelta

import pytest

from app import create_app, get_db
from app.commands import due_reminders, queue_reminders
from app.slots import available_slots


@pytest.fixture
def app(tmp_path):
    return create_app({"TESTING": True, "DATABASE": str(tmp_path / "booking.sqlite"),
                       "SECRET_KEY": "test", "REMINDER_HOURS": 24})


@pytest.fixture
def client(app):
    return app.test_client()


def next_weekday(days_ahead=7):
    day = date.today() + timedelta(days=days_ahead)
    while day.weekday() > 4:            # skip Saturday and Sunday
        day += timedelta(days=1)
    return day


def book(client, service_id=1, day=None, name="Sara Adel", email="sara@example.test"):
    day = day or next_weekday()
    page = client.get(f"/book?service_id={service_id}&date={day.isoformat()}").data
    assert b"free slot" in page
    starts_at = f"{day.isoformat()} 10:00"
    return client.post("/book", data={
        "service_id": service_id, "starts_at": starts_at, "customer_name": name,
        "customer_email": email, "customer_phone": "0100 111 2222",
    }, follow_redirects=True)


def test_slots_follow_working_hours_and_duration(app):
    with app.app_context():
        db = get_db()
        service = db.execute("SELECT * FROM services WHERE id = 2").fetchone()  # 60 minutes
        day = next_weekday()
        slots = available_slots(db, service, day.isoformat(),
                                now=datetime.fromisoformat(f"{day.isoformat()} 00:00"))
    assert slots[0]["label"] == "09:00"
    assert slots[-1]["label"] == "16:00"          # 17:00 close minus 60 minutes


def test_closed_day_has_no_slots(app):
    with app.app_context():
        db = get_db()
        service = db.execute("SELECT * FROM services WHERE id = 1").fetchone()
        saturday = date.today() + timedelta(days=(5 - date.today().weekday()) % 7)
        slots = available_slots(db, service, saturday.isoformat())
    assert slots == []


def test_booking_creates_a_confirmation_and_blocks_the_slot(client, app):
    response = book(client)
    assert b"Booking reference" in response.data
    with app.app_context():
        db = get_db()
        booking = db.execute("SELECT * FROM bookings").fetchone()
        messages = db.execute("SELECT * FROM outbox").fetchall()
        service = db.execute("SELECT * FROM services WHERE id = 1").fetchone()
        day = booking["starts_at"][:10]
        slots = available_slots(db, service, day, now=datetime.fromisoformat(f"{day} 00:00"))
    assert booking["status"] == "booked"
    assert len(messages) == 1 and messages[0]["kind"] == "confirmation"
    assert "10:00" not in [slot["label"] for slot in slots]


def test_double_booking_the_same_slot_is_refused(client, app):
    day = next_weekday()
    book(client, day=day)
    response = client.post("/book", data={
        "service_id": 1, "starts_at": f"{day.isoformat()} 10:00", "customer_name": "Omar",
    }, follow_redirects=True)
    assert b"taken while you were choosing" in response.data
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) AS n FROM bookings").fetchone()["n"] == 1


def test_cancelling_frees_the_slot_and_writes_a_message(client, app):
    book(client)
    with app.app_context():
        reference = get_db().execute("SELECT reference FROM bookings").fetchone()["reference"]
        booking = get_db().execute("SELECT starts_at FROM bookings").fetchone()
    client.post(f"/booking/{reference}/cancel")
    with app.app_context():
        db = get_db()
        kinds = [row["kind"] for row in db.execute("SELECT kind FROM outbox").fetchall()]
        service = db.execute("SELECT * FROM services WHERE id = 1").fetchone()
        day = booking["starts_at"][:10]
        slots = available_slots(db, service, day, now=datetime.fromisoformat(f"{day} 00:00"))
    assert "cancellation" in kinds
    assert booking["starts_at"][11:] in [slot["label"] for slot in slots]


def test_reminder_is_queued_once_inside_the_window(client, app):
    book(client)
    with app.app_context():
        db = get_db()
        booking = db.execute("SELECT * FROM bookings").fetchone()
        just_before = datetime.fromisoformat(booking["starts_at"]) - timedelta(hours=30)
        assert due_reminders(db, 24, now=just_before) == []
        just_inside = datetime.fromisoformat(booking["starts_at"]) - timedelta(hours=20)
        assert len(due_reminders(db, 24, now=just_inside)) == 1
        queued = queue_reminders(db, 24, now=just_inside)
        assert queued == [booking["reference"]]
        assert queue_reminders(db, 24, now=just_inside) == []      # not twice


def test_calendar_file_is_served(client, app):
    book(client)
    with app.app_context():
        reference = get_db().execute("SELECT reference FROM bookings").fetchone()["reference"]
    response = client.get(f"/booking/{reference}.ics")
    assert response.status_code == 200
    assert b"BEGIN:VEVENT" in response.data
    assert b"DTSTART:" in response.data


def test_admin_page_lists_bookings_and_the_outbox(client):
    book(client)
    page = client.get("/admin").data
    assert b"Sara Adel" in page
    assert b"confirmation" in page


def test_missing_name_is_refused(client):
    day = next_weekday()
    response = client.post("/book", data={"service_id": 1, "starts_at": f"{day.isoformat()} 10:00",
                                          "customer_name": ""}, follow_redirects=True)
    assert b"needed" in response.data
