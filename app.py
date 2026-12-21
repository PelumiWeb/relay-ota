"""Relay: a self-hosted over-the-air update server for Expo and React Native apps.

AI use (required by the CS50 final project rules):
- The project spec and plan were drafted with Claude (Anthropic).
- The first version of the code in this repository (every .py file, the templates,
  the stylesheet, the tests and the README) was written with Claude Code (Claude
  Opus 5.5), working from that spec, in December 2026.
"""

import os
import re
import secrets
import sqlite3

from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import releases
import snippets
from api import api
from database import transaction
from helpers import apology, close_db, env_flag, get_db, hash_api_key, load_secret_key, login_required, public_url
from storage import UploadError

app = Flask(__name__)

# Everything Relay writes (database, uploaded files, generated secret key) goes here by default.
DATA_DIR = os.environ.get("RELAY_DATA_DIR") or app.root_path

app.config.update(
    DATABASE=os.environ.get("RELAY_DATABASE") or os.path.join(DATA_DIR, "relay.db"),
    STORAGE_DIR=os.environ.get("RELAY_STORAGE") or os.path.join(DATA_DIR, "storage"),
    PUBLIC_URL=os.environ.get("RELAY_PUBLIC_URL"),
    MAX_CONTENT_LENGTH=int(os.environ.get("RELAY_MAX_UPLOAD_MB") or 50) * 1024 * 1024,
    SECRET_KEY=os.environ.get("SECRET_KEY") or load_secret_key(DATA_DIR),
    OPEN_SIGNUPS=env_flag("RELAY_OPEN_SIGNUPS"),
    SESSION_COOKIE_SAMESITE="Lax",
)

# Trust X-Forwarded-* so manifests use the public https address behind a tunnel or host.
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

app.register_blueprint(api)
app.teardown_appcontext(close_db)

NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_NAME = 40
DEFAULT_CHANNELS = ("production", "staging")
MIN_PASSWORD = 8


@app.template_filter("when")
def when(timestamp):
    return f"{timestamp[:10]} {timestamp[11:19]} UTC" if timestamp else ""


@app.errorhandler(RequestEntityTooLarge)
def too_large(error):
    limit = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
    message = f"That upload is too large. The limit is {limit} MB."
    if request.path.startswith("/api/"):
        return {"error": message}, 413
    return apology(message, 413)


@app.errorhandler(404)
def not_found(error):
    if request.path.startswith("/api/"):
        return {"error": "Not found."}, 404
    return apology("Not found.", 404)


def signups_open():
    """Anyone can register while the server has no accounts; after that only if RELAY_OPEN_SIGNUPS is set."""
    if app.config["OPEN_SIGNUPS"]:
        return True
    return get_db().execute("SELECT 1 FROM users LIMIT 1").fetchone() is None


@app.context_processor
def template_helpers():
    return {"signups_open": signups_open}


@app.get("/healthz")
def healthz():
    get_db().execute("SELECT 1")
    return {"status": "ok"}


@app.route("/register", methods=["GET", "POST"])
def register():
    if not signups_open():
        return apology("Registration is closed on this server. Ask its admin for an account.", 403)
    if request.method == "GET":
        return render_template("register.html")

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if not username:
        return apology("Choose a username.")
    if len(password) < MIN_PASSWORD:
        return apology(f"Use a password of at least {MIN_PASSWORD} characters.")
    if password != request.form.get("confirmation"):
        return apology("The passwords don't match.")

    try:
        cursor = get_db().execute(
            "INSERT INTO users (username, hash) VALUES (?, ?)",
            (username, generate_password_hash(password)),
        )
    except sqlite3.IntegrityError:
        return apology("That username is taken.")

    session.clear()
    session["user_id"] = cursor.lastrowid
    return redirect("/")


@app.route("/login", methods=["GET", "POST"])
def login():
    session.clear()
    if request.method == "GET":
        return render_template("login.html")

    user = get_db().execute(
        "SELECT * FROM users WHERE username = ?", (request.form.get("username", "").strip(),)
    ).fetchone()
    if user is None or not check_password_hash(user["hash"], request.form.get("password", "")):
        return apology("Wrong username or password.", 403)

    session["user_id"] = user["id"]
    return redirect("/")


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


@app.route("/")
@login_required
def index():
    apps = get_db().execute(
        """
        SELECT apps.name, apps.slug,
               COUNT(DISTINCT updates.group_id) AS releases,
               MAX(updates.created_at) AS last_release
        FROM apps
        LEFT JOIN channels ON channels.app_id = apps.id
        LEFT JOIN updates ON updates.channel_id = channels.id
        WHERE apps.user_id = ?
        GROUP BY apps.id
        ORDER BY apps.name
        """,
        (session["user_id"],),
    ).fetchall()
    return render_template("apps.html", apps=apps)


