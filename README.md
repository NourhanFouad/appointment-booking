# Appointment booking

A small booking page for a one-person service business: a customer picks a
service, sees the times that are actually free, books one, and gets a
confirmation with a reference and a calendar file. A reminder command queues the
day-before message. No paid service, no external calendar, no account.

## What it does

- **Services** with a duration and a price (three seeded: 15, 30 and 60 minutes).
- **Working hours** per weekday in the database; slots are generated from those
  hours and the service duration on a 15-minute grid.
- **Real availability**: slots that overlap an existing booking, fall outside
  working hours, are too short for the service, or are already in the past are
  not offered. If two people pick the same slot, the second booking is refused
  and the slot is re-offered.
- **Booking** stores the appointment, its end time and a reference like
  `BK-4F2A91`, and writes a confirmation message into an outbox.
- **Confirmation page**: the reference, the details, a `.ics` file that adds the
  appointment to any calendar, a cancel button, and the messages that were
  written.
- **Reminders**: `flask send-reminders` queues a reminder for every booking that
  starts inside the reminder window (24 hours by default), and marks it so the
  same reminder is never queued twice. Run it from cron, hourly.
- **Admin page** listing every booking and the recent outbox.

## What it does not do

- **Nothing is emailed.** The outbox is a table, not a mail server; wiring it to
  a real sender means calling your provider's API where the outbox row is
  written. That is the honest boundary of this demo.
- One calendar, no staff accounts, no login. Every visitor sees the same
  availability and anyone with the reference can cancel.
- No time zones: times are local to the business, stored as text.
- No payments, no deposits, no SMS.
- The business name and services are sample data.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py            # http://127.0.0.1:5010

flask --app app send-reminders    # queue reminders for the next 24 hours
```

## Tests

```bash
PYTHONPATH=. pytest -q
```

9 tests: slot generation follows hours and duration, a closed day has no slots,
booking writes a confirmation and blocks the slot, double booking is refused,
cancelling frees the slot and writes a message, the reminder is queued once and
only inside the window, the calendar file is served, the admin page lists
bookings, and a missing name is refused.

## Layout

```
app/__init__.py     app factory, routes, booking and cancellation
app/slots.py        working hours, busy intervals, slot generation
app/commands.py     flask send-reminders
app/templates/      service list, slot picker, confirmation, admin
tests/test_booking.py
```
