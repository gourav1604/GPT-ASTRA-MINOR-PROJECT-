"""Create private login credentials once, without overwriting local settings."""
import os
from pathlib import Path
import re
import secrets

ROOT = Path(__file__).resolve().parents[1]


def setup():
    path = ROOT / ".env"
    if not path.exists():
        body = (ROOT / ".env.example").read_text(encoding="utf-8")
        for key in ("ADMIN_PASSWORD", "USER_PASSWORD", "JWT_SECRET_KEY"):
            value = secrets.token_urlsafe(48 if key == "JWT_SECRET_KEY" else 15)
            body = re.sub(rf"^{key}=.*$", f'{key}="{value}"', body, flags=re.MULTILINE)
        with open(path, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
            out.write(body)
        print("Created unique local admin and viewer logins.")
    print(f"Find ADMIN_USERNAME and ADMIN_PASSWORD in {path}")
    print("Keep this file private.")


if __name__ == "__main__":
    setup()
