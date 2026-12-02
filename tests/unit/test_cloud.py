import hashlib

import pytest

from elgin_control.cloud import (
    AES_INITIAL_VECTOR,
    AuxCloudClient,
    AuxCloudError,
    CloudDevice,
    _encrypt_login_body,
)


def test_login_encryption_is_block_aligned_and_not_plaintext() -> None:
    data = b'{"email":"8153"}'
    key = hashlib.md5(b"test-key").digest()
    encrypted = _encrypt_login_body(key, data)
    assert len(encrypted) % 16 == 0
    assert data not in encrypted
    assert len(AES_INITIAL_VECTOR) == 16


def test_normalize_known_ac_state() -> None:
    state = AuxCloudClient.normalize_ac_state(
        {"pwr": 1, "temp": 235, "ac_mode": 0, "ac_mark": 1}
    )
    assert state["power"] is True
    assert state["target_temperature"] == 23.5
    assert state["mode"] == "cool"
    assert state["fan_mode"] == "low"


def test_normalize_supported_feature_state() -> None:
    state = AuxCloudClient.normalize_ac_state(
        {
            "scrdisp": 1,
            "ac_slp": 1,
            "ecomode": 0,
            "ac_health": 1,
            "mldprf": 1,
        }
    )

    assert state["display"] is True
    assert state["sleep"] is True
    assert state["eco"] is False
    assert state["ionizer"] is True
    assert state["mildew"] is True


def test_only_reported_aux_features_are_offered() -> None:
    state = AuxCloudClient.normalize_ac_state(
        {"ac_mode": 0, "ac_mark": 7, "ac_clean": 0, "ac_vdir": 1, "ac_hdir": None},
        "28620000",
    )
    assert state["supported_features"] == ["self_clean", "vertical_swing"]
    assert state["self_clean"] is False
    assert state["horizontal_swing"] is None
    assert state["power"] is None
    assert state["fan_mode"] == "mediumHigh"
    assert "mediumLow" in state["supported_fan_modes"]
    assert "auto" not in state["supported_modes"]


def test_select_device_uses_requested_endpoint() -> None:
    first = CloudDevice("device-1", "Quarto", None, None, {})
    second = CloudDevice("device-2", "Suíte", None, None, {})

    selected = AuxCloudClient._select_device([first, second], "device-2")

    assert selected is second


def test_select_device_requires_id_when_multiple_exist() -> None:
    devices = [
        CloudDevice("device-1", "Quarto", None, None, {}),
        CloudDevice("device-2", "Suíte", None, None, {}),
    ]

    with pytest.raises(AuxCloudError) as error:
        AuxCloudClient._select_device(devices, None)

    assert error.value.status == "ambiguous_device"
