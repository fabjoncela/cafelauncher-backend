"""Dedicated private Profile Admin listener; never starts Home control services."""
from http.server import HTTPServer
import json
import os
from pathlib import Path
import sys

# The reviewed deployment installs both files in one root-owned directory.
# Isolated Python excludes the script directory; add only this exact sibling root.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dashboard import (
    Handler, ProfileAdmin, PROFILE_ADMIN_LOOPBACK_PORT,
    profile_admin_dedicated_origin, profile_admin_diagnostic,
    profile_admin_stage, render_profile_admin,
)


class DedicatedProfileAdminHandler(Handler):
    """Reuse owner/topology/CSRF/render/IPC code; close every Home action route."""

    def profile_admin_get_fetch_allowed(self, fetch_site):
        if super().profile_admin_get_fetch_allowed(fetch_site):
            return True
        # The original Home Settings link crosses only the private HTTPS port,
        # so browsers classify it as same-site, not same-origin. Permit only a
        # user-activated top-level navigation to the bare list, from that exact
        # configured Home origin; never extend POST or other GET paths.
        admin = getattr(self.server, "profile_admin", None)
        return (admin is not None and self.path == "/admin/profiles"
                and fetch_site == ["same-site"]
                and self.headers.get_all("Sec-Fetch-Mode", []) == ["navigate"]
                and self.headers.get_all("Sec-Fetch-Dest", []) == ["document"]
                and self.headers.get_all("Sec-Fetch-User", []) == ["?1"]
                and self.headers.get_all("Referer", []) == [admin.home_origin + "/"])

    def do_GET(self):
        if self.path == "/admin/profiles" or self.path.startswith("/admin/profiles?"):
            return self.profile_admin_get()
        if self.path == "/":
            if self.profile_admin_access() is not None:
                return self.redirect("/admin/profiles")
            return
        if self.path == "/healthz":
            admin = self.profile_admin_access()
            if admin is None:
                return
            # Validate the strict actual RPC and list renderer, but return no
            # profile values, credentials, grants or private identifiers.
            try:
                with profile_admin_stage("render"):
                    render_profile_admin(admin)
            except (OSError, ValueError, TypeError, RecursionError) as error:
                return self.send(503, "Profile administration unavailable. Reload later.",
                                 headers=profile_admin_diagnostic(error))
            return self.send(200, json.dumps({"status": "ok"}, separators=(",", ":")), "application/json")
        return self.send(404, "Not found.")

    def do_POST(self):
        if self.path in {"/admin/profiles/save", "/admin/profiles/issue-reset", "/admin/profiles/cancel-reset"}:
            return self.profile_admin_post()
        return self.send(404, "Not found.")


def configured_admin(environ, uid):
    if environ.get("CAFE_PROFILE_ADMIN_DEDICATED_ENABLED") != "1":
        raise ValueError("Dedicated Profile Admin is disabled.")
    # A system-managed nonroot service; no dynamic UID or root shortcut.
    expected_uid = int(environ["CAFE_PROFILE_ADMIN_SERVICE_UID"])
    peer_uid = int(environ["CAFE_PROFILE_ADMIN_PEER_UID"])
    if uid <= 0 or uid != expected_uid or peer_uid <= 0 or peer_uid == uid:
        raise ValueError("Dedicated Profile Admin UID configuration unavailable.")
    home_origin = environ["CAFE_PROFILE_ADMIN_HOME_ORIGIN"]
    origin = profile_admin_dedicated_origin(environ["CAFE_PROFILE_ADMIN_ORIGIN"], home_origin)
    owner = environ["CAFE_PROFILE_ADMIN_OWNER"].strip()
    if not owner or len(owner) > 254:
        raise ValueError("Dedicated Profile Admin owner configuration unavailable.")
    admin = ProfileAdmin(environ["CAFE_PROFILE_ADMIN_PUBLIC_ORIGIN"], peer_uid)
    if admin.public_origin in (origin, home_origin):
        raise ValueError("Public and private origins must differ.")
    admin.home_origin = home_origin
    return owner, origin, admin


def main():
    os.umask(0o077)
    try:
        owner, origin, admin = configured_admin(os.environ, os.geteuid())
    except (KeyError, ValueError, TypeError):
        # No environment content, credential, or arbitrary path is logged.
        raise SystemExit("Dedicated Profile Admin configuration unavailable.") from None
    with HTTPServer(("127.0.0.1", PROFILE_ADMIN_LOOPBACK_PORT), DedicatedProfileAdminHandler) as server:
        server.owner, server.origin, server.profile_admin = owner, origin, admin
        server.serve_forever()


if __name__ == "__main__":
    main()
