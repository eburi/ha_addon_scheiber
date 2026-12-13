"""Behaviour added in 7.6.0, driven by the capture excerpts."""

import logging
from unittest.mock import MagicMock

import can

from scheiber.air_switch import (
    HOLD_THRESHOLD_SECONDS,
    AirSwitchDevice,
)
from scheiber.bloc9 import Bloc9Device
from scheiber.gateway import GatewayDevice, NmeaRelayStatus
from scheiber.system import ScheiberSystem
from scheiber.tests.capture_files import capture


class FakeTimer:
    """Stands in for threading.Timer: the test decides when it fires."""

    def __init__(self, interval, function):
        self.interval = interval
        self.function = function
        self.cancelled = False

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


def _route(system, frames, clock=None):
    for msg in frames:
        if clock is not None:
            clock["now"] = msg.timestamp
        system._on_can_message(msg)


class TestLearnSession:
    def _device(self):
        device = Bloc9Device(
            device_id=1,
            can_bus=MagicMock(),
            switches_config={
                "s1": {"name": "Pump", "entity_id": "pump"},
                "s2": {"name": "Deck", "entity_id": "deck"},
            },
        )
        return device

    def test_outputs_hold_their_state_through_the_blink(self):
        device = self._device()
        pump, deck = device.get_switches()
        changes = {"pump": [], "deck": []}
        loads = {"pump": [], "deck": []}
        pump.subscribe(lambda state: changes["pump"].append(state["state"]))
        deck.subscribe(lambda state: changes["deck"].append(state["state"]))
        pump.subscribe_load(lambda load: loads["pump"].append(load))
        deck.subscribe_load(lambda load: loads["deck"].append(load))

        session = [
            m
            for m in capture("bloc9-learn-session.txt")
            if (m.arbitration_id & 0xFFFF) == 0x0688
        ]
        system = ScheiberSystem(can_bus=MagicMock(), devices=[device])
        end_of_blink = next(
            i
            for i, m in enumerate(session)
            if m.arbitration_id == 0x02160688
            and not m.is_remote_frame
            and bytes(m.data) == bytes(8)
        )
        _route(system, session[:end_of_blink])

        # 0349/0241/0149/0141 halves for a minute: nothing flapped.
        assert changes == {"pump": [], "deck": []}
        assert loads == {"pump": [], "deck": []}
        assert pump.get_state() is False and deck.get_state() is False

        _route(system, session[end_of_blink:])
        # After the session: the first real status switches both on, with load.
        assert changes == {"pump": [True], "deck": [True]}
        assert loads == {"pump": [True], "deck": [True]}

    def test_remote_frames_in_the_session_are_not_decoded(self, caplog):
        device = self._device()
        system = ScheiberSystem(can_bus=MagicMock(), devices=[device])
        with caplog.at_level(logging.WARNING):
            _route(system, capture("bloc9-learn-session.txt"))
        assert "too short" not in caplog.text
        assert "Unknown CAN ID" not in caplog.text


