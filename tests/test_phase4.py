"""Phase 4: effect icons and the TLS connection with client certificates."""

import asyncio
import copy
import datetime as dt
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from engine.assess import START
from engine.config import load_config
from engine.eventlog import EventLog
from engine.listen import listen
from engine.main import ConnectionConfigError, Pipeline, replay, run
from engine.scenario import load_scenario
from engine.simulator import ScenarioClock, ScenarioSimulator
from tests.test_phase3 import TIMELINE, FakeServer

CFG = load_config()


@pytest.fixture
def scenario():
    return load_scenario(TIMELINE, start=START)


def test_icon_frame_shows_the_confidence(scenario):
    def icon(confidence):
        sc = copy.copy(scenario)
        sc.alerts = copy.deepcopy([a for a in scenario.alerts if a.alert.target_asset == "RAIL-SCADA-01"])
        for a in sc.alerts:
            object.__setattr__(a.alert, "confidence", confidence)
        pipeline = Pipeline(sc, CFG, EventLog())
        replay(pipeline, sc, 75)
        (incident,) = [o for o in pipeline.objects.values() if o.kind == "incident"]
        return incident.icon, incident.remarks.split(":")[0]

    assert icon(0.8) == ("dos.png", "Confirmed")
    assert icon(0.79) == ("dos_suspected.png", "Suspected")


# --- TLS ----------------------------------------------------------------

def issue(path, name, ca=None, server=False):
    """Certificate and key as PEM files; without ``ca`` a self-signed authority."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.timezone.utc)
    ca_cert, ca_key = ca or (None, key)
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_cert.subject if ca else subject)
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=1))
               .add_extension(x509.BasicConstraints(ca=ca is None, path_length=None), critical=True)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False))
    if ca is None:
        builder = builder.add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
    if server:
        builder = builder.add_extension(x509.SubjectAlternativeName(
            [x509.DNSName(name)]), critical=False)
    cert = builder.sign(ca_key, hashes.SHA256())
    (path / f"{name}.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (path / f"{name}.key").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return cert, key


@pytest.fixture
def pki(tmp_path):
    ca = issue(tmp_path, "ca")
    issue(tmp_path, "opentakserver", ca, server=True)
    issue(tmp_path, "mdo_engine", ca)
    other = issue(tmp_path, "other_ca")
    issue(tmp_path, "intruder", other)
    return tmp_path


async def tls_server(pki, handler):
    """Like OTS: requires a client certificate issued by its own authority."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_cert_chain(pki / "opentakserver.pem", pki / "opentakserver.key")
    ctx.load_verify_locations(pki / "ca.pem")
    return await asyncio.start_server(handler, "127.0.0.1", 0, ssl=ctx)


def tls_config(pki, server, user="mdo_engine", **changes):
    return {"COT_URL": f"tls://127.0.0.1:{server.sockets[0].getsockname()[1]}",
            "PYTAK_TLS_CLIENT_CERT": str(pki / f"{user}.pem"), "PYTAK_TLS_CLIENT_KEY": str(pki / f"{user}.key"),
            "PYTAK_TLS_CLIENT_CAFILE": str(pki / "ca.pem"),
            "PYTAK_TLS_SERVER_EXPECTED_HOSTNAME": "opentakserver", **changes}


def run_tls(pki, scenario, log, timeout=20, **config):
    server = FakeServer()

    async def go():
        tls = await tls_server(pki, server.handle)
        clock = ScenarioClock(scenario.start, 60)
        await asyncio.wait_for(run(Pipeline(scenario, CFG, log), ScenarioSimulator(scenario, clock), clock,
                                   tls_config(pki, tls, **config), stop_at=150), timeout)
        await asyncio.sleep(0.1)
        tls.close()

    asyncio.run(go())
    return server


def test_live_run_over_tls(pki, scenario):
    (events,) = run_tls(pki, scenario, EventLog()).connections
    assert events[0].get("uid") == "MDO-ENGINE"
    assert events[-1].find("detail/link").get("uid") == "MDO-ENGINE"


@pytest.mark.parametrize("change", [
    {"PYTAK_TLS_CLIENT_CAFILE": "other_ca.pem"},  # server of another authority
    {"PYTAK_TLS_SERVER_EXPECTED_HOSTNAME": "another-server"},
    {"PYTAK_TLS_CLIENT_CERT": "missing.pem"},
])
def test_wrong_tls_settings_stop_the_engine(pki, scenario, change):
    change = {k: str(pki / v) if v.endswith(".pem") else v for k, v in change.items()}
    with pytest.raises(ConnectionConfigError):
        run_tls(pki, scenario, EventLog(), **change)


def test_server_accepts_only_certificates_of_its_authority(pki, scenario):
    """Nothing is delivered for an unknown client; the engine keeps trying and logs the reason."""
    log, server = EventLog(), FakeServer()

    async def go():
        tls = await tls_server(pki, server.handle)
        clock = ScenarioClock(scenario.start, 60)
        await run(Pipeline(scenario, CFG, log), ScenarioSimulator(scenario, clock), clock,
                  tls_config(pki, tls, user="intruder"), stop_at=150)

    with pytest.raises(TimeoutError):
        asyncio.run(asyncio.wait_for(go(), 4))
    assert not any(server.connections)
    assert "disconnected" in [r.get("state") for r in log.records]


def test_listen_counts_received_objects(pki):
    async def handler(reader, writer):
        await reader.readuntil(b"</event>")
        event = b'<event uid="MF2.logistics" type="a-u-G"><detail><contact callsign="RESUPPLY"/></detail></event>'
        writer.write(b"<?xml version='1.0'?>" + event + event[:20])
        await writer.drain()
        writer.write(event[20:])
        await writer.drain()

    async def go():
        tls = await tls_server(pki, handler)
        return await listen(tls_config(pki, tls), "LOG-1", 1.5, show=lambda text: None)

    assert asyncio.run(go()) == {"MF2.logistics": 2}
