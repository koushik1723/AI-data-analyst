"""Create (or reset the password of) an API user.

Run from backend/:  python create_user.py <username> [role]
The password is asked for interactively so it never lands in your shell history.
"""
import getpass
import sys

from sqlalchemy import text

from app.db import auth_engine
from app.security import hash_password


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("Usage: python create_user.py <username> [role]")
    username, role = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "analyst")
    password = getpass.getpass("Password: ")
    if len(password) < 8:
        sys.exit("Password must be at least 8 characters")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match")

    with auth_engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO auth.users (username, password_hash, role)
                    VALUES (:u, :h, :r)
                    ON CONFLICT (username) DO UPDATE
                    SET password_hash = EXCLUDED.password_hash, role = EXCLUDED.role"""),
            {"u": username, "h": hash_password(password), "r": role},
        )
    print(f"User '{username}' saved with role '{role}'.")


if __name__ == "__main__":
    main()