class TestAirSwitchPressAndHold:
    def _device(self, identity):
        device = AirSwitchDevice(
            device_id=int(identity, 16),
            can_bus=MagicMock(),
            config={
                "identity": identity,
                "buttons": {str(i): {"name": f"B{i}"} for i in range(1, 5)},
            },
            logger=logging.getLogger("test.air_switch"),
        )
        clock = {"now": 0.0}
        timers = []

        def timer_factory(interval, function):
            timer = FakeTimer(interval, function)
            timers.append(timer)
            return timer

        events = []
        for button in device.get_air_switch_buttons():
            button._clock = lambda: clock["now"]
            button._timer_factory = timer_factory
            button.subscribe(
                lambda event, index=button.button_index: events.append(
                    (index, event["event_type"])
                )
            )
        return device, clock, timers, events

    def _play(self, device, clock, timers, frames):
        """Feed frames; fire a pending hold timer when its time has come."""
        for msg in frames:
            for timer in list(timers):
                if not timer.cancelled and timer.fired_at <= msg.timestamp:
                    clock["now"] = timer.fired_at
                    timer.cancelled = True
                    timer.function()
            clock["now"] = msg.timestamp
            device.process_message(msg)
            for timer in timers:
                if not hasattr(timer, "fired_at"):
                    timer.fired_at = msg.timestamp + timer.interval

    def test_short_presses_fire_on_release(self):
        device, clock, timers, events = self._device("544D9B")
        frames = [
            m
            for m in capture("airswitch-press-echo-lamp.txt")
            if (m.arbitration_id >> 16) == 0x0400
        ]
        self._play(device, clock, timers, frames)
        presses = [event for event in events if event[1] == "press"]
        shorts = [event for event in events if event[1] == "short_press"]
        assert len(presses) == 8
        assert [index for index, _ in shorts] == [index for index, _ in presses]
        assert not [event for event in events if event[1] == "long_press"]

    def test_a_module_toggles_after_the_release(self):
        # The reason short_press comes on the release: every output a press
        # switched on (the echoed presses) follows the release frame.
        # Contact 1 here switches three outputs off already on the press.
        frames = capture("airswitch-press-echo-lamp.txt")
        last_release = None
        echoed = False
        checked = 0
        for msg in frames:
            family = msg.arbitration_id >> 16
            if family == 0x0400:
                if msg.data[4] & 0x80:
                    last_release, echoed = None, False
                else:
                    last_release = msg.timestamp
            elif family == 0x0408:
                echoed = True
            elif family in (0x0216, 0x0218, 0x021A) and echoed:
                assert last_release is not None
                checked += 1
        assert checked == 5

    def test_hold_fires_long_press_and_no_short_press(self):
        device, clock, timers, events = self._device("54451F")
        frames = capture("airswitch-hold-dims.txt")
        self._play(device, clock, timers, frames)
        assert events == [(2, "press"), (2, "long_press")]

    def test_hold_threshold_precedes_the_first_dim_step(self):
        frames = capture("airswitch-hold-dims.txt")
        pressed_at = frames[0].timestamp
        first_ramp = next(m for m in frames if (m.arbitration_id >> 16) == 0x021A)
        assert first_ramp.timestamp - pressed_at > HOLD_THRESHOLD_SECONDS - 0.1
        assert HOLD_THRESHOLD_SECONDS < 0.7


class TestGatewayRelay:
    def _gateway(self):
        clock = {"now": 0.0}
        gateway = GatewayDevice(
            device_id=0, can_bus=MagicMock(), clock=lambda: clock["now"]
        )
        states = []
        gateway.relay.subscribe(states.append)
        return gateway, clock, states

    def test_relay_goes_off_after_the_service_poll(self, caplog):
        gateway, clock, states = self._gateway()
        system = ScheiberSystem(can_bus=MagicMock(), devices=[gateway])
        frames = capture("gateway-service-poll-stops-relay.txt")
        with caplog.at_level(logging.WARNING):
            _route(system, frames, clock)

        assert states == [True, False]
        assert gateway.relay.is_on() is False
        assert "096C" in caplog.text
        assert "Unknown CAN ID" not in caplog.text

    def test_relay_stays_on_until_the_timeout(self):
        gateway, clock, states = self._gateway()
        frames = capture("gateway-service-poll-stops-relay.txt")
        last_relay = max(
            m.timestamp for m in frames if (m.arbitration_id >> 16) == 0x0E60
        )
        first_relay = min(
            m.timestamp for m in frames if (m.arbitration_id >> 16) == 0x0E60
        )
        for msg in frames:
            clock["now"] = msg.timestamp
            gateway.process_message(msg)
            if msg.timestamp < first_relay:
                assert gateway.relay.is_on() is None
            elif msg.timestamp - last_relay < NmeaRelayStatus.RELAY_TIMEOUT_SECONDS:
                assert gateway.relay.is_on() is True
        assert gateway.relay.is_on() is False

    def test_silent_gateway_is_unknown(self):
        gateway, clock, states = self._gateway()
        for msg in capture("gateway-service-poll-stops-relay.txt")[:12]:
            clock["now"] = msg.timestamp
            gateway.process_message(msg)
        assert gateway.relay.is_on() is True
        gateway.check_timeouts(clock["now"] + 30)
        assert gateway.relay.is_on() is None

    def test_signature_of_the_gateway(self):
        gateway, clock, _ = self._gateway()
        for msg in capture("gateway-service-poll-stops-relay.txt"):
            gateway.process_message(msg)
        assert gateway.configuration_signature.value == "120128FC"


