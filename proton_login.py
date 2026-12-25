"""One-off helper: establish a Proton Mail session and save it.

Run inside the worker container (needs a TTY for the 2FA/captcha prompt):
    docker compose exec worker python proton_login.py

If the server IP is flagged by Proton (CAPTCHA / "unusual activity"), run it
once from your desktop instead and copy the session file over:

    .venv/bin/pip install protonmail-api-client
    .venv/bin/python proton_login.py
    scp data/proton_session.pickle user@debian-server:~/docker_images/FlightWatch/data/

Manual CAPTCHA mode (paste the token from your browser):
    python proton_login.py --manual

The session file is account-bound and library-version-bound; after it exists,
notifier.py reuses it and no further logins happen.
"""

import os
import sys

from protonmail import ProtonMail
from protonmail.models import CaptchaConfig

from proton_versions import patch_versions

SESSION = os.environ.get("PROTON_SESSION_PATH", "data/proton_session.pickle")


def load_dotenv(path=".env"):
    """Tiny .env loader (no dependency) — .env may contain quotes/specials that
    break `source .env` in bash. Existing env vars win."""
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key, val = key.strip(), val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                os.environ.setdefault(key, val)
    except FileNotFoundError:
        pass


def main():
    patch_versions()
    load_dotenv()
    kwargs = {}
    if "--manual" in sys.argv:
        kwargs["captcha_config"] = CaptchaConfig(type=CaptchaConfig.CaptchaType.MANUAL)
        print("manual CAPTCHA mode: solve it in your browser when prompted")

    email = ProtonMail()
    email.login(os.environ["PROTON_USERNAME"], os.environ["PROTON_PASSWORD"], **kwargs)

    os.makedirs(os.path.dirname(SESSION), exist_ok=True)
    email.save_session(SESSION)
    print(f"session saved to {SESSION}")


if __name__ == "__main__":
    main()
