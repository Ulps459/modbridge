"""Tests for profile models and the profile loader."""

import copy

import pytest
import yaml
from pydantic import ValidationError

from modbridge.profiles.loader import ProfileError, load_profile_file, load_profiles
from modbridge.profiles.model import DataType, Point, Profile

BASE = {
    "id": "test_dev",
    "manufacturer": "Test",
    "model": "X",
    "points": [],
}


def make_profile(*points, **overrides):
    data = copy.deepcopy(BASE)
    data.update(overrides)
    data["points"] = list(points)
    return Profile.model_validate(data)


def pt(**kw):
    base = {"id": "p", "name": "P", "register": "holding", "address": 0, "type": "uint16"}
    base.update(kw)
    return base


BIT0 = {0: {"id": "b0", "name": "B0"}}


def test_defaults():
    d = make_profile().defaults
    assert (d.port, d.unit_id, d.address_base) == (502, 1, 0)
    assert (d.byte_order, d.word_order) == ("big", "big")
    assert (d.max_block, d.gap_tolerance) == (100, 5)


def test_point_defaults():
    p = Point.model_validate(pt())
    assert p.access == "r"
    assert p.poll == "normal"
    assert p.scale == 1.0 and p.offset == 0.0


def test_todo_address_is_valid_but_inactive():
    prof = make_profile(pt(id="a", address="TODO"), pt(id="b", address=3))
    assert [p.id for p in prof.todo_points] == ["a"]
    assert [p.id for p in prof.active_points] == ["b"]
    assert prof.points[0].is_todo


@pytest.mark.parametrize(
    ("dtype", "count"),
    [
        ("bool", 1),
        ("uint16", 1),
        ("int16", 1),
        ("bitfield", 1),
        ("uint32", 2),
        ("int32", 2),
        ("float32", 2),
        ("uint64", 4),
        ("int64", 4),
    ],
)
def test_register_count(dtype, count):
    extra = {"bits": BIT0} if dtype == "bitfield" else {}
    assert Point.model_validate(pt(type=dtype, **extra)).register_count == count


def test_string_register_count():
    assert Point.model_validate(pt(type="string", length=8)).register_count == 8


def test_protocol_address():
    p = Point.model_validate(pt(address=40001))
    assert p.protocol_address(1) == 40000
    assert p.protocol_address(0) == 40001


def test_address_below_base_rejected():
    with pytest.raises(ValidationError, match="address_base"):
        make_profile(pt(address=0), defaults={"address_base": 1})


@pytest.mark.parametrize(
    ("kwargs", "msg"),
    [
        ({"address": None}, "address"),
        ({"address": -1}, "negativ"),
        ({"type": None}, "type"),
        ({"register": "coil", "type": "uint16"}, "nur type 'bool'"),
        ({"register": "discrete_input", "type": "int32"}, "nur type 'bool'"),
        ({"type": "string"}, "length"),
        ({"type": "uint16", "length": 2}, "length"),
        ({"type": "bitfield"}, "bits"),
        ({"type": "uint16", "bits": BIT0}, "bits"),
        ({"type": "bitfield", "bits": {16: {"id": "b", "name": "B"}}}, "0..15"),
        ({"type": "float32", "options": {0: "a"}}, "options"),
        ({"type": "string", "length": 2, "scale": 0.1}, "scale"),
        ({"type": "bool", "offset": 1}, "scale"),
        ({"scale": 0}, "scale"),
        ({"register": "input", "access": "rw", "write": {"min": 0, "max": 1}}, "nicht schreibbar"),
        ({"access": "rw"}, "write.allowed"),
        ({"access": "rw", "write": {"readback": True}}, "write.allowed"),
        ({"write": {"min": 0, "max": 1}}, "access 'rw'"),
        ({"access": "rw", "write": {"allowed": [1], "min": 0, "max": 2}}, "nicht beides"),
        ({"access": "rw", "write": {"min": 0}}, "beide"),
        ({"access": "rw", "write": {"min": 5, "max": 1}}, "größer"),
        ({"access": "rw", "write": {"allowed": []}}, "leer"),
        ({"access": "rw", "options": {0: "Aus"}, "write": {"allowed": [0, 1]}}, "ohne 'options'"),
        ({"ha_component": "number"}, "access 'rw'"),
        ({"access": "rw", "write": {"allowed": [0]}, "ha_component": "select"}, "options"),
        ({"state_class": "foo"}, "state_class"),
        ({"register": "foo"}, "register"),
        ({"type": "float128"}, "type"),
        ({"type": "int8", "access": "rw", "write": {"min": 0, "max": 1}}, "nur lesbar"),
        ({"entity_category": "config"}, "schreibbaren"),
        ({"entity_category": "other"}, "entity_category"),
        ({"device_info": "sw_version"}, "Textpunkten"),
        ({"device_info": "name", "type": "string", "length": 2}, "device_info"),
        ({"id": "Mit Leerzeichen"}, "id"),
        ({"unknown_key": 1}, "unknown_key"),
        ({"sunspec_model": 103}, "SunSpec"),
        ({"sunspec_model": 103, "field": "W"}, "SunSpec"),  # has a fixed address too
    ],
)
def test_invalid_points(kwargs, msg):
    with pytest.raises(ValidationError, match=msg):
        Point.model_validate(pt(**kwargs))


def test_bitfield_not_writable():
    with pytest.raises(ValidationError, match="Bitfelder"):
        Point.model_validate(pt(type="bitfield", access="rw", bits=BIT0))