class TestSystemLogs:
    def test_known_families_are_not_logged_as_unknown(self, caplog):
        system = ScheiberSystem(can_bus=MagicMock(), devices=[])
        with caplog.at_level(logging.DEBUG):
            for name in (
                "can-sd-bridge-swap.txt",
                "bindings-query.txt",
                "bloc9-config-read-write.txt",
                "generator-start.txt",
            ):
                _route(system, capture(name))
        assert "Unknown CAN ID" not in caplog.text
        assert "can_sd_status" in caplog.text
        assert "clock" in caplog.text

    def test_a_truly_unknown_identifier_is_still_logged(self, caplog):
        system = ScheiberSystem(can_bus=MagicMock(), devices=[])
        with caplog.at_level(logging.WARNING):
            system._on_can_message(can.Message(arbitration_id=0x07770688, data=b"\x01"))
        assert "Unknown CAN ID: 0x07770688" in caplog.text

    def test_display_alarm_is_logged_at_info_with_its_code(self, caplog):
        system = ScheiberSystem(can_bus=MagicMock(), devices=[])
        with caplog.at_level(logging.INFO):
            _route(system, capture("display-alarm-0012.txt"))
        lines = [r for r in caplog.records if "Display alarm" in r.getMessage()]
        assert len(lines) == 10
        assert {r.levelno for r in lines} == {logging.INFO}
        assert "Display alarm code 0x000C raised" in lines[0].getMessage()
        assert "Display alarm code 0x000C cleared" in lines[1].getMessage()

    def test_status_polls_of_a_tool_do_not_change_outputs(self):
        device = Bloc9Device(
            device_id=10,
            can_bus=MagicMock(),
            lights_config={"s5": {"name": "Spare", "entity_id": "spare"}},
        )
        spare = device.get_lights()[0]
        changes = []
        spare.subscribe(changes.append)
        system = ScheiberSystem(can_bus=MagicMock(), devices=[device])
        frames = capture("bloc9-config-read-write.txt")
        assert any(m.is_remote_frame and m.arbitration_id == 0x021A06D0 for m in frames)
        _route(system, frames)
        # The S5 test switched it on and off; the polls in between are not data.
        assert [c["state"] for c in changes] == [True, False]


def test_relay_goes_unknown_on_a_silent_bus():
    """The timeout tick runs without frames: a dead bus is not 'running'."""
    import time

    clock = {"now": 0.0}
    gateway = GatewayDevice(
        device_id=0, can_bus=MagicMock(), clock=lambda: clock["now"]
    )
    bus = MagicMock()
    system = ScheiberSystem(can_bus=bus, devices=[gateway])
    system.start()
    try:
        system._on_can_message(
            can.Message(
                arbitration_id=0x0E602380, data=bytes.fromhex("000A020105FFFFFF")
            )
        )
        system._on_can_message(
            can.Message(arbitration_id=0x00002380, data=bytes.fromhex("08120128FC"))
        )
        assert gateway.relay.is_on() is True
        clock["now"] = 60.0  # then nothing arrives at all
        for _ in range(30):
            if gateway.relay.is_on() is None:
                break
            time.sleep(0.1)
        assert gateway.relay.is_on() is None
    finally:
        system.stop()
