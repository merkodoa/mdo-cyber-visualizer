"""Prepare OpenTAKServer for the target configuration: users, groups, certificates, iconset.

Runs inside the OTS environment (not in the project's .venv), as the user that owns ~/ots:

    wsl -d Ubuntu-24.04 -u test1 -- /home/test1/.opentakserver_venv/bin/python tools/ots_setup.py

OTS identifies a TLS client by the common name of its certificate and takes the
groups of the user with that name. IN means that the user may write to the group,
OUT that it receives the group's messages. The script can be repeated; existing
users and certificates are kept (--renew issues new certificates).

The accounts get random passwords that are not stored: they are used only through certificates.
The files written to certs/ are secrets and are git-ignored.
"""

import argparse
import datetime as dt
import hashlib
import secrets
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CERTS = ROOT / "certs"
ICONSET = ROOT / "iconset" / "build" / "MDO-effects-DP.zip"

# Commander's picture and domain users are separated; the engine can only write.
USERS = {
    "mdo_engine": {"MDO-COMMAND": ("IN",)},
    "commander": {"MDO-COMMAND": ("IN", "OUT")},
    "logistics": {"MDO-LOGISTICS": ("IN", "OUT")},
}
GROUPS = {
    "MDO-COMMAND": "Commander: complete picture of the MDO engine",
    "MDO-LOGISTICS": "Logistics: own capability only",
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default="127.0.0.1", help="address under which the TAK clients reach the server")
    ap.add_argument("--renew", action="store_true", help="issue new certificates even if they exist")
    args = ap.parse_args()

    from flask_security import hash_password
    from opentakserver.app import create_app
    from opentakserver.certificate_authority import CertificateAuthority
    from opentakserver.extensions import db, logger
    from opentakserver.models.DataPackage import DataPackage
    from opentakserver.models.Group import Group
    from opentakserver.models.GroupUser import GroupUser

    app = create_app(cli=True)
    # The certificate package takes the server address from the current request.
    with app.test_request_context(base_url=f"https://{args.server}"):
        store = app.security.datastore
        for name, description in GROUPS.items():
            if not db.session.query(Group).filter_by(name=name).first():
                group = Group()
                group.name, group.type, group.description = name, Group.SYSTEM, description
                db.session.add(group)
                db.session.commit()
                print(f"[+] group {name}")

        for username, memberships in USERS.items():
            if not store.find_user(username=username):
                store.create_user(username=username, password=hash_password(secrets.token_urlsafe(32)), roles=["user"])
                db.session.commit()
                print(f"[+] user {username}")
            user = store.find_user(username=username)
            for name, directions in memberships.items():
                group = db.session.query(Group).filter_by(name=name).first()
                for direction in directions:
                    key = {"user_id": user.id, "group_id": group.id, "direction": direction}
                    if not db.session.query(GroupUser).filter_by(**key).first():
                        member = GroupUser()
                        for k, v in key.items():
                            setattr(member, k, v)
                        db.session.add(member)
            db.session.commit()

        ca_dir = Path(app.config["OTS_CA_FOLDER"])
        CERTS.mkdir(exist_ok=True)
        shutil.copyfile(ca_dir / "ca.pem", CERTS / "ca.pem")
        for username in USERS:
            source = ca_dir / "certs" / username
            if args.renew or not (source / f"{username}_CONFIG.zip").exists():
                CertificateAuthority(logger, app).issue_certificate(username)
                print(f"[+] certificate {username}")
            shutil.copyfile(source / f"{username}.pem", CERTS / f"{username}.pem")
            shutil.copyfile(source / f"{username}.nopass.key", CERTS / f"{username}.key")
            if username != "mdo_engine":  # connection package to import in WinTAK or ATAK
                shutil.copyfile(source / f"{username}_CONFIG.zip", CERTS / f"{username}_CONFIG.zip")

        if ICONSET.exists():
            data = ICONSET.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            old = db.session.query(DataPackage).filter_by(filename=ICONSET.name).first()
            if old is None or old.hash != digest:
                uploads = Path(app.config["UPLOAD_FOLDER"])
                if old is not None:
                    (uploads / f"{old.hash}.zip").unlink(missing_ok=True)
                    db.session.delete(old)
                    db.session.commit()
                (uploads / f"{digest}.zip").write_bytes(data)
                package = DataPackage()
                package.filename, package.hash, package.size = ICONSET.name, digest, len(data)
                package.mime_type, package.keywords = "application/x-zip-compressed", "public"
                package.submission_time = dt.datetime.now(dt.timezone.utc)
                package.install_on_enrollment = package.install_on_connection = True
                db.session.add(package)
                db.session.commit()
                print(f"[+] Data Package {ICONSET.name}")
        else:
            print(f"[!] {ICONSET.name} not found, run: python -m engine.iconset")
    print(f"[i] certificates are in {CERTS}")


if __name__ == "__main__":
    main()
