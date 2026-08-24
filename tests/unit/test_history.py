from elgin_control.history import ActivityStore


def test_observe_state_records_only_meaningful_changes(tmp_path) -> None:
    store = ActivityStore(tmp_path / "history.db")
    initial = {
        "power": False,
        "target_temperature": 23,
        "room_temperature": 25,
        "mode": "cool",
        "fan_mode": "auto",
    }

    store.observe_state("device-1", "Quarto", initial)
    store.observe_state("device-1", "Quarto", initial)
    changed = {**initial, "power": True}
    store.observe_state("device-1", "Quarto", changed)

    events = store.list_events("device-1")
    assert len(events) == 2
    assert events[0]["summary"] == "Aparelho ligado"
    assert events[1]["summary"] == "Estado inicial registrado"


def test_device_alias_is_persisted(tmp_path) -> None:
    store = ActivityStore(tmp_path / "activity.db")

    store.set_device_alias("smartthings:light-1", "Luz da sala")

    assert store.list_device_aliases() == {
        "smartthings:light-1": "Luz da sala"
    }
