"""What must never leave a run, found in what an export wrote, without being repeated.

An export refuses to finish when any file it wrote holds one of these: a
credential or an authentication header, an address with a user name and
password in it, a private or local network address, or a local file path.
The error names the file, the kind, the record or line and the place, never
the value.

An address is read out of a URL and parsed, not matched as text, so that
``http://llm-router:8080``, ``http://[fd00::10]:8080`` and
``http://2130706433/`` are each seen for what they are.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
from collections.abc import Iterator

from src.replay.errors import SecretFound

# Host names that only a private network resolves
_PRIVATE_SUFFIXES = (
    ".local",
    ".internal",
    ".localhost",
    ".lan",
    ".home",
    ".home.arpa",
    ".intranet",
    ".corp",
    ".private",
    ".svc",
    ".dev",
    ".staging",
    ".test",
    ".invalid",
    ".example",
)
# The shared-address range, which ipaddress does not count as private
_SHARED = ipaddress.ip_network("100.64.0.0/10")

# A scheme is a short word: unbounded, a long run of joined words would cost
# its square to read
_URL = re.compile(r"\b([a-z][a-z0-9+.-]{0,63})://([^\s\"'<>\\`]+)", re.IGNORECASE)
# An address may end a sentence, so one trailing full stop is allowed
_IPV4_LITERAL = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}\.?(?![\d.])")
_IPV6_LITERAL = re.compile(
    r"(?<![\w:])(?:(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{1,4}|::)(?![\w:])", re.IGNORECASE
)
_ESCAPED = re.compile(r"\\u([0-9a-fA-F]{4})")

# A name that holds a secret, and the marks that may stand around it in
# YAML, a shell, or a JSON string inside a JSON string
_SECRET_NAME = (
    r"(?:api[_-]?key"
    r"|(?:access|auth|session|id|refresh|secret[_-]access)[_-]?(?:key|token)"
    r"|token|secret(?:[_-](?:key|access[_-]key))?|passw(?:or)?d|pwd"
    r"|private[_-]?key|credentials?)"
)
_KEY = re.compile(
    r"(?:^|[^A-Za-z0-9])" + _SECRET_NAME + r"""\\?["']?\s*[:=]\s*\\?["']?([^\s"'\\,;]{8,})""",
    re.IGNORECASE,
)
# The same, with a value in quotation marks, which may hold spaces
_KEY_QUOTED = re.compile(
    r"""(?:^|[^A-Za-z0-9])""" + _SECRET_NAME + r"""\\?["']?\s*[:=]\s*\\?["']([^"\\]{8,})""",
    re.IGNORECASE,
)
# A key carried in the query of a URL
_QUERY_KEY = re.compile(
    r"[?&](?:key|api[_-]?key|apikey|access[_-]?token|token|sig|signature)=[A-Za-z0-9._~%+-]{8,}",
    re.IGNORECASE,
)
_BEARER = re.compile(r"\bbearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_LOCAL_WORDS = re.compile(r"\b(?:localhost|0\.0\.0\.0)\b", re.IGNORECASE)
_LOCAL_PATH = re.compile(r"""(?<![\w<])/(?:home|Users|root|tmp|var|etc|opt|mnt)/[^\s"'<>]{3,}""")

# Tokens known by their shape
_TOKEN = re.compile(
    r"\bsk-[A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{36,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{22,}"
    r"|\bglpat-[A-Za-z0-9_-]{20,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}"
    r"|\bAIza[0-9A-Za-z_-]{35}"
    r"|\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*"
    r"|\bhooks\.slack\.com/services/[A-Z0-9]+/[A-Z0-9]+/[A-Za-z0-9]+"
    r"|\bdiscord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]+",
    re.IGNORECASE,
)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _is_private_address(host: str) -> bool:
    """Whether ``host`` names a machine on a private network, by address or by name."""
    host = host.rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is None:
        # 2130706433, 0x7f.1, 0177.0.0.1 and 127.1 all name 127.0.0.1
        try:
            address = ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, UnicodeEncodeError):
            # Not an address; a character outside the plane that UTF-8 names
            # in four bytes is not one either
            host = host.lower().rstrip(".")
            if host in ("localhost",) or host.endswith(_PRIVATE_SUFFIXES):
                return True
            # A name with no dot is a machine's own name; one with a colon
            # is an address that could not be read, and not a name
            return "." not in host and ":" not in host
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or address in _SHARED
    )


