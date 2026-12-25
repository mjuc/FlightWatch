"""Proton app-version workaround.

protonmail-api-client 2.4.3 ships hardcoded web client versions
(PM_APP_VERSION_ACCOUNT = 'web-account@5.0.255.0') that Proton now rejects
with {"Code":5003,"Error":"This web page is out of date..."} on the very first
anonymous session request. The library then tries auth["TokenType"] on that
error payload and dies with KeyError: 'TokenType'.

Patch the constants right after import, before any request is made.
Note: client.py does `from .constants import PM_APP_VERSION_ACCOUNT`, so the
names bound in protonmail.client must be patched as well.
"""

APP_VERSION_ACCOUNT = "web-account@5.0.423.0"
APP_VERSION_MAIL = "web-mail@5.0.134.7"


def patch_versions():
    try:
        from protonmail import client, constants
        constants.PM_APP_VERSION_ACCOUNT = APP_VERSION_ACCOUNT
        constants.PM_APP_VERSION_MAIL = APP_VERSION_MAIL
        client.PM_APP_VERSION_ACCOUNT = APP_VERSION_ACCOUNT
        client.PM_APP_VERSION_MAIL = APP_VERSION_MAIL
        # DEFAULT_HEADERS is a dict built at import time; keep it in sync
        constants.DEFAULT_HEADERS["x-pm-appversion"] = APP_VERSION_ACCOUNT
    except Exception as exc:            # library layout changed — ignore
        print(f"[proton] could not patch app versions: {exc!r}")
