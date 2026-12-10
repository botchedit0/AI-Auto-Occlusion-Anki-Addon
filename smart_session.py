"""Official public-client OAuth for a local Anki installation."""
import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import socket
import tempfile
import threading
import time
import uuid
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .smart_credentials import credential_item

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
TOKEN = ISSUER + "/api/accounts/oauth/token"
DIRECT = "chatgpt.tokens.use.direct"
_lock = threading.RLock()


class Cancellation(threading.Event):
    """Interrupt a blocking response read without waiting for another SSE event."""
    def __init__(self):
        super().__init__()
        self._socket = None
        self._guard = threading.Lock()

    def set(self):
        with self._guard:
            super().set()
            if self._socket is not None:
                try:
                    self._socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    @contextmanager
    def reading(self, response):
        with self._guard:
            if self.is_set():
                raise ValueError("Analysis cancelled.")
            self._socket = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
        try:
            yield response
        finally:
            with self._guard:
                self._socket = None


class ProviderError(ValueError):
    def __init__(self, message, *, retry_revocation=False, retry_inference=False):
        super().__init__(message)
        self.retry_revocation = retry_revocation
        self.retry_inference = retry_inference


class ProviderTimeout(ProviderError):
    """The connection or provider reported a timeout."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def http(url, *, data=None, headers=None):
    try:
        handlers = [NoRedirect()]
        if urlsplit(url).hostname == "127.0.0.1":
            handlers.append(ProxyHandler({}))
        return build_opener(*handlers).open(Request(url, data=data, headers=headers or {}), timeout=90)
    except HTTPError as error:
        message = {
            400: "Request rejected. Reconnect if signing in, or check model support.",
            401: "Session expired. Reconnect your account.",
            403: "Access denied. Check the account’s plan permissions.",
            429: "Usage limit reached. Check ChatGPT Settings → Usage before trying again.",
        }.get(error.code, f"Provider returned HTTP {error.code}.")
        temporary_rate_limit = False
        if error.code == 429:
            try:
                details = json.loads(error.read(32_768))
                temporary_rate_limit = details.get("error", {}).get("code") == "rate_limit_exceeded"
            except (ValueError, AttributeError, OSError):
                pass
        error.close()
        if error.code in (408, 504):
            raise ProviderTimeout("The provider request timed out.", retry_revocation=True, retry_inference=True) from None
        if temporary_rate_limit:
            message = "The provider rate limited this request."
        raise ProviderError(message, retry_revocation=error.code >= 500,
                            retry_inference=temporary_rate_limit or error.code >= 500) from None
    except (URLError, TimeoutError) as error:
        if isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError):
            raise ProviderTimeout("The provider request timed out.", retry_revocation=True, retry_inference=True) from None
        raise ProviderError("Could not reach the provider. Check the connection and try again.",
                            retry_revocation=True, retry_inference=True) from None


def json_http(url, **kwargs):
    with http(url, **kwargs) as response:
        return json.loads(response.read(4_000_001))


def form(values):
    return urlencode(values).encode()


def b64url(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def decode(value):
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def powershell(script, data):
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    process = subprocess.run(
        [str(exe), "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference='Stop';" + script],
        input=data, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if process.returncode:
        raise ValueError("Windows could not complete the protected credential operation.")
    return process.stdout.strip()


def protect(data, reading=False):
    if os.name != "nt":
        return data
    method = "Unprotect" if reading else "Protect"
    script = (
        "Add-Type -AssemblyName System.Security;"
        "$b=[Convert]::FromBase64String([Console]::In.ReadToEnd());"
        f"$v=[Security.Cryptography.ProtectedData]::{method}($b,$null,'CurrentUser');"
        "[Console]::Write([Convert]::ToBase64String($v))"
    )
    return base64.b64decode(powershell(script, base64.b64encode(data)), validate=True)


class Store:
    def __init__(self, base):
        self.folder = Path(base) / "smart-occlusion-auth"
        self.path = self.folder / "accounts.bin"
        self.pointer = self.folder / "keyring.json"

    @contextmanager
    def locked(self):
        self.folder.mkdir(mode=0o700, exist_ok=True, parents=True)
        with _lock, (self.folder / "session.lock").open("a+b") as handle:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def read(self):
        if os.name == "nt":
            if self.path.exists():
                return json.loads(protect(self.path.read_bytes(), reading=True))
            state = {"host": uuid.uuid4().urn, "accounts": {}}
            self.save(state)
            return state
        if self.pointer.exists():
            pointer = json.loads(self.pointer.read_bytes())
            host = pointer["host"]
            if pointer["stored"]:
                state = json.loads(credential_item(host))
                if state["host"] != host:
                    raise ValueError("The credential store returned a different Smart Occlusion installation.")
                # A previous migration may have been interrupted after writing the pointer.
                self.path.unlink(missing_ok=True)
                return state
        if self.path.exists():
            state = json.loads(self.path.read_bytes())
            self.save(state)
            return state
        if not self.pointer.exists():
            host = uuid.uuid4().urn
            self._write(self.pointer, json.dumps({"host": host, "stored": False}).encode())
        return {"host": host, "accounts": {}}

    def save(self, state):
        data = json.dumps(state).encode()
        if os.name == "nt":
            self._write(self.path, protect(data))
            return
        host = state["host"]
        credential_item(host, data)
        if credential_item(host) != data:
            raise ValueError("Could not verify the saved Smart Occlusion credentials.")
        self._write(self.pointer, json.dumps({"host": host, "stored": True}).encode())
        self.path.unlink(missing_ok=True)

    def _write(self, target, data):
        fd, path = tempfile.mkstemp(dir=self.folder)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.replace(path, target)
        finally:
            Path(path).unlink(missing_ok=True)

    def labels(self):
        with self.locked():
            return {k: (v["email"] + " · " + k[-8:], bool(v.get("access_token")))
                    for k, v in self.read()["accounts"].items()}


def metadata():
    doc = json_http(ISSUER + "/.well-known/openid-configuration")
    if doc.get("issuer") != ISSUER:
        raise ValueError("Unexpected OpenAI identity issuer.")
    return doc


def endpoint(doc, name):
    url = doc[name]
    if urlsplit(url).scheme != "https" or urlsplit(url).netloc != "auth.openai.com":
        raise ValueError("Unexpected OpenAI identity endpoint.")
    return url


def verify_macos_signature(key, message, signature):
    """Verify RS256 using the macOS system OpenSSL command."""
    def der(tag, data):
        size = len(data)
        if size < 128:
            length = bytes([size])
        else:
            encoded = size.to_bytes((size.bit_length() + 7) // 8, "big")
            length = bytes([128 + len(encoded)]) + encoded
        return bytes([tag]) + length + data

    def integer(value):
        raw = decode(value).lstrip(b"\x00") or b"\x00"
        return der(2, (b"\x00" if raw[0] & 128 else b"") + raw)

    rsa_key = der(48, integer(key["n"]) + integer(key["e"]))
    rsa_algorithm = bytes.fromhex("300d06092a864886f70d0101010500")
    public_key = der(48, rsa_algorithm + der(3, b"\x00" + rsa_key))
    pem = b"-----BEGIN PUBLIC KEY-----\n" + base64.encodebytes(public_key) + b"-----END PUBLIC KEY-----\n"

    with tempfile.TemporaryDirectory() as folder:
        public_path = Path(folder) / "public.pem"
        signature_path = Path(folder) / "signature"
        public_path.write_bytes(pem)
        signature_path.write_bytes(signature)
        try:
            result = subprocess.run(
                ["/usr/bin/openssl", "dgst", "-sha256", "-verify", str(public_path),
                 "-signature", str(signature_path)],
                input=message, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError("Could not verify ChatGPT sign-in with the macOS system OpenSSL.") from None
        return result.returncode == 0


def verify_signature(key, message, signature):
    if os.name == "nt":
        # Windows ships .NET RSA verification. Only public material crosses stdin.
        payload = [base64.b64encode(x).decode() for x in
                   (decode(key["n"]), decode(key["e"]), message, signature)]
        script = (
            "$j=ConvertFrom-Json ([Console]::In.ReadToEnd());"
            "$p=New-Object Security.Cryptography.RSAParameters;"
            "$p.Modulus=[Convert]::FromBase64String($j[0]);$p.Exponent=[Convert]::FromBase64String($j[1]);"
            "$r=[Security.Cryptography.RSA]::Create();$r.ImportParameters($p);"
            "$ok=$r.VerifyData([Convert]::FromBase64String($j[2]),[Convert]::FromBase64String($j[3]),"
            "[Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1);"
            "[Console]::Write($ok)"
        )
        return powershell(script, json.dumps(payload).encode()) == b"True"
    if sys.platform == "darwin":
        return verify_macos_signature(key, message, signature)
    # Use host cryptography on other platforms.
    try:
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        from cryptography.hazmat.primitives import hashes
        from cryptography.exceptions import InvalidSignature
    except ImportError:
        raise ValueError("ChatGPT sign-in on this platform requires an available cryptography module.") from None
    public = rsa.RSAPublicNumbers(int.from_bytes(decode(key["e"]), "big"),
                                  int.from_bytes(decode(key["n"]), "big")).public_key()
    try:
        public.verify(signature, message, padding.PKCS1v15(), hashes.SHA256())
        return True
    except InvalidSignature:
        return False


def identity(token, client, nonce):
    head, body, signature = token.split(".")
    header = json.loads(decode(head))
    if header.get("alg") != "RS256" or not header.get("kid"):
        raise ValueError("Unsupported OpenAI ID token signature.")
    keys = json_http(endpoint(metadata(), "jwks_uri"))["keys"]
    key = next((k for k in keys if k.get("kid") == header["kid"] and k.get("kty") == "RSA"
                and k.get("use", "sig") == "sig" and k.get("alg", "RS256") == "RS256"), None)
    if not key or not verify_signature(key, (head + "." + body).encode(), decode(signature)):
        raise ValueError("Invalid OpenAI ID token signature.")
    claims = json.loads(decode(body))
    audience = claims.get("aud")
    allowed = audience == client or (isinstance(audience, list) and client in audience
                                    and (len(audience) == 1 or claims.get("azp") == client))
    if (claims.get("iss") != ISSUER or not allowed or claims.get("azp", client) != client
            or claims.get("nonce") != nonce or claims.get("exp", 0) <= time.time()
            or claims.get("nbf", 0) > time.time() + 60 or not claims.get("sub")):
        raise ValueError("OpenAI identity did not match this sign-in attempt.")
    return claims


def callback(params, state, prior):
    if params.get("state") != [state]:
        raise ValueError("Unexpected sign-in state.")
    if "error" in params:
        raise ValueError("ChatGPT authorization was declined.")
    client = params.get("client_id", [prior])
    code = params.get("code", [])
    if (len(client) != 1 or not client[0] or client[0] == "dynamic_agent_client"
            or (prior and prior != client[0]) or len(code) != 1 or not code[0]):
        raise ValueError("Incomplete or mismatched ChatGPT registration.")
    return client[0], code[0]


def credentials(tokens, previous=None):
    previous = previous or {}
    scope = tokens.get("scope", previous.get("scope", ""))
    if DIRECT not in scope.split() or tokens.get("token_type", "").lower() != "bearer":
        raise ValueError("ChatGPT plan usage permission is missing.")
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise ValueError("The account did not grant a renewable session.")
    return dict(scope=scope, access_token=tokens["access_token"], refresh_token=tokens["refresh_token"],
                expires=time.time() + int(tokens["expires_in"]))


def sign_in(store, prior="", cancelled=None):
    with store.locked():
        state = store.read()
        if not state["accounts"]:
            store.save(state)
    nonce, csrf, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    received = []

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(3)
            super().setup()

        def log_message(self, *args):
            pass

        def do_GET(self):
            target = urlsplit(self.path)
            params = parse_qs(target.query)
            if target.path != "/auth/callback" or params.get("state") != [csrf]:
                self.send_error(400)
                return
            received.append(params)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"Return to Anki to see the sign-in result.")

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.5
        redirect = f"http://127.0.0.1:{server.server_port}/auth/callback"
        query = dict(client_id=prior or "dynamic_agent_client", ext_agent_host_id=state["host"],
                     state=csrf, nonce=nonce, redirect_uri=redirect, resource=RESOURCE,
                     response_type="code", scope="openid profile email offline_access resource.invoke " + DIRECT,
                     code_challenge=b64url(hashlib.sha256(verifier.encode()).digest()), code_challenge_method="S256")
        if not prior:
            query["agent_name_hint"] = "Anki Smart Occlusion"
        if not webbrowser.open(ISSUER + "/api/accounts/authorize?" + urlencode(query)):
            raise ValueError("Could not open your system browser.")
        deadline = time.monotonic() + 240
        while not received and time.monotonic() < deadline and not (cancelled and cancelled.is_set()):
            server.handle_request()
    if not received:
        raise ValueError("Sign-in cancelled or timed out.")
    client, code = callback(received[0], csrf, prior)
    tokens = json_http(TOKEN, data=form(dict(grant_type="authorization_code", client_id=client, code=code,
                                            code_verifier=verifier, redirect_uri=redirect, resource=RESOURCE)))
    claims = identity(tokens["id_token"], client, nonce)
    record = credentials(tokens)
    with store.locked():
        latest = store.read()
        existing = latest["accounts"].get(client, {})
        if existing and existing.get("subject") != claims["sub"]:
            raise ValueError("Account identity changed during sign-in.")
        if cancelled and cancelled.is_set():
            raise ValueError("Sign-in cancelled.")
        record.update(id_token=tokens["id_token"], subject=claims["sub"], email=claims.get("email") or claims["sub"])
        latest["accounts"][client] = record
        store.save(latest)
    return client


def access(store, client):
    with store.locked():
        state = store.read()
        record = state["accounts"].get(client, {})
        if not record.get("access_token"):
            raise ValueError("Open Smart Occlusion settings and continue with ChatGPT.")
        if record["expires"] < time.time() + 60:
            tokens = json_http(TOKEN, data=form(dict(grant_type="refresh_token", client_id=client,
                               refresh_token=record["refresh_token"], resource=RESOURCE)))
            record.update(credentials(tokens, record))
            store.save(state)
        return record["access_token"]


def sign_out(store, client):
    with store.locked():
        state = store.read()
        record = state["accounts"][client]
        revoked = False
        try:
            for attempt in range(2):
                try:
                    url = endpoint(metadata(), "revocation_endpoint")
                    with http(url, data=form(dict(token=record["refresh_token"], token_type_hint="refresh_token",
                                                  client_id=client))) as response:
                        revoked = response.status == 200
                    break
                except ProviderError as error:
                    if attempt or not error.retry_revocation:
                        raise
                    time.sleep(0.5)
        finally:
            state["accounts"][client] = {k: record[k] for k in ("subject", "email")}
            store.save(state)
        return revoked
