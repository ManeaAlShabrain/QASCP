"""Disposable stdlib HTTPS fetch process; caller enforces a total kill deadline.

No tokens, database credentials or operator secrets enter this process.
"""

import json
import ssl
import sys
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .config import https_origin, strict_json


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Redirect denied")


def fetch_keys(issuer, ca):
    origin = https_origin(issuer)
    opener = build_opener(ProxyHandler({}), NoRedirect(),
                          HTTPSHandler(context=ssl.create_default_context(cafile=ca)))

    def document(url):
        if https_origin(url) != origin:
            raise ValueError("Issuer origin mismatch")
        try:
            with opener.open(Request(url, headers={"Accept": "application/json"}), timeout=3) as response:
                body = response.read(262145)
                if response.status != 200 or len(body) > 262144:
                    raise ValueError("Identity response rejected")
        except HTTPError as exc:
            exc.close()
            raise ValueError("Identity HTTP failure") from None
        value = strict_json(body)
        if not isinstance(value, dict):
            raise ValueError("Identity document rejected")
        return value

    discovery = document(issuer + "/.well-known/openid-configuration")
    if discovery.get("issuer") != issuer:
        raise ValueError("Issuer mismatch")
    return document(discovery["jwks_uri"])


def main():
    try:
        if len(sys.argv) != 3:
            raise ValueError("Invalid fetch arguments")
        result = fetch_keys(sys.argv[1], sys.argv[2] or None)
        print(json.dumps(result))
    except Exception:
        raise SystemExit("Identity fetch failed") from None


if __name__ == "__main__":
    main()
