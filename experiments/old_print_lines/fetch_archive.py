"""Consume a one-object private GET URL and verify its local archive."""

import hashlib
from pathlib import Path
import sys
import urllib.request
from urllib.parse import urlsplit


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        raise ValueError("private archive redirected")


def fetch(secret, destination, size, sha256):
    try:
        url = secret.read_text().strip()
    finally:
        secret.unlink(missing_ok=True)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname.endswith(".r2.cloudflarestorage.com"):
        raise ValueError("expected an object-scoped R2 URL")
    digest = hashlib.sha256()
    count = 0
    try:
        opener = urllib.request.build_opener(NoRedirect)
        with opener.open(url, timeout=120) as src, destination.open("xb") as out:
            if int(src.headers["Content-Length"]) != size:
                raise ValueError("private archive size changed")
            while data := src.read(1024 * 1024):
                count += len(data)
                if count > size:
                    raise ValueError("private archive exceeded the declared size")
                digest.update(data)
                out.write(data)
        if count != size or digest.hexdigest() != sha256:
            raise ValueError("private archive SHA-256 changed")
    except Exception as error:
        destination.unlink(missing_ok=True)
        raise SystemExit(f"Private archive could not be staged ({type(error).__name__})") from None


if __name__ == "__main__":
    input_path, output_path, size, sha = sys.argv[1:]
    fetch(Path(input_path), Path(output_path), int(size), sha)
