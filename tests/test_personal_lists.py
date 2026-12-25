import stat

import pytest

from tg_inbox.personal_lists import PersonalLists


def test_lists_items_and_completion_survive_restart(tmp_path):
    path = tmp_path / "personal.sqlite3"
    store = PersonalLists(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    first = store.create_list("  Покупки  ")
    second = store.create_list("Путешествие")
    milk = store.add_item(first["id"], "Молоко")
    bread = store.add_item(first["id"], "Хлеб")
    store.add_item(second["id"], "Паспорт")
    assert store.set_item_done(milk["id"], True)["done"] is True

    reopened = PersonalLists(path)
    assert [row["title"] for row in reopened.get_lists()] == ["Покупки", "Путешествие"]
    items = reopened.get_list(first["id"])["items"]
    assert [(item["text"], item["done"], item["position"]) for item in items] == [
        ("Молоко", True, 0), ("Хлеб", False, 1)
    ]
    assert reopened.set_item_done(milk["id"], False)["done"] is False
    assert reopened.get_list(second["id"])["items"][0]["position"] == 0
    assert bread["list_id"] == first["id"]


def test_validation_and_missing_records(tmp_path):
    store = PersonalLists(tmp_path / "personal.sqlite3")
    for value in (None, "  ", 123, "x" * 1001):
        with pytest.raises(ValueError):
            store.create_list(value)
    list_id = store.create_list("List")["id"]
    for value in (None, "", 42, "x" * 1001):
        with pytest.raises(ValueError):
            store.add_item(list_id, value)
    for value in (0, -1, True, "1"):
        with pytest.raises(ValueError):
            store.get_list(value)
    assert store.get_list(999) is None
    with pytest.raises(LookupError):
        store.add_item(999, "Item")
    item = store.add_item(list_id, "Item")
    with pytest.raises(ValueError):
        store.set_item_done(item["id"], 1)
    with pytest.raises(LookupError):
        store.set_item_done(999, True)
