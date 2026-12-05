"""Media player status and controls for the NAD C 338."""

import math
from collections.abc import Awaitable
from datetime import datetime
from typing import Any

from homeassistant.components.media_player import (
    ATTR_MEDIA_CONTENT_TYPE,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_SUPPORTED_FEATURES
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
)

from . import NadConfigEntry
from .client import NadClient, NadCommandError, NadConnectionError
from .const import (
    CONF_CAST_ENTITY,
    CONF_MAX_VOLUME,
    CONF_VOLUME_STEP,
    DEFAULT_VOLUME_STEP,
    DOMAIN,
    LOG_PREFIX,
    MAX_VOLUME,
    MIN_VOLUME,
    SOURCES,
)

_CAST_MEDIA_ATTRIBUTES = (
    "media_content_type",
    "media_title",
    "media_artist",
    "media_album_name",
    "media_duration",
    "media_position",
    "media_position_updated_at",
)
_CAST_ACTIVE_STATES = ("playing", "paused", "buffering")
_CAST_TRANSPORT_FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NadConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the amplifier entity."""
    async_add_entities([NadMediaPlayer(entry)])


class NadMediaPlayer(MediaPlayerEntity):
    """Represent and control the amplifier."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_device_class = MediaPlayerDeviceClass.RECEIVER
    _attr_supported_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.SELECT_SOURCE
    )

    def __init__(self, entry: NadConfigEntry) -> None:
        """Initialize the entity."""
        self._client: NadClient = entry.runtime_data
        self._cast_entity: str | None = entry.options.get(CONF_CAST_ENTITY)
        self._maximum: float | None = entry.options.get(CONF_MAX_VOLUME)
        self._volume_step: float = entry.options.get(
            CONF_VOLUME_STEP, DEFAULT_VOLUME_STEP
        )
        self._attr_source_list = list(SOURCES)
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="NAD C 338",
            manufacturer="NAD",
            model="C 338",
            sw_version=self._client.state.version,
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe to device updates while the entity is registered."""
        await super().async_added_to_hass()
        self.async_on_remove(self._client.subscribe(self.async_write_ha_state))
        if self._cast_entity:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [self._cast_entity], self._cast_changed
                )
            )

    @staticmethod
    def _cast_picture(state: State | None) -> str | None:
        if state is None or state.state not in _CAST_ACTIVE_STATES:
            return None
        for attribute in ("entity_picture_local", "entity_picture"):
            picture = state.attributes.get(attribute)
            if isinstance(picture, str) and picture:
                return picture
        return None

    def _cast_media(self, attribute: str) -> Any:
        """Return a Cast media attribute while the amplifier is on and Cast is active."""
        state = self._active_cast()
        return state.attributes.get(attribute) if state is not None else None

    def _active_cast(self) -> State | None:
        if (
            not self._cast_entity
            or self._cast_entity == self.entity_id
            or not self.available
            or not self._client.state.power
        ):
            return None
        state = self.hass.states.get(self._cast_entity)
        if state is None or state.state not in _CAST_ACTIVE_STATES:
            return None
        return state

    @callback
    def _cast_changed(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if (
            (old.state if old else None) != (new.state if new else None)
            or self._cast_picture(old) != self._cast_picture(new)
            or (old.attributes.get(ATTR_SUPPORTED_FEATURES) if old else None)
            != (new.attributes.get(ATTR_SUPPORTED_FEATURES) if new else None)
            or any(
                (old.attributes.get(a) if old else None)
                != (new.attributes.get(a) if new else None)
                for a in _CAST_MEDIA_ATTRIBUTES
            )
        ):
            self.async_write_ha_state()

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        """Expose only the active Cast player's supported transport actions."""
        features = self._attr_supported_features
        cast = self._active_cast()
        if cast is not None:
            supported = cast.attributes.get(ATTR_SUPPORTED_FEATURES)
            if isinstance(supported, int) and not isinstance(supported, bool):
                features |= (
                    MediaPlayerEntityFeature(supported) & _CAST_TRANSPORT_FEATURES
                )
        return features

    @property
    def media_content_type(self) -> str | None:
        """Return the Cast media type for Home Assistant's media display."""
        return self._cast_media(ATTR_MEDIA_CONTENT_TYPE)

    @property
    def media_title(self) -> str | None:
        """Return the active Cast title."""
        return self._cast_media("media_title")

    @property
    def media_artist(self) -> str | None:
        """Return the active Cast artist."""
        return self._cast_media("media_artist")

    @property
    def media_album_name(self) -> str | None:
        """Return the active Cast album."""
        return self._cast_media("media_album_name")

    @property
    def media_duration(self) -> int | None:
        """Return the active Cast duration in seconds."""
        return self._cast_media("media_duration")

    @property
    def media_position(self) -> int | None:
        """Return the active Cast position in seconds."""
        return self._cast_media("media_position")

    @property
    def media_position_updated_at(self) -> datetime | None:
        """Return when the Cast position was last reported."""
        return self._cast_media("media_position_updated_at")

    @property
    def entity_picture(self) -> str | None:
        """Return the active Cast entity's image without fetching or copying it."""
        if not self._cast_entity or not self.available or not self._client.state.power:
            return None
        return self._cast_picture(self.hass.states.get(self._cast_entity))

    @property
    def available(self) -> bool:
        """Return whether current power is known and the connection is healthy."""
        return self._client.state.available and self._client.state.power is not None

    @property
    def state(self) -> MediaPlayerState | None:
        """Return power or active Cast playback state."""
        power = self._client.state.power
        if power is None:
            return None
        if not power:
            return MediaPlayerState.OFF
        cast = self._active_cast()
        return MediaPlayerState(cast.state) if cast is not None else MediaPlayerState.ON

    @property
    def volume_level(self) -> float | None:
        """Return volume normalized to the configured maximum."""
        volume = self._client.state.volume
        if volume is None:
            return None
        maximum = self._maximum if self._maximum is not None else MAX_VOLUME
        if maximum == MIN_VOLUME:
            return float(volume >= MIN_VOLUME)
        return min(1.0, max(0.0, (volume - MIN_VOLUME) / (maximum - MIN_VOLUME)))

    @property
    def is_volume_muted(self) -> bool | None:
        """Return the reported mute state."""
        return self._client.state.mute

    @property
    def source(self) -> str | None:
        """Return the reported source, including unknown source names."""
        return self._client.state.source

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Retain reported status even when Home Assistant hides off-state fields."""
        return {
            "amplifier_power": (
                None
                if self._client.state.power is None
                else "on"
                if self._client.state.power
                else "off"
            ),
            "volume_db": self._client.state.volume,
            "amplifier_source": self._client.state.source,
            "amplifier_muted": self._client.state.mute,
            "firmware_version": self._client.state.version,
        }

    async def _execute(self, command: Awaitable[None]) -> None:
        """Surface expected protocol failures to the service caller."""
        try:
            await command
        except (NadConnectionError, NadCommandError) as err:
            raise HomeAssistantError(
                f"{LOG_PREFIX} Unable to control amplifier: {err}"
            ) from err

    async def _cast_action(
        self, service: str, feature: MediaPlayerEntityFeature
    ) -> None:
        cast = self._active_cast()
        if cast is None or not self.supported_features & feature:
            raise ServiceValidationError(
                f"{LOG_PREFIX} Chromecast playback action unavailable: {service}"
            )
        await self.hass.services.async_call(
            "media_player",
            service,
            {ATTR_ENTITY_ID: cast.entity_id},
            blocking=True,
            context=self._context,
        )

    async def async_media_play(self) -> None:
        """Resume playback on the selected Chromecast."""
        await self._cast_action("media_play", MediaPlayerEntityFeature.PLAY)

    async def async_media_pause(self) -> None:
        """Pause playback on the selected Chromecast."""
        await self._cast_action("media_pause", MediaPlayerEntityFeature.PAUSE)

    async def async_media_next_track(self) -> None:
        """Skip to the next track on the selected Chromecast."""
        await self._cast_action("media_next_track", MediaPlayerEntityFeature.NEXT_TRACK)

    async def async_media_previous_track(self) -> None:
        """Return to the previous track on the selected Chromecast."""
        await self._cast_action(
            "media_previous_track", MediaPlayerEntityFeature.PREVIOUS_TRACK
        )

    async def async_turn_on(self) -> None:
        """Turn on the amplifier, applying the configured volume limit."""
        await self._execute(self._client.async_turn_on(self._maximum))

    async def async_turn_off(self) -> None:
        """Put the amplifier in standby."""
        await self._execute(self._client.async_turn_off())

    async def async_set_volume_level(self, volume: float) -> None:
        """Set a normalized volume, scaled to the configured maximum."""
        if (
            not isinstance(volume, (int, float))
            or isinstance(volume, bool)
            or not math.isfinite(volume)
            or not 0 <= volume <= 1
        ):
            raise ServiceValidationError(
                f"{LOG_PREFIX} Volume must be a finite value between 0 and 1"
            )
        maximum = self._maximum if self._maximum is not None else MAX_VOLUME
        volume_db = MIN_VOLUME + volume * (maximum - MIN_VOLUME)
        await self._execute(self._client.async_set_volume(volume_db, self._maximum))

    async def async_volume_up(self) -> None:
        """Increase volume by the configured dB step."""
        await self._execute(
            self._client.async_step_volume(self._volume_step, self._maximum)
        )

    async def async_volume_down(self) -> None:
        """Decrease volume by the configured dB step."""
        await self._execute(
            self._client.async_step_volume(-self._volume_step, self._maximum)
        )

    async def async_mute_volume(self, mute: bool) -> None:
        """Set the amplifier mute state."""
        await self._execute(self._client.async_set_mute(mute))

    async def async_select_source(self, source: str) -> None:
        """Select one of the tested amplifier sources."""
        if source not in SOURCES:
            raise ServiceValidationError(f"{LOG_PREFIX} Unsupported source: {source}")
        await self._execute(self._client.async_select_source(source, self._maximum))
