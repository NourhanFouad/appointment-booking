"""`flask send-reminders`: fill the outbox for bookings starting soon."""

from datetime import datetime, timedelta

import click
from flask import current_app

from . import get_db


def due_reminders(db, hours_ahead=24, now=None):
    now = now or datetime.now()
    horizon = now + timedelta(hours=hours_ahead)
    return db.execute(
        "SELECT b.*, s.name AS service_name FROM bookings b JOIN services s ON s.id = b.service_id "
        "WHERE b.status = 'booked' AND b.reminder_sent_at IS NULL "
        "AND b.starts_at > ? AND b.starts_at <= ? ORDER BY b.starts_at",
        (now.strftime("%Y-%m-%d %H:%M"), horizon.strftime("%Y-%m-%d %H:%M")),
    ).fetchall()


def queue_reminders(db, hours_ahead=24, now=None):
    queued = []
    for booking in due_reminders(db, hours_ahead, now):
        db.execute(
            "INSERT INTO outbox (booking_id, kind, to_email, subject, body) VALUES (?, 'reminder', ?, ?, ?)",
            (booking["id"], booking["customer_email"],
             f"Reminder: {booking['service_name']} on {booking['starts_at']}",
             f"Hello {booking['customer_name']},\n\nA reminder about your {booking['service_name']} "
             f"on {booking['starts_at']}.\nReference: {booking['reference']}\n\n"
             f"{current_app.config['BUSINESS_NAME']}"),
        )
        db.execute("UPDATE bookings SET reminder_sent_at = datetime('now') WHERE id = ?",
                   (booking["id"],))
        queued.append(booking["reference"])
    db.commit()
    return queued


def register_cli(app):
    @app.cli.command("send-reminders")
    def send_reminders():
        """Queue a reminder for every booking starting inside the reminder window."""
        with app.app_context():
            db = get_db()
            queued = queue_reminders(db, app.config["REMINDER_HOURS"])
        click.echo(f"queued {len(queued)} reminder(s)")