def _unescaped(text: str, start: int) -> tuple[str, list[int]]:
    """``text`` from ``start`` with its ``\\uXXXX`` escapes undone, and, for each
    character of the result, where it stands in ``text``."""
    pieces: list[str] = []
    offsets: list[int] = []
    last = start
    for found in _ESCAPED.finditer(text, start):
        pieces.append(text[last : found.start()])
        offsets.extend(range(last, found.start()))
        pieces.append(chr(int(found.group(1), 16)))
        offsets.append(found.start())
        last = found.end()
    pieces.append(text[last:])
    offsets.extend(range(last, len(text)))
    return "".join(pieces), offsets


def _in_url(url: re.Match[str]) -> tuple[str, int] | None:
    """The secret in a URL, if any: a user name and password, or a private address."""
    scheme = url.group(1).lower()
    rest = url.group(2)
    if "@" in rest.split("/", 1)[0]:
        return "address with a user name and password", url.start()
    if scheme in ("file", "data", "about"):
        return None
    authority = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    # A URL in prose ends where a sentence does
    authority = authority.rstrip(".,;:!?)]}'\"")
    host = authority.rsplit("@", 1)[-1]
    if host.startswith("["):
        host = host[1 : host.index("]")] if "]" in host else host[1:]
    else:
        _head, _, port = host.rpartition(":")
        if port.isdigit() and _head and ":" not in _head:
            host = _head
    if _is_private_address(host):
        return "private address", url.start()
    return None


def _bare_address(text: str) -> tuple[str, int, int] | None:
    """A private address written on its own, not in a URL."""
    for pattern in (_IPV6_LITERAL, _IPV4_LITERAL):
        for found in pattern.finditer(text):
            host = found.group(0).rstrip(".")
            if _is_ip(host) and _is_private_address(host):
                return "private address", found.start(), found.start() + len(host)
    return None


def find_secret(text: str, start: int = 0) -> tuple[str, int, int] | None:
    """The first secret in ``text`` at or after ``start``: its kind, where it starts and ends.

    Kinds are tried in the order that names a thing most precisely; where
    two marks cover one place, the one that starts first is kept.
    """
    hits: list[tuple[str, int, int]] = []
    # A URL is read with the file's escapes undone, and reported by its place in the file
    decoded, offsets = _unescaped(text, start)
    for url in _URL.finditer(decoded):
        found = _in_url(url)
        if found is not None:
            first = offsets[url.start()]
            last = offsets[url.end() - 1] + 1
            hits.append((found[0], first, last))
    for kind, pattern in (
        ("authentication header", _BEARER),
        ("key", _TOKEN),
        ("key", _KEY),
        ("key", _KEY_QUOTED),
        ("key", _QUERY_KEY),
        ("private key", _PRIVATE_KEY),
        ("private address", _LOCAL_WORDS),
        ("local path", _LOCAL_PATH),
    ):
        for found in pattern.finditer(text, start):
            hits.append((kind, found.start(), found.end()))
    found = _bare_address(text[start:])
    if found is not None:
        hits.append((found[0], found[1] + start, found[2] + start))
    if not hits:
        return None
    return min(hits, key=lambda hit: (hit[1], -hit[2]))


def find_secrets(text: str) -> Iterator[tuple[str, int, int]]:
    """Every secret in ``text`` that does not overlap an earlier one, in order."""
    at = 0
    while True:
        hit = find_secret(text, at)
        if hit is None:
            return
        yield hit
        at = hit[2] if hit[2] > hit[1] else hit[1] + 1


def _place(text: str, offset: int) -> str:
    """Where in the file the offset falls: a record of an array, or a line."""
    if text.lstrip().startswith("["):
        decoder = json.JSONDecoder()
        index = text.index("[") + 1
        record = 0
        while index < len(text):
            while index < len(text) and text[index] in " \t\r\n,":
                index += 1
            if index >= len(text) or text[index] == "]":
                break
            try:
                _item, end = decoder.raw_decode(text, index)
            except json.JSONDecodeError:
                break
            if index <= offset < end:
                return f"record {record} of the array"
            index = end
            record += 1
        return "the array"
    return f"line {text.count(chr(10), 0, offset) + 1}"


def scan(file: str, text: str, accepted: set[tuple[str, int]] | None = None) -> list[dict]:
    """Raise ``SecretFound`` for a secret in ``text`` the operator has not accepted.

    ``accepted`` holds the ``(file, offset)`` pairs the operator reviewed. The
    secrets found at those places are returned, so that the manifest can
    record that they were looked at and kept.
    """
    accepted = accepted or set()
    reviewed: list[dict] = []
    for kind, start, _end in find_secrets(text):
        if (file, start) in accepted:
            reviewed.append(
                {"file": file, "kind": kind, "offset": start, "place": _place(text, start)}
            )
            continue
        raise SecretFound(file, kind, start, _place(text, start))
    return reviewed