@app.route("/apps/new", methods=["GET", "POST"])
@login_required
def new_app():
    if request.method == "GET":
        return render_template("new_app.html")

    name = request.form.get("name", "").strip()
    slug = request.form.get("slug", "").strip().lower() or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not name:
        return apology("Give the app a name.")
    if not NAME_PATTERN.fullmatch(slug) or len(slug) > MAX_NAME:
        return apology(f"Slugs use lowercase letters, digits and single dashes, up to {MAX_NAME} characters.")

    db = get_db()
    try:
        with transaction(db):
            cursor = db.execute(
                "INSERT INTO apps (user_id, name, slug) VALUES (?, ?, ?)", (session["user_id"], name, slug)
            )
            db.executemany(
                "INSERT INTO channels (app_id, name) VALUES (?, ?)",
                [(cursor.lastrowid, channel) for channel in DEFAULT_CHANNELS],
            )
    except sqlite3.IntegrityError:
        return apology(f"The slug {slug!r} is taken. Pick another.")

    return redirect(url_for("show_app", slug=slug))


def owned_app(slug):
    """The logged-in user's app with this slug, or a 404."""
    app_row = get_db().execute(
        "SELECT * FROM apps WHERE slug = ? AND user_id = ?", (slug, session["user_id"])
    ).fetchone()
    if app_row is None:
        abort(404)
    return app_row


@app.route("/apps/<slug>")
@login_required
def show_app(slug):
    return render_app_page(owned_app(slug))


def render_app_page(app_row, new_key=None):
    db = get_db()
    channels = db.execute("SELECT * FROM channels WHERE app_id = ? ORDER BY id", (app_row["id"],)).fetchall()
    manifest_url = public_url("api.manifest", slug=app_row["slug"])
    return render_template(
        "app.html",
        app=app_row,
        channels=channels,
        history={channel["id"]: releases.release_history(db, channel["id"]) for channel in channels},
        manifest_url=manifest_url,
        setup=snippets.client_setup(manifest_url),
        server_url=public_url("index").rstrip("/"),
        upload_url=public_url("api.upload"),
        new_key=new_key,
    )


@app.route("/apps/<slug>/upload", methods=["GET", "POST"])
@login_required
def upload(slug):
    app_row = owned_app(slug)
    db = get_db()
    channels = db.execute("SELECT name FROM channels WHERE app_id = ? ORDER BY id", (app_row["id"],)).fetchall()
    if request.method == "GET":
        return render_template("upload.html", app=app_row, channels=channels, form={})

    upload_file = request.files.get("file")
    try:
        releases.publish_upload(
            db,
            app.config["STORAGE_DIR"],
            app_row["id"],
            request.form.get("channel", ""),
            request.form.get("runtime_version"),
            request.form.get("message"),
            upload_file.stream if upload_file and upload_file.filename else None,
        )
    except UploadError as error:
        return render_template(
            "upload.html", app=app_row, channels=channels, form=request.form, error=str(error)
        ), 400

    flash(f"Published to {request.form['channel']}. Apps download it on their next launch.")
    return redirect(url_for("show_app", slug=slug))


@app.post("/apps/<slug>/rollback/<update_id>")
@login_required
def rollback(slug, update_id):
    app_row = owned_app(slug)
    if releases.republish(get_db(), app_row["id"], update_id) is None:
        abort(404)
    flash("Rolled back: that release was republished as the newest update.")
    return redirect(url_for("show_app", slug=slug))


@app.post("/apps/<slug>/channels")
@login_required
def add_channel(slug):
    app_row = owned_app(slug)
    name = request.form.get("name", "").strip().lower()
    if not NAME_PATTERN.fullmatch(name) or len(name) > MAX_NAME:
        return apology(f"Channel names use lowercase letters, digits and single dashes, up to {MAX_NAME} characters.")
    try:
        get_db().execute("INSERT INTO channels (app_id, name) VALUES (?, ?)", (app_row["id"], name))
    except sqlite3.IntegrityError:
        return apology(f"This app already has a {name} channel.")
    return redirect(url_for("show_app", slug=slug))


@app.post("/apps/<slug>/channels/<name>/pause")
@login_required
def toggle_pause(slug, name):
    app_row = owned_app(slug)
    cursor = get_db().execute(
        "UPDATE channels SET paused = 1 - paused WHERE app_id = ? AND name = ?", (app_row["id"], name)
    )
    if cursor.rowcount == 0:
        abort(404)
    return redirect(url_for("show_app", slug=slug))


@app.post("/apps/<slug>/key")
@login_required
def new_api_key(slug):
    app_row = owned_app(slug)
    key = "relay_" + secrets.token_urlsafe(32)
    get_db().execute("UPDATE apps SET api_key_hash = ? WHERE id = ?", (hash_api_key(key), app_row["id"]))
    return render_app_page(owned_app(slug), new_key=key)
