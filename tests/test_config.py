"""
Tests for netscope.app.config (TASK-035).

Fully offline: uses pytest's tmp_path fixture for any file-based test,
never touches ~/.netscope/config.toml.
"""

from __future__ import annotations

import pytest

from netscope.app.config import _KNOWN_FIELDS, _VALIDATORS, ConfigError, NetScopeConfig, load_config, validate_config_data

# ---------------------------------------------------------------------------
# Zero required configuration
# ---------------------------------------------------------------------------


def test_missing_config_file_returns_built_in_defaults(tmp_path):
    missing_path = tmp_path / "does-not-exist.toml"
    config = load_config(missing_path)
    assert config == NetScopeConfig()


def test_default_config_has_sensible_built_in_values():
    config = NetScopeConfig()
    assert config.public_dns_target == "1.1.1.1"
    assert config.dns_lookup_domain == "example.com"
    assert config.public_cdn_url == "https://www.cloudflare.com/"
    assert config.gateway is None


# ---------------------------------------------------------------------------
# Loading from a real TOML file
# ---------------------------------------------------------------------------


def test_load_config_reads_values_from_toml(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        'public_dns_target = "8.8.8.8"\n'
        'dns_lookup_domain = "netscope.example"\n'
        'public_cdn_url = "https://cdn.example.com/"\n'
        'gateway = "192.168.1.1"\n'
    )
    config = load_config(path)
    assert config.public_dns_target == "8.8.8.8"
    assert config.dns_lookup_domain == "netscope.example"
    assert config.public_cdn_url == "https://cdn.example.com/"
    assert config.gateway == "192.168.1.1"


def test_load_config_with_a_partial_file_keeps_defaults_for_missing_keys(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('gateway = "10.0.0.1"\n')
    config = load_config(path)
    assert config.gateway == "10.0.0.1"
    assert config.public_dns_target == "1.1.1.1"  # untouched default
    assert config.dns_lookup_domain == "example.com"  # untouched default


def test_load_config_with_an_empty_file_returns_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("")
    config = load_config(path)
    assert config == NetScopeConfig()


# ---------------------------------------------------------------------------
# Unknown keys are ignored, not fatal
# ---------------------------------------------------------------------------


def test_load_config_ignores_unknown_keys_rather_than_raising(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('public_dns_target = "8.8.8.8"\nsome_future_unknown_key = "whatever"\n')
    config = load_config(path)  # must not raise
    assert config.public_dns_target == "8.8.8.8"


def test_load_config_with_only_unknown_keys_returns_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("totally_unrecognized = 123\n")
    config = load_config(path)
    assert config == NetScopeConfig()


# ---------------------------------------------------------------------------
# No global/singleton state
# ---------------------------------------------------------------------------


def test_two_separately_loaded_configs_are_independent_objects(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('gateway = "10.0.0.1"\n')
    a = load_config(path)
    b = load_config(path)
    assert a == b
    assert a is not b


def test_mutating_one_loaded_config_does_not_affect_another(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('gateway = "10.0.0.1"\n')
    a = load_config(path)
    b = load_config(path)
    a.gateway = "192.168.0.1"
    assert b.gateway == "10.0.0.1"


# ---------------------------------------------------------------------------
# Bandwidth defaults (v0.3)
# ---------------------------------------------------------------------------


def test_default_config_has_bandwidth_defaults():
    config = NetScopeConfig()
    assert config.bandwidth_url == "https://speed.cloudflare.com/__down?bytes=104857600"
    assert config.bandwidth_seconds == 6.0


def test_bandwidth_keys_load_from_toml(tmp_path):
    config_file = tmp_path / "config.toml"
    config_file.write_text('bandwidth_url = "https://x.example/down"\nbandwidth_seconds = 3.0\n', encoding="utf-8")

    config = load_config(config_file)

    assert config.bandwidth_url == "https://x.example/down"
    assert config.bandwidth_seconds == 3.0


# ---------------------------------------------------------------------------
# ASN ownership keys (v0.14)
# ---------------------------------------------------------------------------


def test_default_config_has_no_asn_database_override():
    config = NetScopeConfig()
    assert config.asn_db_path is None


def test_asn_db_path_loads_from_toml(tmp_path):
    config_file = tmp_path / "config.toml"
    config_file.write_text('asn_db_path = "/opt/databases/GeoLite2-ASN.mmdb"\n', encoding="utf-8")

    config = load_config(config_file)

    assert config.asn_db_path == "/opt/databases/GeoLite2-ASN.mmdb"


# ---------------------------------------------------------------------------
# v0.24: known keys are validated -- every problem named at once
# ---------------------------------------------------------------------------


def _write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("toml", "fragment"),
    [
        ('bandwidth_seconds = "fast"', "bandwidth_seconds must be a positive number"),
        ("bandwidth_seconds = 0", "bandwidth_seconds must be a positive number"),
        ("bandwidth_seconds = true", "bandwidth_seconds must be a positive number"),  # TOML booleans are not numbers
        ("gateway = 192", "gateway must be a non-empty string"),
        ('public_dns_target = "   "', "public_dns_target must be a non-empty string"),
        ('home_ip = "my house"', "home_ip must be an IP address"),
        ("home_latitude = 120.0\nhome_longitude = 10.0", "home_latitude must be a number between -90 and 90"),
        ("home_latitude = 10.0\nhome_longitude = -200", "home_longitude must be a number between -180 and 180"),
        ("home_latitude = 51.5", "must be set together"),
    ],
)
def test_invalid_values_raise_config_error_naming_the_key(tmp_path, toml, fragment):
    with pytest.raises(ConfigError) as caught:
        load_config(_write(tmp_path, toml))
    assert fragment in str(caught.value)


def test_every_problem_is_reported_in_one_pass(tmp_path):
    with pytest.raises(ConfigError) as caught:
        load_config(_write(tmp_path, 'bandwidth_seconds = "x"\nhome_ip = "nope"\n'))
    assert len(caught.value.problems) == 2


def test_unparsable_toml_is_a_config_error_not_a_traceback(tmp_path):
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(_write(tmp_path, "gateway = [unclosed\n"))


def test_valid_values_are_normalized(tmp_path):
    config = load_config(_write(tmp_path, 'gateway = "  192.168.1.1  "\nbandwidth_seconds = 10\nhome_latitude = 35\nhome_longitude = 51\n'))
    assert config.gateway == "192.168.1.1"
    assert config.bandwidth_seconds == 10.0 and isinstance(config.bandwidth_seconds, float)
    assert isinstance(config.home_latitude, float) and isinstance(config.home_longitude, float)


def test_unknown_keys_are_still_ignored_not_rejected():
    assert validate_config_data({"gatway": "typo, named by the doctor"}) == []


def test_every_config_field_has_a_validator():
    """A new NetScopeConfig field must not ship unvalidated."""
    assert set(_VALIDATORS) == set(_KNOWN_FIELDS) == set(NetScopeConfig.__dataclass_fields__)
