"""Philips Android TV JointSPACE v6, using an existing pairing on the private LAN."""

import http.client
import json
import logging
import socket
import ssl
import threading
import time
from ipaddress import IPv4Address
from pathlib import Path
from urllib.request import (
    HTTPDigestAuthHandler,
    Request,
    parse_http_list,
    parse_keqv_list,
)

_LOGGER = logging.getLogger(__name__)

KEYS = Path("/run/secrets/ledfx_ambilight.json")
SIDES = ("left", "top", "right", "bottom")
SETTLE = 0.7  # The TV applies mode changes asynchronously.


class PairingRequired(Exception):
    pass


class UnsupportedTV(Exception):
    pass


class TVUnavailable(Exception):
    pass


class Ambilight:
    def __init__(self, host, address, pending_screens=None):
        self.address = str(IPv4Address(address))
        self.base = f"https://{self.address}:1926"
        try:
            login = json.loads(KEYS.read_text())[host]
            if (
                not isinstance(login, list)
                or len(login) != 2
                or not all(isinstance(v, str) and v and v.isprintable() for v in login)
            ):
                raise ValueError
        except (OSError, KeyError, TypeError, ValueError):
            raise PairingRequired(
                "Mount a valid Ambilight pairing for this host"
            ) from None
        self.login = login
        self.auth = HTTPDigestAuthHandler()
        self.challenge = None
        self.sock = None
        self.lock = threading.Lock()
        self.active = self.was_off = False
        self._screen = (host, self.address)
        self._pending_screens = (
            pending_screens if pending_screens is not None else set()
        )

    def _drop(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def _request(self, method, path, body):
        if self.sock is None:
            # JointSPACE uses a self-signed certificate. Only use on a trusted LAN.
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            with socket.create_connection((self.address, 1926), timeout=2) as raw:
                raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.sock = context.wrap_socket(raw)
        headers = [
            f"{method} {path} HTTP/1.1",
            f"Host: {self.address}:1926",
            "Accept: application/json",
        ]
        if self.challenge:
            req = Request(self.base + path, method=method)
            digest = self.auth.get_authorization(req, self.challenge)
            if not digest or not digest.isprintable():
                raise PairingRequired("Invalid TV authentication challenge")
            headers.append(f"Authorization: Digest {digest}")
        if body:
            headers.extend(
                ["Content-Type: application/json", f"Content-Length: {len(body)}"]
            )
        # One TLS write per frame, including both headers and JSON.
        self.sock.sendall(("\r\n".join(headers) + "\r\n\r\n").encode() + body)
        with http.client.HTTPResponse(self.sock, method=method) as response:
            response.begin()
            data = response.read()
            if response.will_close:
                self._drop()
            return response.status, response.getheader("WWW-Authenticate", ""), data

    def _call(self, method, path, data=None):
        body = b"" if data is None else json.dumps(data, separators=(",", ":")).encode()
        try:
            for attempt in range(2):
                status, header, result = self._request(method, "/6/" + path, body)
                if status != 401 or attempt:
                    break
                scheme, _, fields = header.partition(" ")
                challenge = parse_keqv_list(parse_http_list(fields))
                if (
                    scheme.lower() != "digest"
                    or not challenge.get("realm")
                    or not challenge.get("nonce")
                ):
                    raise PairingRequired("Missing TV authentication challenge")
                self.auth.add_password(challenge["realm"], self.base, *self.login)
                self.challenge = challenge
            if status in (401, 403):
                raise PairingRequired("TV rejected the pairing")
            if status in (404, 405) or (path == "screenstate" and status == 501):
                raise UnsupportedTV("JointSPACE v6 Ambilight is unavailable")
            if (
                path == "screenstate"
                and data == {"screenstate": "Off"}
                and 400 <= status < 500
                and status != 408
            ):
                raise UnsupportedTV(f"TV rejected screen blanking (HTTP {status})")
            if status != 200:
                raise TVUnavailable(f"TV returned HTTP {status}")
            if method == "POST":
                return {}
            value = json.loads(result)
            if not isinstance(value, dict):
                raise TVUnavailable("Unexpected TV response")
            return value
        except (http.client.HTTPException, OSError, ValueError) as exc:
            self._drop()
            raise TVUnavailable(
                f"JointSPACE request failed ({type(exc).__name__})"
            ) from None

    def topology(self):
        layout = self._call("GET", "ambilight/topology")
        try:
            sizes = tuple(int(layout.get(side, 0)) for side in SIDES)
            if int(layout.get("layers", 1)) != 1 or min(sizes) < 0 or not sum(sizes):
                raise ValueError
        except (TypeError, ValueError):
            raise UnsupportedTV(
                "Expected one Ambilight layer with addressable zones"
            ) from None
        return sizes

    def start(self):
        try:
            if self._call("GET", "powerstate").get("powerstate") != "On":
                raise TVUnavailable("TV is in standby")
            self.sizes = self.topology()
            mode = self._call("GET", "ambilight/mode").get("current")
            power = self._call("GET", "ambilight/power").get("power")
            if mode != "internal" or power not in ("On", "Off"):
                raise TVUnavailable("TV is not in internal Ambilight mode")
            self.was_off = power == "Off"
            self.active = True
            if self.was_off:
                self._call("POST", "ambilight/power", {"power": "On"})
            self._call("POST", "ambilight/mode", {"current": "manual"})
            time.sleep(SETTLE)
            return self.sizes
        except Exception:
            self.close()
            raise

    def sync_screen(self, should_restore) -> bool:
        """Return True only when a paused output needs another restore attempt."""
        with self.lock:
            if not self.active:
                return False
            paused = should_restore()
            try:
                if paused:
                    self._restore_screen()
                elif (
                    self._call_with_retry("GET", "screenstate").get("screenstate")
                    == "On"
                ):
                    self._blank_screen(should_restore)
            except (PairingRequired, TVUnavailable, UnsupportedTV) as error:
                _LOGGER.warning("Could not update the TV screen state")
                return paused and isinstance(error, TVUnavailable)
            return False

    def _blank_screen(self, should_restore):
        # The output can be stopped while the screen read is in flight.
        if should_restore():
            return
        # A refusal leaves the panel alone. A lost reply may mean it is already
        # dark, even if the second request is refused.
        try:
            self._call("POST", "screenstate", {"screenstate": "Off"})
        except TVUnavailable:
            self._pending_screens.add(self._screen)
            self._drop()
            if not should_restore():
                self._call("POST", "screenstate", {"screenstate": "Off"})
        else:
            self._pending_screens.add(self._screen)

    def _restore_screen(self):
        if self._screen in self._pending_screens:
            self._call_with_retry("POST", "screenstate", {"screenstate": "On"})
            self._pending_screens.remove(self._screen)

    def send(self, frame):
        with self.lock:
            if not self.active:
                raise TVUnavailable("Ambilight output is closed")
            if len(frame) != sum(self.sizes):
                raise UnsupportedTV("Ambilight frame length does not match the layout")
            sides = {}
            pixels = iter(frame.astype("uint8").tolist())
            for side, size in zip(SIDES, self.sizes):
                if size:
                    sides[side] = {
                        str(i): dict(zip("rgb", next(pixels))) for i in range(size)
                    }
            self._call("POST", "ambilight/cached", {"layer1": sides})

    def _call_with_retry(self, method, path, data=None):
        # The TV can silently close an idle keep-alive. Only replay these
        # idempotent state requests, never an old frame.
        try:
            return self._call(method, path, data)
        except TVUnavailable:
            self._drop()
            return self._call(method, path, data)

    def close(self):
        with self.lock:
            if not self.active:
                self._drop()
                return
            self.active = False
            try:
                try:
                    self._call_with_retry(
                        "POST", "ambilight/mode", {"current": "internal"}
                    )
                    time.sleep(SETTLE)
                    # Some Android TV firmware acknowledges internal but stays
                    # in manual mode until asked for an unknown mode.
                    if self._call("GET", "ambilight/mode").get("current") == "manual":
                        self._call(
                            "POST",
                            "ambilight/mode",
                            {"current": "internal_invalid"},
                        )
                finally:
                    if self.was_off:
                        self._call_with_retry(
                            "POST", "ambilight/power", {"power": "Off"}
                        )
            finally:
                try:
                    self._restore_screen()
                finally:
                    self._drop()
