"""Philips Ambilight TV output using an existing JointSPACE pairing."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Annotated

import numpy as np
from ledfx.configuration.fields import Fps, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import (
    FRAMES_PER_SECOND,
    RATE_DESCRIPTION,
    NetworkedDevice,
    Preparation,
)
from ledfx.devices.addresses import address_text
from ledfx.devices.output_supervisor import (
    RETRY_DELAYS,
    FrameDropped,
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.events import DeviceGeometryChangedEvent, Event
from ledfx.jointspace import Ambilight, PairingRequired, TVUnavailable, UnsupportedTV
from ledfx.loop_thread import log_failure_of
from ledfx.messages import BadValue, Message
from numpy.typing import NDArray
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

_LOGGER = logging.getLogger(__name__)


def _probe(host: str, address: str) -> int:
    with closing(Ambilight(host, address)) as tv:
        return sum(tv.topology())


@dataclass
class AmbilightOutput:
    tv: Ambilight
    count: int
    unsubscribe: Callable[[], None] | None = None
    screen_task: asyncio.Task[None] | None = None

    def send(self, frame: NDArray[np.generic]) -> None:
        if frame.shape != (self.count, 3):
            raise FrameDropped
        try:
            self.tv.send(frame)
        except (PairingRequired, TVUnavailable, UnsupportedTV):
            raise OutputLost("Ambilight stream interrupted") from None

    def close(self) -> None:
        try:
            self.tv.close()
        except (PairingRequired, TVUnavailable, UnsupportedTV):
            _LOGGER.warning("Could not restore the TV's Ambilight or screen state")


def _start(
    host: str, address: str, count: int, attempt: OpenAttempt, pending_screens
) -> AmbilightOutput:
    output = AmbilightOutput(Ambilight(host, address, pending_screens), count)
    try:
        if sum(output.tv.start()) != count:
            raise OutputUnsupported("Ambilight zone count changed. Add the TV again.")

        if not attempt.is_current():
            raise OutputNotReady("Superseded while starting Ambilight")
    except BaseException:
        output.close()
        raise
    return output


class PhilipsAmbilightDevice(NetworkedDevice[AmbilightOutput]):
    NAME = "Philips Ambilight"
    SUMMARY = "Ambilight zones on a paired Philips TV using JointSPACE v6."
    SENDS_CAN_WAIT = True

    class Config(NetworkedDevice.Config):
        pixel_count: Annotated[SkipJsonSchema[int], OutputSetting()] = Field(1, ge=1)
        refresh_rate: Annotated[Fps, FRAMES_PER_SECOND] = Field(
            24, description=RATE_DESCRIPTION
        )

    config = TypedConfig(Config)

    def __init__(self, context, config):
        super().__init__(context, config)
        # A reconnect replaces the output, but may still owe this TV its picture.
        self._pending_screens: set[tuple[str, str]] = set()

    @property
    def keeps_last_frame(self) -> bool:
        return False

    @property
    def stays_black(self) -> bool:
        return False

    async def async_initialize(self) -> None:
        if not self.is_being_added:
            # Use the saved zone count until the first activation.
            await self.resolve_address()
            return
        try:
            await self._prepare_after_adding()
        except (OutputNotReady, OutputUnsupported) as error:
            raise BadValue(
                error.told
                or Message(
                    "ambilight_not_found", "Could not read the TV's Ambilight zones."
                )
            ) from None

    @contextmanager
    def _asking_tv(self, destination: IPv4Address):
        try:
            with self._asking(destination, no_answer=TVUnavailable):
                yield
        except PairingRequired:
            raise OutputUnsupported(
                "Ambilight pairing required",
                told=Message("ambilight_pairing", "Check the TV's Ambilight pairing."),
            ) from None
        except UnsupportedTV:
            raise OutputUnsupported(
                "Ambilight streaming is unsupported",
                told=Message(
                    "ambilight_unsupported",
                    "The TV does not support Ambilight streaming.",
                ),
            ) from None
        except TVUnavailable:
            raise OutputNotReady("Ambilight TV unavailable") from None

    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        with self._asking_tv(destination):
            count = await self._run_blocking(
                _probe, self.address, address_text(destination)
            )
        with self.device_lock:
            if not preparation.is_current():
                raise OutputNotReady("Superseded while reading Ambilight zones")
            if count == self.pixel_count:
                return
            self._set_config_values(pixel_count=count)
        self._context.events.fire_event(DeviceGeometryChangedEvent(self.id))

    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> AmbilightOutput:
        with self.device_lock:
            if not attempt.is_current():
                raise OutputNotReady("Superseded before starting Ambilight")
            host, count = self.address, self.pixel_count
        with self._asking_tv(destination):
            output = await self._run_blocking(
                _start,
                host,
                address_text(destination),
                count,
                attempt,
                self._pending_screens,
                discard=AmbilightOutput.close,
            )

        try:
            await self._watch_screen(output, attempt)
        except BaseException:
            await self._disconnect(output)
            raise
        return output

    async def _watch_screen(
        self, output: AmbilightOutput, attempt: OpenAttempt
    ) -> None:
        # A pause can keep sending black frames. Coalesce changes while the TV
        # is busy and interrupt the retry delay as soon as playback resumes.
        changed = asyncio.Event()
        output.unsubscribe = self._context.events.add_listener(
            lambda event: changed.set(), Event.GLOBAL_PAUSE
        )

        def should_restore():
            return (
                self._context.virtuals.paused
                or not attempt.is_current()
                or output.unsubscribe is None
            )

        async def watch(retry: bool) -> None:
            delays = iter(RETRY_DELAYS)
            while True:
                delay = next(delays, None) if retry else None
                try:
                    async with asyncio.timeout(delay):
                        await changed.wait()
                except TimeoutError:
                    pass
                else:
                    changed.clear()
                    delays = iter(RETRY_DELAYS)
                retry = await self._run_blocking(output.tv.sync_screen, should_restore)

        retry = await self._run_blocking(output.tv.sync_screen, should_restore)
        output.screen_task = asyncio.create_task(watch(retry))
        log_failure_of(output.screen_task)

    async def _disconnect(self, output: AmbilightOutput) -> None:
        if output.unsubscribe:
            output.unsubscribe()
            output.unsubscribe = None
        try:
            if output.screen_task:
                output.screen_task.cancel()
                await asyncio.wait({output.screen_task})
        finally:
            await self._run_blocking(output.close)
