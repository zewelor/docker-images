"""Philips Ambilight TV output using an existing JointSPACE pairing."""

import logging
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
    FrameDropped,
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.events import DeviceGeometryChangedEvent
from ledfx.jointspace import Ambilight, PairingRequired, TVUnavailable, UnsupportedTV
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
            _LOGGER.warning("Could not restore the TV's Ambilight settings")


def _start(host: str, address: str, count: int) -> AmbilightOutput:
    output = AmbilightOutput(Ambilight(host, address), count)
    try:
        if sum(output.tv.start()) != count:
            raise OutputUnsupported("Ambilight zone count changed. Add the TV again.")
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
            return await self._run_blocking(
                _start,
                host,
                address_text(destination),
                count,
                discard=AmbilightOutput.close,
            )

    async def _disconnect(self, output: AmbilightOutput) -> None:
        await self._run_blocking(output.close)
