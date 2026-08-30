from dictospeak import keys


def test_parse_gvariant_list():
    raw = "['/org/a/custom0/', '/org/a/custom1/']"
    assert keys._parse_gvariant_list(raw) == ["/org/a/custom0/", "/org/a/custom1/"]


def test_parse_empty_gvariant_list():
    assert keys._parse_gvariant_list("@as []") == []


def test_to_gvariant_list_roundtrips():
    items = ["<Super>space", "XF86Keyboard"]
    assert keys._parse_gvariant_list(keys._to_gvariant_list(items)) == items


def test_next_free_path_skips_used_slots():
    taken = [f"{keys.BASE_PATH}/custom0/", f"{keys.BASE_PATH}/custom1/"]
    assert keys._next_free_path(taken) == f"{keys.BASE_PATH}/custom2/"


def test_next_free_path_fills_a_gap():
    taken = [f"{keys.BASE_PATH}/custom0/", f"{keys.BASE_PATH}/custom2/"]
    assert keys._next_free_path(taken) == f"{keys.BASE_PATH}/custom1/"


def test_next_free_path_on_empty_list():
    assert keys._next_free_path([]) == f"{keys.BASE_PATH}/custom0/"
