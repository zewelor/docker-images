import http.client
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from ledfx import jointspace


class AmbilightTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.keys = Path(directory) / "keys.json"
        self.enterContext(patch.object(jointspace, "KEYS", self.keys))
        self.enterContext(patch.object(jointspace, "SETTLE", 0))
        self.keys.write_text('{"tv.example": ["user", "password"]}')
        self.state = {
            "screenstate": {"screenstate": "On"},
            "powerstate": {"powerstate": "On"},
            "ambilight/topology": {"left": 1, "top": 2, "right": 1},
            "ambilight/power": {"power": "Off"},
            "ambilight/mode": {"current": "internal"},
        }

    def connect(self):
        return jointspace.Ambilight("tv.example", "192.0.2.1")

    def fake_tv(self):
        tv = self.connect()
        self.enterContext(patch.object(tv, "_call", side_effect=self.request))
        return tv

    def request(self, method, path, data=None):
        if method == "GET":
            return self.state[path].copy()
        self.assertEqual(method, "POST")
        self.assertNotEqual(path, "powerstate")
        self.state[path] = data
        return {}

    def test_missing_keys(self):
        self.keys.unlink()
        with self.assertRaises(jointspace.PairingRequired):
            self.connect().start()

    def test_digest_challenge(self):
        tv = self.connect()
        tv.sock = Mock()
        tv.sock.makefile.side_effect = [
            io.BytesIO(
                b"HTTP/1.1 401 Unauthorized\r\n"
                b'WWW-Authenticate: Digest realm="TV", nonce="test", qop="auth"\r\n'
                b"Content-Length: 0\r\n\r\n"
            ),
            io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n{"top":1}'),
        ]
        self.assertEqual(tv.topology(), (0, 1, 0, 0))
        first, retry = tv.sock.sendall.call_args_list
        self.assertNotIn(b"Authorization:", first.args[0])
        self.assertIn(b'Authorization: Digest username="user"', retry.args[0])
        self.assertIn(b'uri="/6/ambilight/topology"', retry.args[0])
        self.assertRegex(retry.args[0], rb'response="[0-9a-f]{32}"')

    def test_http_errors_stop_startup_before_writes(self):
        for status, error in [
            (401, jointspace.PairingRequired),
            (403, jointspace.PairingRequired),
            (404, jointspace.UnsupportedTV),
            (500, jointspace.TVUnavailable),
        ]:
            with self.subTest(status=status):
                tv = self.connect()
                reply = (status, 'Digest realm="TV", nonce="test"', b"")
                with (
                    patch.object(tv, "_request", return_value=reply) as request,
                    self.assertRaises(error),
                ):
                    tv.start()
                self.assertEqual(request.call_count, 2 if status == 401 else 1)
                for call in request.call_args_list:
                    self.assertEqual(call.args[0], "GET")

    def test_already_lit_tv_stays_on(self):
        tv = self.fake_tv()
        self.state["ambilight/power"] = {"power": "On"}
        tv.start()
        tv.close()
        self.assertEqual(self.state["ambilight/power"], {"power": "On"})

    def test_frame_and_release(self):
        tv = self.fake_tv()
        self.assertEqual(tv.start(), (1, 2, 1, 0))
        self.assertEqual(self.state["ambilight/power"], {"power": "On"})
        self.assertEqual(self.state["ambilight/mode"], {"current": "manual"})
        frame = np.arange(12, dtype=np.uint8).reshape(4, 3)
        tv.send(frame)
        sides = {
            "left": {"0": {"r": 0, "g": 1, "b": 2}},
            "top": {"0": {"r": 3, "g": 4, "b": 5}, "1": {"r": 6, "g": 7, "b": 8}},
            "right": {"0": {"r": 9, "g": 10, "b": 11}},
        }
        self.assertEqual(self.state["ambilight/cached"], {"layer1": sides})
        tv.close()
        self.assertEqual(self.state["ambilight/mode"], {"current": "internal"})
        self.assertEqual(self.state["ambilight/power"], {"power": "Off"})
        tv._call.reset_mock()
        with self.assertRaises(jointspace.TVUnavailable):
            tv.send(frame)
        tv.close()
        tv._call.assert_not_called()

    def test_screen_follows_stream_and_pause(self):
        tv = self.fake_tv()
        tv.start()
        tv.sync_screen(lambda: False)
        self.assertEqual(self.state["screenstate"], {"screenstate": "Off"})
        tv.sync_screen(lambda: True)
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})
        tv.send(np.zeros((4, 3)))
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})
        tv.sync_screen(lambda: False)
        self.assertEqual(self.state["screenstate"], {"screenstate": "Off"})
        tv.close()
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})
        self.assertEqual(self.state["powerstate"], {"powerstate": "On"})

    def test_screen_already_off_is_left_alone(self):
        tv = self.fake_tv()
        self.state["screenstate"] = {"screenstate": "Off"}
        tv.start()
        tv.sync_screen(lambda: False)
        tv.sync_screen(lambda: True)
        tv.close()
        self.assertFalse(
            any(c.args[:2] == ("POST", "screenstate") for c in tv._call.call_args_list)
        )

    def test_screen_retries_interrupted_write(self):
        tv = self.fake_tv()
        tv.start()
        interrupted = set()

        def disconnect_once(method, path, data=None):
            if (
                path == "screenstate"
                and method == "POST"
                and data["screenstate"] not in interrupted
            ):
                interrupted.add(data["screenstate"])
                raise jointspace.TVUnavailable("timeout")
            return self.request(method, path, data)

        tv._call.side_effect = disconnect_once
        tv.sync_screen(lambda: False)
        self.assertEqual(self.state["screenstate"], {"screenstate": "Off"})
        tv.close()
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})

    def test_resume_retries_stale_screen_read(self):
        tv = self.connect()
        stale = False

        def request(method, path, body):
            nonlocal stale
            if stale:
                stale = False
                raise http.client.RemoteDisconnected()
            data = json.loads(body) if body else None
            reply = self.request(method, path.removeprefix("/6/"), data)
            return 200, "", json.dumps(reply).encode()

        with patch.object(tv, "_request", side_effect=request):
            tv.start()
            tv.sync_screen(lambda: False)
            tv.sync_screen(lambda: True)
            self.assertEqual(self.state["screenstate"], {"screenstate": "On"})
            stale = True
            tv.sync_screen(lambda: False)
            self.assertEqual(self.state["screenstate"], {"screenstate": "Off"})
            tv.close()
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})

    def test_close_restores_screen_after_lost_off_replies(self):
        tv = self.fake_tv()
        tv.start()

        def lose_reply(method, path, data=None):
            reply = self.request(method, path, data)
            if path == "screenstate" and data == {"screenstate": "Off"}:
                raise jointspace.TVUnavailable("timeout")
            return reply

        tv._call.side_effect = lose_reply
        with self.assertLogs("ledfx.jointspace", level="WARNING"):
            tv.sync_screen(lambda: False)
        self.assertEqual(self.state["screenstate"], {"screenstate": "Off"})
        tv.close()
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})

    def test_stop_during_screen_read_skips_blanking(self):
        tv = self.fake_tv()
        tv.start()
        stopped = False

        def stop_during_read(method, path, data=None):
            nonlocal stopped
            if method == "GET" and path == "screenstate":
                stopped = True
            return self.request(method, path, data)

        tv._call.side_effect = stop_during_read
        tv.sync_screen(lambda: stopped)
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})
        tv.close()

    def test_screen_off_refusal_vs_timeout(self):
        for status in (400, 403, 405, 422, 501, 408):
            with self.subTest(status=status):
                tv = self.connect()
                writes = []

                def request(method, path, body, status=status, writes=writes):
                    data = json.loads(body) if body else None
                    if path == "/6/screenstate" and method == "POST":
                        writes.append(data["screenstate"])
                        if data["screenstate"] == "Off":
                            return status, "", b""
                    reply = self.request(method, path.removeprefix("/6/"), data)
                    return 200, "", json.dumps(reply).encode()

                with patch.object(tv, "_request", side_effect=request):
                    tv.start()
                    with self.assertLogs("ledfx.jointspace", level="WARNING"):
                        tv.sync_screen(lambda: False)
                    tv.send(np.ones((4, 3)))
                    tv.sync_screen(lambda: True)
                    tv.close()
                expected = ["Off", "Off", "On"] if status == 408 else ["Off"]
                self.assertEqual(writes, expected)

    def test_screen_rechecked_after_lost_connection(self):
        tv = self.fake_tv()
        tv.start()

        def disconnected(method, path, data=None):
            if method == "POST":
                raise jointspace.TVUnavailable("timeout")
            return self.request(method, path, data)

        tv._call.side_effect = disconnected
        with self.assertLogs("ledfx.jointspace", level="WARNING"):
            tv.sync_screen(lambda: False)
        tv._call.side_effect = self.request
        tv.sync_screen(lambda: False)
        self.assertEqual(self.state["screenstate"], {"screenstate": "Off"})
        tv.close()
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})

    def test_screen_restored_even_if_ambilight_release_fails(self):
        tv = self.fake_tv()
        tv.start()
        tv.sync_screen(lambda: False)

        def fail_mode(method, path, data=None):
            if path == "ambilight/mode":
                raise jointspace.TVUnavailable("timeout")
            return self.request(method, path, data)

        tv._call.side_effect = fail_mode
        with self.assertRaises(jointspace.TVUnavailable):
            tv.close()
        self.assertEqual(self.state["screenstate"], {"screenstate": "On"})
        tv._call.reset_mock()
        tv.sync_screen(lambda: False)
        tv._call.assert_not_called()

    def test_unsupported_screen_does_not_interrupt_ambilight(self):
        tv = self.fake_tv()
        tv.start()

        def no_screen(method, path, data=None):
            if path == "screenstate":
                raise jointspace.UnsupportedTV()
            return self.request(method, path, data)

        tv._call.side_effect = no_screen
        with self.assertLogs("ledfx.jointspace", level="WARNING"):
            tv.sync_screen(lambda: False)
        self.assertEqual(self.state["ambilight/power"], {"power": "On"})
        self.assertEqual(self.state["ambilight/mode"], {"current": "manual"})
        tv.send(np.full((4, 3), 42))
        pixel = self.state["ambilight/cached"]["layer1"]["left"]["0"]
        self.assertEqual(pixel, {"r": 42, "g": 42, "b": 42})
        tv.close()

    def test_release_retries_stale_connection_once(self):
        tv = self.connect()
        attempts = 0

        def disconnect_once(method, path, body):
            nonlocal attempts
            data = json.loads(body) if body else None
            if path == "/6/ambilight/mode" and data == {"current": "internal"}:
                attempts += 1
                if attempts == 1:
                    raise http.client.RemoteDisconnected()
            reply = self.request(method, path.removeprefix("/6/"), data)
            return 200, "", json.dumps(reply).encode()

        with patch.object(tv, "_request", side_effect=disconnect_once):
            tv.start()
            tv.sock = Mock()
            tv.close()
        self.assertEqual(attempts, 2)
        self.assertEqual(self.state["ambilight/mode"], {"current": "internal"})
        self.assertEqual(self.state["ambilight/power"], {"power": "Off"})

    def test_release_when_tv_ignores_internal_mode(self):
        tv = self.fake_tv()
        tv.start()

        def ignore_internal(method, path, data=None):
            if path == "ambilight/mode" and method == "POST":
                if data == {"current": "internal"}:
                    return {}
                if data == {"current": "internal_invalid"}:
                    data = {"current": "internal"}
            return self.request(method, path, data)

        tv._call.side_effect = ignore_internal
        tv.close()
        self.assertEqual(self.state["ambilight/mode"], {"current": "internal"})
        self.assertEqual(self.state["ambilight/power"], {"power": "Off"})

    def test_start_restores_state_if_manual_mode_reply_is_lost(self):
        tv = self.fake_tv()

        def lose_reply(method, path, data=None):
            reply = self.request(method, path, data)
            if path == "ambilight/mode" and data == {"current": "manual"}:
                raise jointspace.TVUnavailable("timeout")
            return reply

        tv._call.side_effect = lose_reply
        with self.assertRaisesRegex(jointspace.TVUnavailable, "timeout"):
            tv.start()
        self.assertEqual(self.state["ambilight/mode"], {"current": "internal"})
        self.assertEqual(self.state["ambilight/power"], {"power": "Off"})


if __name__ == "__main__":
    unittest.main()
