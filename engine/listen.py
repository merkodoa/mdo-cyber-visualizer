"""Test client: connect to the TAK server as one user and print which objects it receives.

Used to check the separation of groups and the messages addressed to one domain (FR17):

    python -m engine.listen logistics --callsign LOG-1

The argument is the user name of the certificate in certs/; the server is the one from config.ini.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from engine.cot import presence_event
from engine.hello_cot import DEFAULT_CONFIG, ROOT, load_config
from engine.main import utc_now


async def listen(config, callsign: str, seconds: float, show=print) -> dict[str, int]:
    """Number of received events per uid; an object is shown when it appears and when its text changes."""
    import pytak

    from engine import tls
    tls.install()
    seen: dict[str, int] = {}
    shown: dict[str, str] = {}
    reader, writer = await pytak.protocol_factory(config)
    show(f"[+] connected ({tls.describe(tls.negotiated(writer))})")
    try:
        async with asyncio.timeout(seconds or None):
            writer.write(ET.tostring(presence_event(f"MDO-TEST-{callsign}", callsign, 52.245, 21.06, utc_now(), 60,
                                                    "Test client.")))
            await writer.drain()
            buffer = b""
            while data := await reader.read(65536):
                buffer += data
                *complete, buffer = buffer.split(b"</event>")
                for part in complete:
                    event = ET.fromstring(part[part.index(b"<event"):] + b"</event>")
                    uid = event.get("uid")
                    seen[uid] = seen.get(uid, 0) + 1
                    contact, remarks = event.find("detail/contact"), event.find("detail/remarks")
                    text = (f"{event.get('type'):12} {uid:34} {'' if contact is None else contact.get('callsign')}"
                            f"\n{'':13}{'' if remarks is None else remarks.text or ''}")
                    if shown.get(uid) != text:
                        shown[uid] = text
                        show(text)
            show("[!] the server closed the connection")
    except TimeoutError:
        pass
    finally:
        writer.close()
    return seen


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("user", help="certificate to use: certs/<user>.pem and .key")
    ap.add_argument("--callsign", required=True)
    ap.add_argument("--seconds", type=float, default=0, help="stop after this time (default: Ctrl+C)")
    ap.add_argument("--connection", type=Path, default=DEFAULT_CONFIG)
    args = ap.parse_args()
    config = load_config(args.connection)
    config["PYTAK_TLS_CLIENT_CERT"] = str(ROOT / "certs" / f"{args.user}.pem")
    config["PYTAK_TLS_CLIENT_KEY"] = str(ROOT / "certs" / f"{args.user}.key")
    try:
        seen = asyncio.run(listen(config, args.callsign, args.seconds))
        print(f"[i] {len(seen)} objects")
    except KeyboardInterrupt:
        print("[i] stopped")
    except (OSError, SyntaxError, ValueError) as exc:
        print(f"[x] {config['COT_URL']}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
