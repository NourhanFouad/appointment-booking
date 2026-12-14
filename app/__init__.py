"""Appointment booking for a small service business.

One person's calendar: a weekly working-hours rule, services with a duration,
and slots generated from those two. Booking writes a confirmation into an
outbox, and a reminder command fills the same outbox before the slot. Nothing
is emailed from this repo: the outbox is where a real sender would plug in.
"""

import os
import secrets
import sqlite3
from datetime import date, datetime, time, timedelta
from pathlib import Path

from flask import (
    Flask, abort, current_app, flash, g, redirect, render_template, request, url_for,
)

from .slots import available_slots, overlaps

SCHEMA = """
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    duration_min INTEGER NOT NULL CHECK (duration_min > 0),
    price_cents INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS working_hours (
    weekday INTEGER PRIMARY KEY CHECK (weekday BETWEEN 0 AND 6),  -- Monday = 0
    opens_at TEXT NOT NULL,
    closes_at TEXT NOT NULL,
    is_open INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL UNIQUE,
    service_id INTEGER NOT NULL REFERENCES services(id),
    starts_at TEXT NOT NULL,          -- 'YYYY-MM-DD HH:MM'
    ends_at TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    customer_phone TEXT NOT NULL DEFAULT '',
    customer_email TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled', 'completed')),
    reminder_sent_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER REFERENCES bookings(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('confirmation', 'reminder', 'cancellation')),
    to_email TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_bookings_start ON bookings(starts_at, status);
"""

DEFAULT_HOURS = [("09:00", "17:00")] * 5 + [(None, None)] * 2


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def seed_defaults(db):
    if db.execute("SELECT COUNT(*) AS n FROM services").fetchone()["n"] == 0:
        db.executemany(
            "INSERT INTO services (name, duration_min, price_cents) VALUES (?, ?, ?)",
            [("Consultation", 30, 20000), ("Full session", 60, 35000), ("Quick check", 15, 12000)],
        )
    if db.execute("SELECT COUNT(*) AS n FROM working_hours").fetchone()["n"] == 0:
        for weekday, (opens, closes) in enumerate(DEFAULT_HOURS):
            db.execute(
                "INSERT INTO working_hours (weekday, opens_at, closes_at, is_open) VALUES (?, ?, ?, ?)",
                (weekday, opens or "09:00", closes or "17:00", 1 if opens else 0),
            )
    db.commit()


def booking_by_reference(db, reference):
    return db.execute("SELECT * FROM bookings WHERE reference = ?", (reference,)).fetchone()


def service_by_id(db, service_id):
    return db.execute("SELECT * FROM services WHERE id = ?", (service_id,)).fetchone()


