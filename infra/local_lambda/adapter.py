"""A stand-in for a Lambda Function URL, in front of AWS's Lambda image.

It runs inside the function's container: each HTTP request becomes a Function URL
event (payload version 2.0) for the Lambda runtime on port 8080, and the reply
becomes an HTTP response. With FUNCTION_AUTH=AWS_IAM it refuses requests without
a valid Signature Version 4 from ADAPTER_ACCESS_KEY.
"""

import base64
import hmac
import json
import os
import re
import threading
import time
import urllib.request
import uuid
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, NamedTuple
from urllib.parse import parse_qsl

from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

RUNTIME = "http://127.0.0.1:8080/2015-03-31/functions/function/invocations"
PORT = 9000
SIGNATURE_AGE = 300
AUTHORIZATION = re.compile(
    r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/([^/]+)/aws4_request,"
    r" ?SignedHeaders=([^,]+), ?Signature=([0-9a-f]+)"
)
FORBIDDEN = (403, [("Content-Type", "application/json")], b'{"Message":"Forbidden"}')
FAILED = (
    502,
    [("Content-Type", "application/json")],
    b'{"Message":"Internal Server Error"}',
)
ONE_AT_A_TIME = threading.Lock()


def to_event(
    method: str, target: str, headers: list[tuple[str, str]], body: bytes
) -> dict[str, Any]:
    """Build the event a Function URL sends for one request."""
    path, _, query = target.partition("?")
    joined: dict[str, str] = {}
    cookies: list[str] = []
    for name, value in headers:
        if name.lower() == "cookie":
            cookies += [part.strip() for part in value.split(";") if part.strip()]
        else:
            key = name.lower()
            joined[key] = f"{joined[key]},{value}" if key in joined else value
    now = time.time()
    event: dict[str, Any] = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": query,
        "headers": joined,
        "requestContext": {
            "accountId": "anonymous",
            "apiId": "local",
            "domainName": joined.get("host", "127.0.0.1"),
            "domainPrefix": "local",
            "http": {
                "method": method,
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
                "userAgent": joined.get("user-agent", ""),
            },
            "requestId": str(uuid.uuid4()),
            "routeKey": "$default",
            "stage": "$default",
            "time": datetime.fromtimestamp(now, UTC).strftime(
                "%d/%b/%Y:%H:%M:%S +0000"
            ),
            "timeEpoch": int(now * 1000),
        },
        "isBase64Encoded": bool(body),
    }
    if cookies:
        event["cookies"] = cookies
    if query:
        event["queryStringParameters"] = dict(parse_qsl(query, keep_blank_values=True))
    if body:
        event["body"] = base64.b64encode(body).decode()
    return event


def from_result(result: Any) -> tuple[int, list[tuple[str, str]], bytes]:
    """Turn the function's result into a response, as a Function URL does."""
    if isinstance(result, dict) and {"errorMessage", "errorType"} <= result.keys():
        return FAILED
    if not (isinstance(result, dict) and "statusCode" in result):
        return 200, [("Content-Type", "application/json")], json.dumps(result).encode()
    headers = [
        (name, str(value)) for name, value in (result.get("headers") or {}).items()
    ]
    headers += [("Set-Cookie", cookie) for cookie in result.get("cookies") or []]
    body = result.get("body") or ""
    data = base64.b64decode(body) if result.get("isBase64Encoded") else body.encode()
    return int(result["statusCode"]), headers, data


class Incoming(NamedTuple):
    method: str
    url: str
    headers: dict[str, str]
    body: bytes


def signature_ok(incoming: Incoming, credentials: Credentials, now: datetime) -> bool:
    """Check a request's Signature Version 4 against the allowed credentials."""
    method, url, headers, body = incoming
    match = AUTHORIZATION.fullmatch(headers.get("authorization", ""))
    if match is None:
        return False
    key, day, region, service, signed, signature = match.groups()
    stamp = headers.get("x-amz-date", "")
    if (
        key != credentials.access_key
        or service != "lambda"
        or not stamp.startswith(day)
    ):
        return False
    try:
        when = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return False
    if abs((now - when).total_seconds()) > SIGNATURE_AGE:
        return False
    names = signed.split(";")
    if any(name not in headers for name in names):
        return False
    request = AWSRequest(
        method=method, url=url, data=body, headers={n: headers[n] for n in names}
    )
    request.context["timestamp"] = stamp
    signer = SigV4Auth(credentials, service, region)
    canonical = signer.canonical_request(request)
    expected = signer.signature(signer.string_to_sign(request, canonical), request)
    return hmac.compare_digest(expected, signature)


def invoke(event: dict[str, Any]) -> Any:
    """Invoke the function in this container, one request at a time like one copy."""
    request = urllib.request.Request(  # noqa: S310
        RUNTIME, data=json.dumps(event).encode(), method="POST"
    )
    with ONE_AT_A_TIME, urllib.request.urlopen(request, timeout=900) as response:  # noqa: S310
        return json.loads(response.read() or b"null")


class FunctionUrl(BaseHTTPRequestHandler):
    """Answers every method on every path, as a Function URL does."""

    def handle_any(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        pairs = list(self.headers.items())
        if os.environ.get("FUNCTION_AUTH") == "AWS_IAM":
            credentials = Credentials(
                os.environ["ADAPTER_ACCESS_KEY"],
                os.environ["ADAPTER_SECRET_KEY"],
            )
            url = f"http://{self.headers.get('Host')}{self.path}"
            lowered = {name.lower(): value for name, value in pairs}
            incoming = Incoming(self.command, url, lowered, body)
            if not signature_ok(incoming, credentials, datetime.now(UTC)):
                self.reply(*FORBIDDEN)
                return
        try:
            result = invoke(to_event(self.command, self.path, pairs, body))
        except OSError:
            self.reply(*FAILED)
            return
        self.reply(*from_result(result))

    def reply(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
        self.send_response(status)
        for name, value in headers:
            if name.lower() not in {
                "content-length",
                "connection",
                "transfer-encoding",
            }:
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_any


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), FunctionUrl).serve_forever()  # noqa: S104