def test_sunspec_point_valid():
    p = Point.model_validate(
        {"id": "w", "name": "Leistung", "register": "holding", "sunspec_model": 103, "field": "W"}
    )
    assert p.is_sunspec and p.type is None and not p.is_todo


def test_rw_bool_without_write_spec_is_ok():
    p = Point.model_validate(pt(register="coil", type="bool", access="rw"))
    assert p.effective_ha_component() == "switch"


def test_rw_enum_with_options():
    p = Point.model_validate(
        pt(access="rw", options={0: "Aus", 1: "Auto"}, write={"allowed": [0, 1]})
    )
    assert p.effective_ha_component() == "select"
    assert p.write.readback is True and p.write.confirm is False


def test_write_rate_limit_duration():
    p = Point.model_validate(pt(access="rw", write={"min": 0, "max": 10, "rate_limit": "30s"}))
    assert p.write.rate_limit == 30.0


@pytest.mark.parametrize(
    ("kwargs", "component"),
    [
        ({}, "sensor"),
        ({"type": "float32"}, "sensor"),
        ({"register": "discrete_input", "type": "bool"}, "binary_sensor"),
        ({"type": "bool"}, "binary_sensor"),
        ({"access": "rw", "write": {"min": 0, "max": 5}}, "number"),
        ({"type": "string", "length": 4, "access": "rw"}, "text"),
        ({"type": "bitfield", "bits": BIT0}, None),
        ({"ha_component": "sensor", "type": "bool"}, "sensor"),
    ],
)
def test_effective_ha_component(kwargs, component):
    assert Point.model_validate(pt(**kwargs)).effective_ha_component() == component


def test_duplicate_point_ids():
    with pytest.raises(ValidationError, match="doppelt"):
        make_profile(pt(id="a"), pt(id="a", address=1))


def test_duplicate_bit_id_vs_point_id():
    with pytest.raises(ValidationError, match="doppelt"):
        make_profile(
            pt(id="a"),
            pt(id="f", address=1, type="bitfield", bits={0: {"id": "a", "name": "A"}}),
        )


def test_option_keys_from_yaml_are_ints():
    text = "id: p\nname: P\nregister: holding\naddress: 0\ntype: uint16\noptions: {0: Aus, 1: An}\n"
    p = Point.model_validate(yaml.safe_load(text))
    assert p.options == {0: "Aus", 1: "An"}
    assert p.type is DataType.UINT16


def test_max_block_limit():
    with pytest.raises(ValidationError):
        make_profile(defaults={"max_block": 126})


# --- loader -----------------------------------------------------------------


def write_profile(path, profile_id, model="M"):
    data = {"profile": {"id": profile_id, "manufacturer": "T", "model": model, "points": [pt()]}}
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def test_load_profiles_override_and_errors(tmp_path):
    bundled, user = tmp_path / "bundled", tmp_path / "user"
    bundled.mkdir()
    user.mkdir()
    write_profile(bundled / "a.yaml", "a", model="bundled")
    write_profile(bundled / "b.yaml", "b")
    write_profile(bundled / "_template.yaml", "tpl")
    write_profile(user / "a_custom.yaml", "a", model="user")
    (user / "broken.yaml").write_text("profile: {id: x}", encoding="utf-8")

    lib = load_profiles([bundled, user, tmp_path / "missing"])
    assert set(lib.profiles) == {"a", "b"}
    assert lib.get("a").model == "user"
    assert lib.sources["a"] == user / "a_custom.yaml"
    assert list(lib.errors) == [user / "broken.yaml"]
    assert "ungültig" in lib.errors[user / "broken.yaml"]


def test_load_profiles_quiet_keeps_the_notes_out_of_the_log(tmp_path, caplog):
    """The web UI reloads the library on many requests - notes belong to the start only."""
    bundled, user = tmp_path / "bundled", tmp_path / "user"
    bundled.mkdir()
    user.mkdir()
    write_profile(bundled / "a.yaml", "a")
    write_profile(user / "a.yaml", "a", model="user")
    (user / "broken.yaml").write_text("profile: {id: x}", encoding="utf-8")

    with caplog.at_level("INFO", logger="modbridge.profiles.loader"):
        load_profiles([bundled, user])
    assert any("überschreibt" in r.getMessage() for r in caplog.records)

    caplog.clear()
    with caplog.at_level("INFO", logger="modbridge.profiles.loader"):
        lib = load_profiles([bundled, user], quiet=True)
    assert lib.get("a").model == "user"
    # a faulty profile is still reported
    assert [r.levelname for r in caplog.records] == ["ERROR"]


def test_load_profile_file_yaml_error(tmp_path):
    f = tmp_path / "x.yaml"
    f.write_text("profile: [", encoding="utf-8")
    with pytest.raises(ProfileError, match="YAML"):
        load_profile_file(f)


# --- bundled library ----------------------------------------------------------


def test_bundled_profiles_are_valid():
    from modbridge.profiles.loader import BUNDLED_PROFILE_DIR

    lib = load_profiles([BUNDLED_PROFILE_DIR])
    assert lib.errors == {}
    assert "demo_heatpump" in lib.profiles


def test_template_is_valid():
    from modbridge.profiles.loader import BUNDLED_PROFILE_DIR

    tpl = load_profile_file(BUNDLED_PROFILE_DIR / "_template.yaml")
    assert tpl.active_points == []  # only TODO / SunSpec placeholders
