"""Key exchange of the TLS connection to the TAK server, including post-quantum (NFR7).

TLS 1.3 agrees the session key with a key exchange group. Classical groups such as
X25519 could be broken by a future quantum computer, so traffic recorded today could
be decrypted later ("harvest now, decrypt later"). The hybrid group X25519MLKEM768
(RFC 10024) combines X25519 with ML-KEM-768 (FIPS 203): the key stays secret as long
as at least one of the two holds. OpenSSL 3.5 and later offer it by default.

PYTAK_TLS_GROUPS in config.ini restricts the groups the engine accepts, e.g.
X25519MLKEM768 to refuse a server that cannot do the hybrid exchange. Certificates
and signatures remain classical (ECDSA/RSA): TAK clients do not support ML-DSA.
"""

from __future__ import annotations

import ssl

POST_QUANTUM = {"X25519MLKEM768", "SECP256R1MLKEM768", "SECP384R1MLKEM1024", "MLKEM512", "MLKEM768", "MLKEM1024"}

_original_get_ssl_ctx = None


def configure(ctx: ssl.SSLContext, groups: str | None) -> None:
    """Restrict ``ctx`` to ``groups`` (colon-separated); raises ValueError if impossible."""
    if not groups:
        return
    if not hasattr(ctx, "set_groups"):
        raise ValueError(f"PYTAK_TLS_GROUPS={groups} needs Python 3.15 or later with OpenSSL 3.5 "
                         f"(this one: {ssl.OPENSSL_VERSION})")
    try:
        ctx.set_groups(groups)
    except ssl.SSLError as exc:
        raise ValueError(f"PYTAK_TLS_GROUPS={groups} is not supported by {ssl.OPENSSL_VERSION}") from exc
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3  # the hybrid groups exist only in TLS 1.3


def install() -> None:
    """Make PyTAK apply PYTAK_TLS_GROUPS to the contexts it creates (idempotent)."""
    global _original_get_ssl_ctx
    import pytak.client_functions as cf

    if _original_get_ssl_ctx is not None:
        return
    _original_get_ssl_ctx, original_get_tls_config = cf.get_ssl_ctx, cf.get_tls_config

    def get_tls_config(config):  # PyTAK passes on only the TLS settings it knows
        tls_config = original_get_tls_config(config)
        if config.get("PYTAK_TLS_GROUPS"):
            tls_config["PYTAK_TLS_GROUPS"] = config.get("PYTAK_TLS_GROUPS")
        return tls_config

    def get_ssl_ctx(tls_config):
        ctx = _original_get_ssl_ctx(tls_config)
        configure(ctx, tls_config.get("PYTAK_TLS_GROUPS"))
        return ctx

    cf.get_tls_config, cf.get_ssl_ctx = get_tls_config, get_ssl_ctx


def negotiated(writer) -> dict[str, str] | None:
    """TLS version, cipher and key exchange group of an open connection; None for plain TCP."""
    tls = writer.get_extra_info("ssl_object")
    if tls is None:
        return None
    group = tls.group() if hasattr(tls, "group") else None
    return {"version": tls.version() or "?", "cipher": (tls.cipher() or ("?",))[0], "group": group or "unknown",
            "post_quantum": "yes" if group and group.upper() in POST_QUANTUM else "no"}


def describe(info: dict[str, str] | None) -> str:
    if info is None:
        return "plain TCP, not encrypted"
    pq = ", post-quantum" if info["post_quantum"] == "yes" else ""
    return f"{info['version']}, key exchange {info['group']}{pq}"
