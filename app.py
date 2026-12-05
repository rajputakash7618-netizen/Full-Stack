"""Online appointment booking system built with Flask and SQLite."""

import csv
import io
import os
import secrets
import sqlite3
from datetime import date, datetime, time, timedelta
from functools import wraps

import click
from flask import (
    Flask, abort, flash, make_response, redirect, render_template, request,
    session, url_for,
)
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash

from database import close_db, get_db, init_db


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        DATABASE=os.path.join(app.instance_path, "appointments.sqlite3"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.instance_path, exist_ok=True)
    csrf = CSRFProtect(app)
    app.teardown_appcontext(close_db)

    with app.app_context():
        init_db()

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                flash("Please log in to continue.", "warning")
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)
        return wrapped

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("admin_id"):
                flash("Please sign in as an administrator.", "warning")
                return redirect(url_for("admin_login", next=request.path))
            return view(*args, **kwargs)
        return wrapped

    def valid_date(value):
        try:
            parsed = date.fromisoformat(value)
            return parsed if parsed >= date.today() else None
        except (TypeError, ValueError):
            return None

    def make_slots(provider_id, service_id, day):
        """Return open starts for the selected provider, service, and date."""
        db = get_db()
        service = db.execute(
            "SELECT duration_minutes FROM services WHERE id = ? AND active = 1", (service_id,)
        ).fetchone()
        if service is None:
            return []
        availability = db.execute(
            """SELECT start_time, end_time, slot_minutes
               FROM provider_availability
               WHERE provider_id = ? AND day_of_week = ? ORDER BY start_time""",
            (provider_id, day.weekday()),
        ).fetchall()
        busy = db.execute(
            """SELECT a.appointment_time, s.duration_minutes
               FROM appointments a JOIN services s ON s.id = a.service_id
               WHERE a.provider_id = ? AND a.appointment_date = ?
                 AND a.status IN ('pending', 'approved')""",
            (provider_id, day.isoformat()),
        ).fetchall()
        duration = int(service["duration_minutes"])
        slots = []
        for window in availability:
            start = datetime.combine(day, time.fromisoformat(window["start_time"]))
            end = datetime.combine(day, time.fromisoformat(window["end_time"]))
            step = int(window["slot_minutes"])
            cursor = start
            while cursor + timedelta(minutes=duration) <= end:
                slot = cursor.strftime("%H:%M")
                candidate_end = cursor + timedelta(minutes=duration)
                overlaps = any(
                    cursor < datetime.combine(
                        day, time.fromisoformat(row["appointment_time"])
                    ) + timedelta(minutes=int(row["duration_minutes"]))
                    and candidate_end > datetime.combine(
                        day, time.fromisoformat(row["appointment_time"])
                    )
                    for row in busy
                )
                if cursor > datetime.now() and not overlaps:
                    slots.append(slot)
                cursor += timedelta(minutes=step)
        return slots

    @app.before_request
    def update_past_appointments():
        """Mark elapsed appointments so their status stays current."""
        db = get_db()
        now = datetime.now().isoformat(timespec="minutes")
        db.execute(
            """UPDATE appointments
               SET status = CASE WHEN status = 'approved' THEN 'completed' ELSE 'expired' END
               WHERE status IN ('pending', 'approved')
                 AND appointment_date || 'T' || appointment_time < ?""",
            (now,),
        )

    @app.context_processor
    def add_template_values():
        return {
            "current_user": get_db().execute(
                "SELECT id, name, email FROM users WHERE id = ?", (session.get("user_id"),)
            ).fetchone() if session.get("user_id") else None,
            "current_admin": bool(session.get("admin_id")),
            "today": date.today().isoformat(),
        }

    @app.route("/")
    def home():
        services = get_db().execute(
            "SELECT * FROM services WHERE active = 1 ORDER BY name LIMIT 3"
        ).fetchall()
        return render_template("index.html", services=services)

    @app.route("/about")
    def about():
        return render_template("about.html")

    @app.route("/services")
    def services():
        term = request.args.get("q", "").strip()
        query = """SELECT s.*, COUNT(DISTINCT CASE WHEN p.active = 1 THEN p.id END) AS provider_count
                   FROM services s
                   LEFT JOIN provider_services ps ON ps.service_id = s.id
                   LEFT JOIN providers p ON p.id = ps.provider_id AND p.active = 1
                   WHERE s.active = 1"""
        params = []
        if term:
            query += " AND (s.name LIKE ? OR s.description LIKE ?)"
            params.extend((f"%{term}%", f"%{term}%"))
        query += " GROUP BY s.id ORDER BY s.name"
        rows = get_db().execute(query, params).fetchall()
        return render_template("services.html", services=rows, search=term)

    @app.route("/register", methods=("GET", "POST"))
    def register():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            password = request.form.get("password", "")
            confirm = request.form.get("confirm_password", "")
            if not name or len(name) > 100 or "@" not in email or len(email) > 254:
                flash("Enter a valid name and email address.", "danger")
            elif len(password) < 8:
                flash("Use a password with at least 8 characters.", "danger")
            elif password != confirm:
                flash("The passwords do not match.", "danger")
            else:
                try:
                    get_db().execute(
                        "INSERT INTO users (name, email, phone, password_hash) VALUES (?, ?, ?, ?)",
                        (name, email, phone[:30], generate_password_hash(password)),
                    )
                except sqlite3.IntegrityError:
                    flash("An account with that email already exists.", "danger")
                else:
                    flash("Your account is ready. Please log in.", "success")
                    return redirect(url_for("login"))
        return render_template("register.html")

    @app.route("/login", methods=("GET", "POST"))
    def login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            user = get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if user is None or not check_password_hash(user["password_hash"], password):
                flash("Email or password is incorrect.", "danger")
            else:
                session.clear()
                session["user_id"] = user["id"]
                flash("Welcome back, " + user["name"] + ".", "success")
                next_url = request.args.get("next") or url_for("dashboard")
                if not next_url.startswith("/") or next_url.startswith("//"):
                    next_url = url_for("dashboard")
                return redirect(next_url)
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        flash("You have been signed out.", "info")
        return redirect(url_for("home"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        db = get_db()
        user_id = session["user_id"]
        upcoming = db.execute(
            """SELECT a.*, s.name AS service_name, p.name AS provider_name
               FROM appointments a JOIN services s ON s.id = a.service_id
               JOIN providers p ON p.id = a.provider_id
               WHERE a.user_id = ? AND a.status IN ('pending', 'approved')
               ORDER BY a.appointment_date, a.appointment_time LIMIT 5""",
            (user_id,),
        ).fetchall()
        totals = db.execute(
            """SELECT COUNT(*) AS all_count,
                      SUM(CASE WHEN status IN ('pending','approved') THEN 1 ELSE 0 END) AS upcoming
               FROM appointments WHERE user_id = ?""",
            (user_id,),
        ).fetchone()
        return render_template("dashboard.html", appointments=upcoming, totals=totals)

    @app.route("/book", methods=("GET", "POST"))
    @login_required
    def book_appointment():
        db = get_db()
        services_list = db.execute(
            "SELECT id, name, duration_minutes, price FROM services WHERE active = 1 ORDER BY name"
        ).fetchall()
        service_id = request.values.get("service_id", type=int)
        provider_id = request.values.get("provider_id", type=int)
        chosen_date = request.values.get("appointment_date", "")
        parsed_date = valid_date(chosen_date)
        providers_list = []
        slots = []
        if service_id:
            providers_list = db.execute(
                """SELECT p.id, p.name, p.title FROM providers p
                   JOIN provider_services ps ON ps.provider_id = p.id
                   WHERE ps.service_id = ? AND p.active = 1 ORDER BY p.name""",
                (service_id,),
            ).fetchall()
        if provider_id and service_id and parsed_date:
            allowed = any(provider["id"] == provider_id for provider in providers_list)
            if allowed:
                slots = make_slots(provider_id, service_id, parsed_date)

        if request.method == "POST":
            notes = request.form.get("notes", "").strip()
            if not service_id or not provider_id or not parsed_date:
                flash("Choose a valid service, provider, and future date.", "danger")
            elif len(notes) > 500:
                flash("Notes must be 500 characters or fewer.", "danger")
            elif request.form.get("appointment_time") not in slots:
                flash("That time is no longer available. Please choose another slot.", "danger")
            else:
                try:
                    db.execute("BEGIN IMMEDIATE")
                    if request.form["appointment_time"] not in make_slots(provider_id, service_id, parsed_date):
                        db.rollback()
                        flash("That time was just booked. Please choose another slot.", "warning")
                    else:
                        db.execute(
                            """INSERT INTO appointments
                               (user_id, service_id, provider_id, appointment_date, appointment_time, notes)
                               VALUES (?, ?, ?, ?, ?, ?)""",
                            (session["user_id"], service_id, provider_id, parsed_date.isoformat(),
                             request.form["appointment_time"], notes),
                        )
                        db.commit()
                        flash("Appointment booked! It is pending provider approval.", "success")
                        return redirect(url_for("my_appointments"))
                except sqlite3.IntegrityError:
                    db.rollback()
                    flash("That time was just booked. Please select another slot.", "warning")
                except Exception:
                    db.rollback()
                    raise

        return render_template(
            "book_appointment.html", services=services_list, providers=providers_list,
            slots=slots, selected_service=service_id, selected_provider=provider_id,
            selected_date=chosen_date if parsed_date else "",
        )

    @app.route("/appointments")
    @login_required
    def my_appointments():
        appointments = get_db().execute(
            """SELECT a.*, s.name AS service_name, p.name AS provider_name
               FROM appointments a JOIN services s ON s.id = a.service_id
               JOIN providers p ON p.id = a.provider_id
               WHERE a.user_id = ?
               ORDER BY a.appointment_date DESC, a.appointment_time DESC""",
            (session["user_id"],),
        ).fetchall()
        return render_template("my_appointments.html", appointments=appointments)

    @app.post("/appointments/<int:appointment_id>/cancel")
    @login_required
    def cancel_appointment(appointment_id):
        result = get_db().execute(
            """UPDATE appointments SET status = 'cancelled'
               WHERE id = ? AND user_id = ? AND status IN ('pending', 'approved')
                 AND appointment_date >= ?""",
            (appointment_id, session["user_id"], date.today().isoformat()),
        )
        flash("Appointment cancelled." if result.rowcount else
              "This appointment cannot be cancelled.", "success" if result.rowcount else "warning")
        return redirect(url_for("my_appointments"))

    @app.route("/profile", methods=("GET", "POST"))
    @login_required
    def profile():
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            new_password = request.form.get("new_password", "")
            try:
                if not name or len(name) > 100 or "@" not in email or len(email) > 254 or len(phone) > 30:
                    raise ValueError("Enter a valid name, email, and phone number.")
                if new_password and len(new_password) < 8:
                    raise ValueError("A new password must have at least 8 characters.")
                if new_password:
                    db.execute(
                        "UPDATE users SET name=?, email=?, phone=?, password_hash=? WHERE id=?",
                        (name, email, phone, generate_password_hash(new_password), user["id"]),
                    )
                else:
                    db.execute(
                        "UPDATE users SET name=?, email=?, phone=? WHERE id=?",
                        (name, email, phone, user["id"]),
                    )
                flash("Your profile has been updated.", "success")
                return redirect(url_for("profile"))
            except ValueError as error:
                flash(str(error), "danger")
            except sqlite3.IntegrityError:
                flash("That email address is already in use.", "danger")
            user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
        return render_template("profile.html", user=user)

    @app.route("/admin/login", methods=("GET", "POST"))
    def admin_login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            admin = get_db().execute("SELECT * FROM admins WHERE email = ?", (email,)).fetchone()
            if admin is None or not check_password_hash(admin["password_hash"], request.form.get("password", "")):
                flash("Email or password is incorrect.", "danger")
            else:
                session.clear()
                session["admin_id"] = admin["id"]
                flash("Administrator sign-in successful.", "success")
                next_url = request.args.get("next") or url_for("admin_dashboard")
                if not next_url.startswith("/") or next_url.startswith("//"):
                    next_url = url_for("admin_dashboard")
                return redirect(next_url)
        return render_template("admin_login.html")

    @app.route("/admin")
    @admin_required
    def admin_dashboard():
        db = get_db()
        stats = db.execute(
            """SELECT
                 (SELECT COUNT(*) FROM users) AS users,
                 COUNT(*) AS appointments,
                 SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending,
                 SUM(CASE WHEN status='approved' THEN 1 ELSE 0 END) AS approved,
                 SUM(CASE WHEN status='cancelled' THEN 1 ELSE 0 END) AS cancelled
               FROM appointments"""
        ).fetchone()
        latest = db.execute(
            """SELECT a.*, u.name AS user_name, s.name AS service_name, p.name AS provider_name
               FROM appointments a JOIN users u ON u.id=a.user_id
               JOIN services s ON s.id=a.service_id JOIN providers p ON p.id=a.provider_id
               ORDER BY a.created_at DESC LIMIT 8"""
        ).fetchall()
        return render_template("admin_dashboard.html", stats=stats, appointments=latest)

    @app.route("/admin/services", methods=("GET", "POST"))
    @admin_required
    def manage_services():
        db = get_db()
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            description = request.form.get("description", "").strip()
            try:
                duration = int(request.form.get("duration_minutes", ""))
                price = float(request.form.get("price", ""))
                if not name or len(name) > 100 or duration < 5 or duration > 480 or price < 0:
                    raise ValueError
                db.execute(
                    "INSERT INTO services (name, description, duration_minutes, price) VALUES (?, ?, ?, ?)",
                    (name, description[:1000], duration, price),
                )
                flash("Service added.", "success")
                return redirect(url_for("manage_services"))
            except (ValueError, TypeError):
                flash("Enter a name, duration from 5 to 480 minutes, and a non-negative price.", "danger")
        service_rows = db.execute("SELECT * FROM services ORDER BY name").fetchall()
        return render_template("manage_services.html", services=service_rows)

    @app.route("/admin/services/<int:service_id>/edit", methods=("GET", "POST"))
    @admin_required
    def edit_service(service_id):
        db = get_db()
        service = db.execute("SELECT * FROM services WHERE id=?", (service_id,)).fetchone()
        if service is None:
            abort(404)
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            description = request.form.get("description", "").strip()
            try:
                duration = int(request.form.get("duration_minutes", ""))
                price = float(request.form.get("price", ""))
                active = 1 if request.form.get("active") else 0
                if not name or len(name) > 100 or not 5 <= duration <= 480 or price < 0:
                    raise ValueError
                db.execute(
                    """UPDATE services SET name=?, description=?, duration_minutes=?, price=?, active=?
                       WHERE id=?""",
                    (name, description[:1000], duration, price, active, service_id),
                )
                flash("Service updated.", "success")
                return redirect(url_for("manage_services"))
            except (ValueError, TypeError):
                flash("Check the service name, duration, and price.", "danger")
        return render_template("edit_service.html", service=service)

    @app.post("/admin/services/<int:service_id>/delete")
    @admin_required
    def delete_service(service_id):
        try:
            result = get_db().execute("DELETE FROM services WHERE id=?", (service_id,))
        except sqlite3.IntegrityError:
            flash("This service is used by existing appointments. Deactivate it instead.", "warning")
        else:
            flash("Service deleted." if result.rowcount else "Service not found.",
                  "success" if result.rowcount else "warning")
        return redirect(url_for("manage_services"))

    @app.route("/admin/providers", methods=("GET", "POST"))
    @admin_required
    def manage_providers():
        db = get_db()
        all_services = db.execute("SELECT id, name FROM services WHERE active=1 ORDER BY name").fetchall()
        active_service_ids = {row["id"] for row in all_services}
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            title = request.form.get("title", "").strip()
            bio = request.form.get("bio", "").strip()
            service_ids = request.form.getlist("service_ids", type=int)
            if not name or len(name) > 100 or not service_ids:
                flash("Enter a provider name and select at least one service.", "danger")
            elif not set(service_ids).issubset(active_service_ids):
                flash("Choose only listed active services.", "danger")
            else:
                cursor = db.execute(
                    "INSERT INTO providers (name, title, bio) VALUES (?, ?, ?)",
                    (name, title[:100], bio[:1000]),
                )
                db.executemany(
                    "INSERT OR IGNORE INTO provider_services (provider_id, service_id) VALUES (?, ?)",
                    [(cursor.lastrowid, sid) for sid in service_ids],
                )
                flash("Provider added. Add working hours below to make booking slots available.", "success")
                return redirect(url_for("manage_providers"))
        providers = db.execute(
            """SELECT p.*, GROUP_CONCAT(s.name, ', ') AS service_names
               FROM providers p LEFT JOIN provider_services ps ON ps.provider_id=p.id
               LEFT JOIN services s ON s.id=ps.service_id
               GROUP BY p.id ORDER BY p.name"""
        ).fetchall()
        schedule = db.execute(
            """SELECT pa.*, p.name AS provider_name FROM provider_availability pa
               JOIN providers p ON p.id=pa.provider_id
               ORDER BY p.name, pa.day_of_week, pa.start_time"""
        ).fetchall()
        return render_template(
            "manage_providers.html", providers=providers, services=all_services,
            schedule=schedule, weekday_names=["Monday", "Tuesday", "Wednesday", "Thursday",
                                              "Friday", "Saturday", "Sunday"],
        )

    @app.route("/admin/providers/<int:provider_id>/edit", methods=("GET", "POST"))
    @admin_required
    def edit_provider(provider_id):
        db = get_db()
        provider = db.execute("SELECT * FROM providers WHERE id=?", (provider_id,)).fetchone()
        if provider is None:
            abort(404)
        services_rows = db.execute("SELECT id, name FROM services ORDER BY name").fetchall()
        service_ids_available = {row["id"] for row in services_rows}
        selected = {row["service_id"] for row in db.execute(
            "SELECT service_id FROM provider_services WHERE provider_id=?", (provider_id,)
        ).fetchall()}
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            service_ids = request.form.getlist("service_ids", type=int)
            if not name or len(name) > 100 or not service_ids:
                flash("Enter a provider name and select at least one service.", "danger")
            elif not set(service_ids).issubset(service_ids_available):
                flash("Choose only listed services.", "danger")
            else:
                db.execute(
                    "UPDATE providers SET name=?, title=?, bio=?, active=? WHERE id=?",
                    (name, request.form.get("title", "").strip()[:100],
                     request.form.get("bio", "").strip()[:1000],
                     1 if request.form.get("active") else 0, provider_id),
                )
                db.execute("DELETE FROM provider_services WHERE provider_id=?", (provider_id,))
                db.executemany(
                    "INSERT INTO provider_services (provider_id, service_id) VALUES (?, ?)",
                    [(provider_id, sid) for sid in service_ids],
                )
                flash("Provider updated.", "success")
                return redirect(url_for("manage_providers"))
        return render_template(
            "edit_provider.html", provider=provider, services=services_rows, selected=selected
        )

    @app.post("/admin/providers/<int:provider_id>/delete")
    @admin_required
    def delete_provider(provider_id):
        try:
            result = get_db().execute("DELETE FROM providers WHERE id=?", (provider_id,))
        except sqlite3.IntegrityError:
            flash("This provider has appointment history. Deactivate them instead.", "warning")
        else:
            flash("Provider deleted." if result.rowcount else "Provider not found.",
                  "success" if result.rowcount else "warning")
        return redirect(url_for("manage_providers"))

    @app.post("/admin/providers/<int:provider_id>/availability")
    @admin_required
    def add_availability(provider_id):
        db = get_db()
        if db.execute("SELECT 1 FROM providers WHERE id=?", (provider_id,)).fetchone() is None:
            abort(404)
        try:
            weekday = int(request.form.get("day_of_week", ""))
            start = time.fromisoformat(request.form.get("start_time", ""))
            end = time.fromisoformat(request.form.get("end_time", ""))
            slot_minutes = int(request.form.get("slot_minutes", ""))
            if not 0 <= weekday <= 6 or start >= end or not 5 <= slot_minutes <= 480:
                raise ValueError
            db.execute(
                """INSERT INTO provider_availability
                   (provider_id, day_of_week, start_time, end_time, slot_minutes)
                   VALUES (?, ?, ?, ?, ?)""",
                (provider_id, weekday, start.strftime("%H:%M"), end.strftime("%H:%M"), slot_minutes),
            )
            flash("Availability added.", "success")
        except sqlite3.IntegrityError:
            flash("That exact availability window already exists.", "warning")
        except (ValueError, TypeError):
            flash("Enter valid working hours and a slot length from 5 to 480 minutes.", "danger")
        return redirect(url_for("manage_providers"))

    @app.post("/admin/availability/<int:availability_id>/delete")
    @admin_required
    def delete_availability(availability_id):
        result = get_db().execute("DELETE FROM provider_availability WHERE id=?", (availability_id,))
        flash("Working hours removed." if result.rowcount else "Schedule entry not found.",
              "success" if result.rowcount else "warning")
        return redirect(url_for("manage_providers"))

    @app.route("/admin/appointments")
    @admin_required
    def manage_appointments():
        status_filter = request.args.get("status", "")
        allowed_statuses = {"pending", "approved", "cancelled", "rejected", "completed", "expired"}
        query = """SELECT a.*, u.name AS user_name, u.email AS user_email,
                          s.name AS service_name, p.name AS provider_name
                   FROM appointments a JOIN users u ON u.id=a.user_id
                   JOIN services s ON s.id=a.service_id JOIN providers p ON p.id=a.provider_id"""
        params = []
        if status_filter in allowed_statuses:
            query += " WHERE a.status=?"
            params.append(status_filter)
        query += " ORDER BY a.appointment_date DESC, a.appointment_time DESC"
        rows = get_db().execute(query, params).fetchall()
        return render_template("manage_appointments.html", appointments=rows, status_filter=status_filter)

    @app.post("/admin/appointments/<int:appointment_id>/status")
    @admin_required
    def update_appointment_status(appointment_id):
        status = request.form.get("status", "")
        if status not in {"approved", "rejected", "cancelled"}:
            abort(400)
        try:
            cursor = get_db().execute(
                """UPDATE appointments SET status=? WHERE id=? AND status='pending'""",
                (status, appointment_id),
            )
        except sqlite3.IntegrityError:
            flash("That slot is already occupied; this appointment could not be approved.", "danger")
            return redirect(url_for("manage_appointments"))
        flash("Appointment " + status + "." if cursor.rowcount else
              "Only pending appointments can be updated.", "success" if cursor.rowcount else "warning")
        return redirect(url_for("manage_appointments"))

    @app.route("/admin/reports.csv")
    @admin_required
    def appointment_report():
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Appointment ID", "Customer", "Email", "Service", "Provider",
                         "Date", "Time", "Status", "Notes"])
        rows = get_db().execute(
            """SELECT a.id, u.name, u.email, s.name, p.name, a.appointment_date,
                      a.appointment_time, a.status, a.notes
               FROM appointments a JOIN users u ON u.id=a.user_id
               JOIN services s ON s.id=a.service_id JOIN providers p ON p.id=a.provider_id
               ORDER BY a.appointment_date, a.appointment_time"""
        ).fetchall()
        writer.writerows([tuple(row) for row in rows])
        response = make_response(output.getvalue())
        response.headers["Content-Type"] = "text/csv; charset=utf-8"
        response.headers["Content-Disposition"] = "attachment; filename=appointment-report.csv"
        return response

    @app.cli.command("init-db")
    def init_db_command():
        """Initialize the SQLite database and starter service catalog."""
        init_db()
        click.echo("Database initialized.")

    @app.cli.command("create-admin")
    def create_admin_command():
        """Create an administrator interactively without a default password."""
        name = click.prompt("Administrator name").strip()
        email = click.prompt("Administrator email").strip().lower()
        password = click.prompt("Password (minimum 12 characters)", hide_input=True,
                                confirmation_prompt=True)
        if not name or "@" not in email or len(password) < 12:
            raise click.ClickException("Provide a name, valid email, and password of at least 12 characters.")
        try:
            get_db().execute(
                "INSERT INTO admins (name, email, password_hash) VALUES (?, ?, ?)",
                (name, email, generate_password_hash(password)),
            )
        except sqlite3.IntegrityError as error:
            raise click.ClickException("An administrator with that email already exists.") from error
        click.echo("Administrator account created.")

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
