"""Keep other websites away from the API.

It has no login and trusts whoever can reach it, which is only this computer. But
any web page open in a browser here can send requests to localhost too. So:

- Requests must be addressed to this computer by name. That stops a site whose own
  name has been pointed at 127.0.0.1 from reading the index.
- Requests that change something must not come from a page on another site.
  Browsers always say where such a request comes from. Tools like curl don't.
"""
import os
from urllib.parse import urlsplit

from flask import jsonify, request

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"} | {
    host.strip().lower() for host in os.environ.get("ALLOWED_HOSTS", "").split(",") if host.strip()
}


def check_request():
    try:
        host = urlsplit(f"//{request.host}").hostname
    except ValueError:
        host = None
    if host not in ALLOWED_HOSTS:
        return jsonify({"error": "This address isn't allowed. Add it to ALLOWED_HOSTS."}), 403

    origin = request.headers.get("Origin")
    if request.method not in ("GET", "HEAD") and origin is not None:
        if origin.partition("://")[2].lower() != request.host.lower():
            return jsonify({"error": "Requests from other websites aren't allowed."}), 403
    return None
