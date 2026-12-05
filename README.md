# CarePoint Online Appointment System

A responsive appointment-booking application built with Flask, SQLite, Jinja2, Bootstrap 5, and Font Awesome. The initial catalog includes example services, one example provider, and weekday opening hours; no sample user or administrator password is created.

## Project structure

```text
online_appointment_system/
├── app.py                       # User/admin routes, validation, booking logic, CLI
├── database.py                  # SQLite schema, connection helpers, starter catalog
├── requirements.txt
├── README.md
├── instance/
│   └── appointments.sqlite3     # Created automatically; do not commit real user data
├── templates/                   # Jinja2 pages and shared layout
└── static/
    ├── css/style.css
    └── js/script.js
```

`1.py` in the parent workspace is unrelated and was not changed.

## Run on Windows PowerShell

Open PowerShell in this project folder:

```powershell
cd "C:\Users\Akash kumar singh\Desktop\test\online_appointment_system"
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))")
flask --app app init-db
flask --app app run
```

Open <http://127.0.0.1:5000/>. Keep the same `SECRET_KEY` in the PowerShell session while using the app. For a persistent local development key, set it in your user environment or load it from a local `.env` file using an environment manager; do not commit secrets. Set `$env:FLASK_DEBUG = "1"` only when actively debugging locally. Do not use Flask's development server/debug mode in production.

If PowerShell blocks activation, use the process-only policy and activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Create an administrator securely

Create an admin only from the project directory and an activated virtual environment:

```powershell
flask --app app create-admin
```

Enter the administrator name, email, and a unique password of at least 12 characters at the prompts. The password is not echoed and is stored as a Werkzeug password hash. There is no built-in/default admin account. Sign in at `/admin/login`.

## Database and booking behavior

The database is created in `instance/appointments.sqlite3` at application startup. `flask --app app init-db` can also initialize it explicitly. SQLite foreign keys and parameterized queries are enabled. Tables store users, administrators, services, providers, provider/service assignments, weekly availability, and appointments.

Availability uses weekdays (Monday = 0), local 24-hour time, and configurable slot intervals. A service must fit entirely inside a provider's working window. Only future dates and open slots are offered. The booking POST rechecks availability inside a SQLite `BEGIN IMMEDIATE` transaction; a partial unique index prevents two pending/approved bookings for the same provider, date, and start time. Cancelled/rejected bookings free the slot. Elapsed approved bookings become completed; elapsed pending bookings become expired. Service/provider records connected to appointment history should be deactivated rather than deleted.

The default catalog is inserted only when its respective table is empty. Add or edit providers and their schedules in the administrator area before opening booking to customers.

## Test the modules

Run the focused application tests:

```powershell
python -m unittest discover -s tests -v
```

Manual smoke test:

1. Register a customer, sign in, update the profile, then sign out and back in.
2. Browse and search services. Book a future weekday slot with the seeded provider; verify it appears as pending in Dashboard and My appointments.
3. In a second browser/private window, verify the same provider/time is no longer offered. Cancel the first booking and confirm the slot becomes available again.
4. Create an administrator with `flask --app app create-admin`; sign in at `/admin/login`.
5. Add/edit a service and provider, assign the service, and add/remove availability. Verify the booking form reflects the changes.
6. Approve or reject a pending appointment, filter appointments by status, and download the CSV report.
7. Verify unauthenticated visits to `/dashboard` and `/admin` redirect to their respective login pages.

CSRF protection is enabled on all form submissions. User and administrator pages use separate session identities. Set `SECRET_KEY` in the environment before launching; the application generates a random process-only key if it is missing, so sessions will not survive a restart in that case.