def make_reference():
    return "BK-" + secrets.token_hex(3).upper()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "demo-key-not-for-production"),
        DATABASE=os.environ.get("DATABASE", str(Path(app.instance_path) / "booking.sqlite")),
        BUSINESS_NAME="Nour Studio",
        REMINDER_HOURS=24,
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.instance_path, exist_ok=True)
    with app.app_context():
        get_db().executescript(SCHEMA)
        get_db().commit()
        seed_defaults(get_db())

    @app.get("/")
    def index():
        db = get_db()
        services = db.execute("SELECT * FROM services WHERE is_active = 1 ORDER BY duration_min").fetchall()
        return render_template("index.html", services=services, business=app.config["BUSINESS_NAME"])

    @app.get("/book")
    def book():
        db = get_db()
        service = service_by_id(db, request.args.get("service_id", type=int))
        if service is None:
            flash("Pick a service first.", "warning")
            return redirect(url_for("index"))
        day = request.args.get("date") or date.today().isoformat()
        slots = available_slots(db, service, day)
        return render_template("book.html", service=service, day=day, slots=slots,
                               business=app.config["BUSINESS_NAME"])

    @app.post("/book")
    def submit_booking():
        db = get_db()
        service = service_by_id(db, request.form.get("service_id", type=int))
        if service is None:
            abort(400)
        starts_at = (request.form.get("starts_at") or "").strip()
        name = request.form.get("customer_name", "").strip()
        email = request.form.get("customer_email", "").strip()
        phone = request.form.get("customer_phone", "").strip()

        if not starts_at or not name:
            flash("A slot, a name and a way to reach you are needed.", "error")
            return redirect(url_for("book", service_id=service["id"]))
        if not available_slots(db, service, starts_at[:10]) or starts_at not in {
            slot["starts_at"] for slot in available_slots(db, service, starts_at[:10])
        }:
            flash("That slot was taken while you were choosing. Pick another.", "error")
            return redirect(url_for("book", service_id=service["id"], date=starts_at[:10]))

        end = datetime.fromisoformat(starts_at) + timedelta(minutes=service["duration_min"])
        reference = make_reference()
        cur = db.execute(
            "INSERT INTO bookings (reference, service_id, starts_at, ends_at, customer_name, "
            "customer_phone, customer_email, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (reference, service["id"], starts_at, end.strftime("%Y-%m-%d %H:%M"), name[:80],
             phone[:40], email[:120], request.form.get("notes", "").strip()[:400]),
        )
        db.execute(
            "INSERT INTO outbox (booking_id, kind, to_email, subject, body) VALUES (?, 'confirmation', ?, ?, ?)",
            (cur.lastrowid, email,
             f"Your {service['name']} on {starts_at}",
             f"Hello {name},\n\nYour {service['name']} is booked for {starts_at} "
             f"({service['duration_min']} minutes).\nReference: {reference}\n\n"
             f"If you need to change it, reply to this message.\n\n{app.config['BUSINESS_NAME']}"),
        )
        db.commit()
        return redirect(url_for("confirmation", reference=reference))

    @app.get("/booking/<reference>")
    def confirmation(reference):
        db = get_db()
        booking = booking_by_reference(db, reference)
        if booking is None:
            abort(404)
        service = service_by_id(db, booking["service_id"])
        messages = db.execute(
            "SELECT * FROM outbox WHERE booking_id = ? ORDER BY id", (booking["id"],)
        ).fetchall()
        return render_template("confirmation.html", booking=booking, service=service,
                               messages=messages, business=app.config["BUSINESS_NAME"])

    @app.get("/booking/<reference>.ics")
    def calendar_file(reference):
        db = get_db()
        booking = booking_by_reference(db, reference)
        if booking is None:
            abort(404)
        service = service_by_id(db, booking["service_id"])
        start = datetime.fromisoformat(booking["starts_at"]).strftime("%Y%m%dT%H%M%S")
        end = datetime.fromisoformat(booking["ends_at"]).strftime("%Y%m%dT%H%M%S")
        body = "\r\n".join([
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//appointment-booking//EN",
            "BEGIN:VEVENT", f"UID:{booking['reference']}@demo",
            f"DTSTART:{start}", f"DTEND:{end}",
            f"SUMMARY:{service['name']} at {app.config['BUSINESS_NAME']}",
            f"DESCRIPTION:Reference {booking['reference']}", "END:VEVENT", "END:VCALENDAR", "",
        ])
        return app.response_class(body, mimetype="text/calendar", headers={
            "Content-Disposition": f'attachment; filename="{booking["reference"]}.ics"'})

    @app.post("/booking/<reference>/cancel")
    def cancel(reference):
        db = get_db()
        booking = booking_by_reference(db, reference)
        if booking is None:
            abort(404)
        if booking["status"] == "booked":
            db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking["id"],))
            db.execute(
                "INSERT INTO outbox (booking_id, kind, to_email, subject, body) "
                "VALUES (?, 'cancellation', ?, ?, ?)",
                (booking["id"], booking["customer_email"],
                 f"Cancelled: {booking['starts_at']}",
                 f"Your booking {booking['reference']} on {booking['starts_at']} has been cancelled."),
            )
            db.commit()
            flash("Booking cancelled.", "success")
        return redirect(url_for("confirmation", reference=reference))

    @app.get("/admin")
    def admin():
        db = get_db()
        rows = db.execute(
            "SELECT b.*, s.name AS service_name FROM bookings b JOIN services s ON s.id = b.service_id "
            "ORDER BY b.starts_at DESC LIMIT 200"
        ).fetchall()
        outbox = db.execute("SELECT * FROM outbox ORDER BY id DESC LIMIT 20").fetchall()
        return render_template("admin.html", bookings=rows, outbox=outbox,
                               reminder_hours=app.config["REMINDER_HOURS"])

    @app.get("/health")
    def health():
        return {"status": "ok"}

    from .commands import register_cli

    register_cli(app)
    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5010)
