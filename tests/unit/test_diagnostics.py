import pytest

from elgin_control.diagnostics import _discovery_packet, validate_ip


def test_discovery_packet_shape_and_checksum() -> None:
    packet = _discovery_packet("192.168.68.73", 54321)
    assert len(packet) == 48
    assert packet[0x18:0x1C] == bytes((192, 168, 68, 73))
    assert packet[0x1C:0x1E] == (54321).to_bytes(2, "little")
    assert packet[0x26] == 0x06
    stored = int.from_bytes(packet[0x20:0x22], "little")
    blanked = bytearray(packet)
    blanked[0x20:0x22] = b"\x00\x00"
    assert stored == (0xBEAF + sum(blanked)) & 0xFFFF


def test_validate_ip() -> None:
    assert validate_ip("192.168.68.52") == "192.168.68.52"
    with pytest.raises(ValueError):
        validate_ip("not-an-ip")


def test_reported_checksum_is_not_counted_twice() -> None:
    packet = _discovery_packet("10.0.0.2", 1234)
    stored = int.from_bytes(packet[0x20:0x22], "little")
    payload = bytearray(packet)
    payload[0x20:0x22] = b"\0\0"
    assert stored == (0xBEAF + sum(payload)) & 0xFFFF
