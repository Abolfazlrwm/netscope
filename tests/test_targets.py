"""
tests.test_targets

core.targets (v0.24): the pure host/port parsing every layer of the
check pipeline shares. No I/O anywhere -- these are string tests.
"""

from __future__ import annotations

import pytest

from netscope.core.targets import DEFAULT_SERVICE_PORT, format_host_port, host_of, split_host_port


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("example.com", ("example.com", DEFAULT_SERVICE_PORT)),
        ("  example.com  ", ("example.com", DEFAULT_SERVICE_PORT)),
        ("example.com:8443", ("example.com", 8443)),
        ("192.0.2.1", ("192.0.2.1", DEFAULT_SERVICE_PORT)),
        ("192.0.2.1:22", ("192.0.2.1", 22)),
        ("2001:db8::1", ("2001:db8::1", DEFAULT_SERVICE_PORT)),  # a bare IPv6 literal is never split
        ("[2001:db8::1]", ("2001:db8::1", DEFAULT_SERVICE_PORT)),
        ("[2001:db8::1]:8443", ("2001:db8::1", 8443)),
        ("https://example.com/path?q=1", ("example.com", 443)),
        ("http://example.com", ("example.com", 80)),
        ("https://example.com:8443/", ("example.com", 8443)),
        ("https://[2001:db8::1]:8443/x", ("2001:db8::1", 8443)),
    ],
)
def test_split_host_port_accepts_every_documented_shape(target, expected):
    assert split_host_port(target) == expected


def test_split_host_port_honours_a_caller_default():
    assert split_host_port("example.com", default_port=22) == ("example.com", 22)


@pytest.mark.parametrize(
    "target",
    ["example.com:", "example.com:http", "example.com:0", "example.com:65536", "[2001:db8::1", "[2001:db8::1]x", ":443", "https://:443/"],
)
def test_split_host_port_rejects_malformed_targets(target):
    with pytest.raises(ValueError):
        split_host_port(target)


@pytest.mark.parametrize(
    ("target", "host"),
    [
        ("example.com", "example.com"),
        ("example.com:443", "example.com"),
        ("[2001:db8::1]:443", "2001:db8::1"),
        ("2001:db8::1", "2001:db8::1"),
        ("https://www.cloudflare.com/", "www.cloudflare.com"),
        ("example.com:notaport", "example.com:notaport"),  # unparseable -> its own host, never an exception
    ],
)
def test_host_of_names_the_host_a_target_refers_to(target, host):
    assert host_of(target) == host


@pytest.mark.parametrize(("host", "port"), [("example.com", 443), ("192.0.2.1", 8443), ("2001:db8::1", 443)])
def test_format_host_port_round_trips_through_split(host, port):
    assert split_host_port(format_host_port(host, port)) == (host, port)


def test_format_host_port_brackets_ipv6_only():
    assert format_host_port("2001:db8::1", 443) == "[2001:db8::1]:443"
    assert format_host_port("example.com", 443) == "example.com:443"


def test_targets_module_imports_only_the_standard_library():
    """core is architecture-locked to the stdlib (adr-001)."""
    import ast
    from pathlib import Path

    import netscope.core.targets as module

    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    imported = {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    imported |= {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert imported <= {"__future__", "ipaddress", "urllib"}
