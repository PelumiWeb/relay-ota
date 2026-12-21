import hashlib
import os
import secrets
import tempfile
from functools import wraps

from flask import current_app, g, redirect, render_template, session, url_for

import database


def env_flag(name):
    """True if the environment variable is set to 1, true, yes or on."""
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def load_secret_key(directory):
    """The secret key kept in directory/.secret_key, created on first use, so logins survive restarts."""
    path = os.path.join(directory, ".secret_key")
    if not os.path.exists(path):
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(dir=directory, prefix=".secret_key-")  # readable by owner only
        try:
            with os.fdopen(fd, "w") as out:
                out.write(secrets.token_hex(32))
            # A hard link never overwrites, so server workers starting together all end up with one key.
            os.link(temp_path, path)
        except FileExistsError:
            pass
        finally:
            os.remove(temp_path)
    with open(path) as file:
        return file.read().strip()


def apology(message, code=400):
    return render_template("apology.html", message=message, code=code), code


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get("user_id") is None:
            return redirect("/login")
        return f(*args, **kwargs)

    return decorated_function


def get_db():
    if "db" not in g:
        g.db = database.connect(current_app.config["DATABASE"])
    return g.db


def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def hash_api_key(key):
    """Plain SHA-256 is enough: keys are 256 random bits, not guessable passwords."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def public_url(endpoint, **values):
    """An absolute URL phones can reach. RELAY_PUBLIC_URL overrides the request's host."""
    base = current_app.config.get("PUBLIC_URL")
    if base:
        return base.rstrip("/") + url_for(endpoint, **values)
    return url_for(endpoint, _external=True, **values)
