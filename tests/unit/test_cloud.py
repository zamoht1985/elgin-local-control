import hashlib

from elgin_control.cloud import AES_INITIAL_VECTOR, AuxCloudClient, _encrypt_login_body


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
