"""A small client for Railway's file storage (a "bucket"): put, get, delete and list.

It speaks the S3 API and signs every request the way AWS describes in "Signature Version 4", using only the
standard library. On Railway the settings are references such as ${{backups.ACCESS_KEY_ID}}, so nobody has to
copy a key by hand.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

TRIES = 3


class BucketError(Exception):
    """The bucket refused a request or could not be reached. The text never holds a key or the bucket's answer."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A signed request belongs to one address; never repeat it somewhere else."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def signed_headers(
    method: str,
    url: str,
    *,
    key_id: str,
    secret: str,
    region: str,
    body: bytes = b"",
    headers: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    """The headers that sign one request. The query in `url` must be escaped and sorted already."""
    moment = f"{now or datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    scope = (moment[:8], region, "s3", "aws4_request")
    digest = hashlib.sha256(body).hexdigest()
    send = {**(headers or {}), "x-amz-content-sha256": digest, "x-amz-date": moment}
    parts = urlsplit(url)
    lines = sorted((name.lower(), value.strip()) for name, value in {**send, "host": parts.netloc}.items())
    names = ";".join(name for name, _ in lines)
    canonical = "\n".join(
        [
            method,
            parts.path or "/",
            parts.query,
            *(f"{name}:{value}" for name, value in lines),
            "",
            names,
            digest,
        ]
    )
    text = "\n".join(
        ["AWS4-HMAC-SHA256", moment, "/".join(scope), hashlib.sha256(canonical.encode()).hexdigest()]
    )
    key = f"AWS4{secret}".encode()
    for part in scope:
        key = _hmac(key, part)
    send["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={'/'.join((key_id, *scope))},"
        f"SignedHeaders={names},Signature={_hmac(key, text).hex()}"
    )
    return send


def _tag(xml: str, name: str) -> str:
    found = re.search(rf"<{name}>([^<]*)</{name}>", xml)
    return html.unescape(found.group(1)) if found else ""


@dataclass(frozen=True)
class Bucket:
    endpoint: str
    name: str
    key_id: str
    secret: str = field(repr=False)
    region: str = "auto"
    wait: Callable[[float], None] = field(default=time.sleep, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Bucket | None:
        """The bucket from the service's BACKUP_* variables, or None when they are not all set."""
        source = os.environ if env is None else env

        def value(name: str) -> str:
            return str(source.get(f"BACKUP_{name}") or "").strip()

        endpoint, name = value("ENDPOINT").rstrip("/"), value("BUCKET")
        key_id, secret = value("ACCESS_KEY_ID"), value("SECRET_ACCESS_KEY")
        if not (re.match(r"https?://[^/]+$", endpoint) and name and key_id and secret):
            return None
        return cls(endpoint, name, key_id, secret, value("REGION") or "auto")

    def _call(
        self,
        method: str,
        key: str = "",
        *,
        query: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 60,
    ) -> bytes:
        # Railway's buckets are addressed by name: https://<bucket>.<endpoint>/<file>
        scheme, host = self.endpoint.split("://")
        url = f"{scheme}://{self.name}.{host}/{quote(key, safe='/')}"
        if query:
            url += "?" + "&".join(
                f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in sorted(query.items())
            )
        extra = {"Content-Type": "application/octet-stream"} if body is not None else {}
        for attempt in range(1, TRIES + 1):
            request = urllib.request.Request(
                url,
                data=body,
                method=method,
                headers=signed_headers(
                    method,
                    url,
                    key_id=self.key_id,
                    secret=self.secret,
                    region=self.region,
                    body=body or b"",
                    headers=extra,
                ),
            )
            try:
                with _opener.open(request, timeout=timeout) as answer:
                    return answer.read()
            except urllib.error.HTTPError as error:
                with error:
                    code = _tag(error.read(10_000).decode("utf-8", "replace"), "Code")
                problem = f"the bucket answered {error.code}{f' ({code})' if code else ''} to {method} /{key}"
                again = error.code >= 500 or error.code == 429
            except OSError as error:  # refused, timed out, no such host
                problem = f"the bucket could not be reached: {getattr(error, 'reason', None) or error}"
                again = True
            if not again or attempt == TRIES:
                raise BucketError(problem)
            self.wait(4.0 ** (attempt - 1))
        raise AssertionError("unreachable")

    def put(self, key: str, body: bytes) -> None:
        self._call("PUT", key, body=body, timeout=120)

    def get(self, key: str) -> bytes:
        return self._call("GET", key, timeout=120)

    def delete(self, key: str) -> None:
        self._call("DELETE", key)

    def keys(self, prefix: str) -> list[str]:
        """The names of all files that start with `prefix`."""
        found: list[str] = []
        query = {"list-type": "2", "prefix": prefix}
        while True:
            xml = self._call("GET", query=query, timeout=10).decode()
            found += [html.unescape(key) for key in re.findall(r"<Key>([^<]*)</Key>", xml)]
            following = _tag(xml, "NextContinuationToken")
            if _tag(xml, "IsTruncated") != "true" or not following:
                return found
            query["continuation-token"] = following
