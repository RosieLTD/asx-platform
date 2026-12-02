import pytest

from asxp import registry


def test_real_registry_loads_and_validates():
    sources = registry.load_registry()
    assert len(sources) >= 5


def test_restricted_source_is_blocked():
    sources = registry.load_registry()
    with pytest.raises(PermissionError):
        registry.require_ingestible(sources, "x_api")


def test_open_source_is_allowed():
    sources = registry.load_registry()
    assert registry.require_ingestible(sources, "dummy")["id"] == "dummy"


def test_unknown_source_raises():
    sources = registry.load_registry()
    with pytest.raises(KeyError):
        registry.require_ingestible(sources, "nope")


def test_missing_field_fails_validation():
    with pytest.raises(ValueError):
        registry.validate([{"id": "a"}])


def test_duplicate_ids_fail_validation():
    s = {
        "id": "a", "name": "n", "owner": "o", "access_method": "m",
        "licence_status": "open", "personal_use": True,
        "frequency": "daily", "url": "u",
    }
    with pytest.raises(ValueError):
        registry.validate([s, dict(s)])


def test_bad_licence_status_fails_validation():
    s = {
        "id": "a", "name": "n", "owner": "o", "access_method": "m",
        "licence_status": "whatever", "personal_use": True,
        "frequency": "daily", "url": "u",
    }
    with pytest.raises(ValueError):
        registry.validate([s])
