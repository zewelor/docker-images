"""Offline checks against LedFx's installed device lifecycle."""

import asyncio
import threading
import unittest
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from ledfx import jointspace
from ledfx.devices import Device
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import (
    FrameDropped,
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.events import Event, Events, GlobalPauseEvent
from ledfx.jointspace import PairingRequired, TVUnavailable
from ledfx.utils import RegistryLoader


class AmbilightTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver = RegistryLoader(None, Device, "ledfx.devices").get_class(
            "philips_ambilight"
        )

    async def asyncSetUp(self):
        self.events = Events(Mock(loop=asyncio.get_running_loop()))
        context = DeviceContext(
            self.events,
            asyncio.get_running_loop(),
            None,
            Mock(),
            Mock(),
            Mock(),
            Mock(),
        )
        context.look_up = AsyncMock(return_value=IPv4Address("192.0.2.1"))
        config = self.driver.config_model().model_validate(
            {"name": "TV", "ip_address": "tv.example"}
        )
        self.virtuals = context.virtuals
        self.virtuals.paused = False
        self.device = self.driver(context, config)
        self.device.is_being_added = True
        self.device.identify("tv", "philips_ambilight")
        self.factory = self.enterContext(
            patch("ledfx.devices.philips_ambilight.Ambilight")
        )
        self.probe, self.stream = Mock(), Mock()
        self.stream.sync_screen.return_value = False
        self.factory.side_effect = [self.probe, self.stream]
        self.probe.topology.return_value = self.stream.start.return_value = (2, 3, 2, 0)
        self.addAsyncCleanup(self.device.async_shutdown)

    async def test_add_stream_and_release(self):
        loop_thread = threading.get_ident()
        threads = []
        sent = threading.Event()

        def record(value=None):
            threads.append(threading.get_ident())
            return value

        self.probe.topology.side_effect = lambda: record((2, 3, 2, 0))
        self.stream.start.side_effect = lambda: record((2, 3, 2, 0))
        self.stream.send.side_effect = lambda frame: record(sent.set())
        self.stream.close.side_effect = record
        await self.device.async_initialize()
        self.factory.assert_called_once_with("tv.example", "192.0.2.1")
        self.probe.close.assert_called_once_with()
        self.probe.start.assert_not_called()
        self.assertEqual(self.device.config.as_dict()["pixel_count"], 7)
        self.assertEqual(self.device.config.refresh_rate, 24)
        self.device.is_being_added = False
        self.device.activate()
        self.assertTrue(await self.device.wait_until_output_settles(2))
        frame = np.arange(21, dtype=float).reshape(7, 3)
        self.device.flush(frame)
        self.assertTrue(await asyncio.to_thread(sent.wait, 2))
        self.device.deactivate()
        self.assertTrue(await self.device.wait_until_output_settles(2))
        np.testing.assert_array_equal(self.stream.send.call_args.args[0], frame)
        self.stream.close.assert_called_once_with()
        self.assertNotIn(loop_thread, threads)

    async def test_shutdown_releases_active_screen(self):
        await self.device.async_initialize()
        self.device.is_being_added = False
        self.device.activate()
        self.assertTrue(await self.device.wait_until_output_settles(2))
        self.stream.sync_screen.assert_called_once()
        self.assertFalse(self.stream.sync_screen.call_args.args[0]())
        await self.device.async_shutdown()
        self.stream.close.assert_called_once_with()
        self.assertFalse(self.events.has_listeners(Event.GLOBAL_PAUSE))

    async def test_global_pause_while_output_stays_open(self):
        changes = asyncio.Queue()
        loop = asyncio.get_running_loop()
        self.stream.sync_screen.side_effect = lambda paused: loop.call_soon_threadsafe(
            changes.put_nowait, (paused(), threading.get_ident())
        )
        self.virtuals.paused = True
        output = await self.connect()
        try:
            initial, worker = await asyncio.wait_for(changes.get(), 2)
            self.assertTrue(initial)
            self.assertNotEqual(worker, threading.get_ident())
            for paused in (False, True):
                self.virtuals.paused = paused
                self.events.fire_event(GlobalPauseEvent(paused))
                current, worker = await asyncio.wait_for(changes.get(), 2)
                self.assertEqual(current, paused)
                self.assertNotEqual(worker, threading.get_ident())
        finally:
            await self.device._disconnect(output)
        self.assertFalse(self.events.has_listeners(Event.GLOBAL_PAUSE))

    async def test_pause_resume_pause_keeps_one_retry(self):
        self.enterContext(
            patch("ledfx.devices.philips_ambilight.RETRY_DELAYS", (0.25,))
        )
        output = await self.connect()
        self.addAsyncCleanup(self.device._disconnect, output)
        calls = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def unavailable(should_restore):
            paused = should_restore()
            loop.call_soon_threadsafe(calls.put_nowait, paused)
            return paused

        self.stream.sync_screen.side_effect = unavailable
        for paused in (True, False, True):
            self.virtuals.paused = paused
            self.events.fire_event(GlobalPauseEvent(paused))
            self.assertEqual(await asyncio.wait_for(calls.get(), 2), paused)
        self.assertTrue(await asyncio.wait_for(calls.get(), 2))
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(calls.get(), 0.1)

    async def test_disconnect_stops_pending_screen_retry(self):
        self.enterContext(patch("ledfx.devices.philips_ambilight.RETRY_DELAYS", (0.1,)))
        self.virtuals.paused = True
        self.stream.sync_screen.return_value = True
        output = await self.connect()
        await self.device._disconnect(output)
        await asyncio.sleep(0.2)
        self.stream.sync_screen.assert_called_once()

    async def test_add_refuses_missing_pairing(self):
        self.factory.side_effect = PairingRequired("private details")
        with self.assertRaisesRegex(ValueError, "pair") as error:
            await self.device.async_initialize()
        self.assertNotIn("private details", str(error.exception))

    async def test_saved_device_starts_without_tv(self):
        self.device.is_being_added = False
        self.device.update_config({"pixel_count": 7})
        await self.device.async_initialize()
        self.factory.assert_not_called()
        self.assertEqual(self.device.pixel_count, 7)

    async def test_add_requires_topology(self):
        self.probe.topology.side_effect = TVUnavailable()
        with self.assertRaises(ValueError):
            await self.device.async_initialize()
        self.probe.close.assert_called_once_with()

    async def test_deactivate_during_start_does_not_blank_screen(self):
        started, resume = threading.Event(), threading.Event()

        def slow_start():
            started.set()
            resume.wait(2)
            return (2, 3, 2, 0)

        self.stream.start.side_effect = slow_start
        await self.device.async_initialize()
        self.device.is_being_added = False
        self.device.activate()
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        self.device.deactivate()
        resume.set()
        self.assertTrue(await self.device.wait_until_output_settles(2))
        self.stream.close.assert_called_once_with()
        self.stream.sync_screen.assert_not_called()

    def screen_tv(self):
        self.enterContext(patch.object(jointspace, "SETTLE", 0))
        keys = self.enterContext(patch.object(jointspace, "KEYS"))
        keys.read_text.return_value = '{"tv.example": ["user", "password"]}'
        state = {
            "powerstate": {"powerstate": "On"},
            "ambilight/topology": {"top": 7},
            "ambilight/mode": {"current": "internal"},
            "ambilight/power": {"power": "On"},
            "screenstate": {"screenstate": "On"},
        }
        restored = threading.Event()
        failures = 2

        def request(method, path, data=None):
            nonlocal failures
            if method == "GET":
                return state[path].copy()
            if path == "screenstate" and data["screenstate"] == "On":
                if failures:
                    failures -= 1
                    raise TVUnavailable("timeout")
                restored.set()
            state[path] = data
            return {}

        self.factory.side_effect = jointspace.Ambilight
        self.enterContext(
            patch.object(jointspace.Ambilight, "_call", side_effect=request)
        )
        return state, restored

    async def test_reconnect_recovers_picture_for_same_tv_only(self):
        state, restored = self.screen_tv()
        first = await self.connect()
        self.assertEqual(state["screenstate"]["screenstate"], "Off")
        with self.assertLogs("ledfx.devices.philips_ambilight", level="WARNING"):
            await self.device._disconnect(first)
        self.assertFalse(restored.is_set())
        other = await self.device._connect_to(
            IPv4Address("192.0.2.2"),
            OpenAttempt(self.device._supervisor.config_ticket()),
        )
        await self.device._disconnect(other)
        self.assertFalse(restored.is_set())
        again = await self.connect()
        await self.device._disconnect(again)
        self.assertEqual(state["screenstate"]["screenstate"], "On")

    async def test_pause_recovers_without_new_frames_or_events(self):
        state, restored = self.screen_tv()
        output = await self.connect()
        self.addAsyncCleanup(self.device._disconnect, output)
        self.assertEqual(state["screenstate"]["screenstate"], "Off")
        self.virtuals.paused = True
        with self.assertLogs("ledfx.jointspace", level="WARNING"):
            self.events.fire_event(GlobalPauseEvent(True))
            self.assertTrue(await asyncio.to_thread(restored.wait, 3))

    async def test_cancel_during_start_releases_tv(self):
        started, resume = threading.Event(), threading.Event()

        def slow_start():
            started.set()
            resume.wait(2)
            return (2, 3, 2, 0)

        self.stream.start.side_effect = slow_start
        opening = asyncio.create_task(self.connect())
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        opening.cancel()
        resume.set()
        with self.assertRaises(asyncio.CancelledError):
            await opening
        self.stream.close.assert_called_once_with()

    async def connect(self):
        await self.device.async_initialize()
        return await self.device._connect_to(
            self.device.destination,
            OpenAttempt(self.device._supervisor.config_ticket()),
        )

    async def test_transient_failure_allows_retry(self):
        self.stream.start.side_effect = TVUnavailable()
        with self.assertRaises(OutputNotReady):
            await self.connect()
        self.stream.close.assert_called_once_with()

    async def test_changed_zone_count_releases_tv(self):
        self.stream.start.return_value = (2, 4, 2, 0)
        with self.assertRaises(OutputUnsupported):
            await self.connect()
        self.stream.close.assert_called_once_with()

    async def test_stale_frame_is_dropped_and_network_loss_reported(self):
        output = await self.connect()
        self.addAsyncCleanup(self.device._disconnect, output)
        with self.assertRaises(FrameDropped):
            output.send(np.zeros((6, 3)))
        self.stream.send.assert_not_called()
        self.stream.send.side_effect = TVUnavailable()
        with self.assertRaises(OutputLost):
            output.send(np.zeros((7, 3)))


if __name__ == "__main__":
    unittest.main()
