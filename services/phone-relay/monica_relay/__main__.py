from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from .core import CAPABILITIES, RelayError
from .db import Database


def main():
    parser = argparse.ArgumentParser(description="PostgreSQL-backed authenticated phone executor relay")
    parser.add_argument("--config", type=Path, help="Private JSON config; contains database_url and optional artifacts_dir")
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser("migrate")
    for name in ("product-init","product-setup-reissue"):
        product=sub.add_parser(name)
        product.add_argument("--account")
        product.add_argument("--out",type=Path,required=True)
    bootstrap = sub.add_parser("bootstrap")
    bootstrap.add_argument("--account", required=True)
    bootstrap.add_argument("--device", required=True)
    bootstrap.add_argument("--packages", required=True)
    bootstrap.add_argument("--capabilities", default=",".join(sorted(CAPABILITIES)))
    bootstrap.add_argument("--agent-packages")
    bootstrap.add_argument("--agent-capabilities")
    bootstrap.add_argument("--out", type=Path, required=True)
    revoke = sub.add_parser("revoke")
    revoke.add_argument("--principal")
    revoke.add_argument("--device")
    grant=sub.add_parser("grant-update")
    grant.add_argument("--principal",required=True);grant.add_argument("--device",required=True)
    grant.add_argument("--packages",required=True);grant.add_argument("--capabilities",required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8780)
    serve.add_argument("--ssl-certfile", type=Path)
    serve.add_argument("--ssl-keyfile", type=Path)
    serve.add_argument("--behind-tls-proxy", action="store_true", help="Loopback only, requires a trusted TLS reverse proxy")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf8")) if args.config else {}
    url = os.environ.get("MONICA_RELAY_DATABASE_URL", config.get("database_url", ""))
    artifacts = Path(config.get("artifacts_dir", "artifacts/phone-relay/data/artifacts"))
    db = Database(url, artifacts)
    if args.operation == "migrate":
        db.migrate();print("PostgreSQL relay schema ready")
    elif args.operation in {"product-init","product-setup-reissue"}:
        from .auth_v2 import ProductKeys
        from .product_db import ProductStore
        if args.out.exists():raise ValueError("Private output already exists")
        args.out.parent.mkdir(parents=True,exist_ok=True)
        db.migrate()
        keys=ProductKeys(config["product_private_dir"],initialize=True)
        store=ProductStore(db,keys,config["public_base_url"].rstrip("/"))
        value=store.initialize(args.account,reissue=args.operation=="product-setup-reissue")
        descriptor=os.open(args.out,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(descriptor,"w",encoding="utf8") as out:json.dump(value,out,indent=2)
        print("Product initialization/recovery result saved to the designated private file; existing phone and execution data preserved")
    elif args.operation == "bootstrap":
        if args.out.exists():
            raise ValueError("Secret output file already exists; choose another file")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        db.migrate()
        split = lambda value: [x.strip() for x in value.split(",") if x.strip()]
        value = db.bootstrap(args.account, args.device, split(args.packages), split(args.capabilities),
                             split(args.agent_packages) if args.agent_packages is not None else None,
                             split(args.agent_capabilities) if args.agent_capabilities is not None else None)
        with args.out.open("x", encoding="utf8") as out:
            json.dump(value, out, indent=2)
        try:os.chmod(args.out, 0o600)
        except OSError:pass
        print("Account/device/Agent grant created; enrollment and Agent secrets written to the designated private file")
    elif args.operation == "revoke":
        db.revoke(principal=args.principal, device=args.device);print("Authorization revoked")
    elif args.operation == "grant-update":
        split=lambda value:[x.strip() for x in value.split(",") if x.strip()]
        db.update_grant(args.principal,args.device,split(args.packages),split(args.capabilities));print("Grant updated and active control leases invalidated")
    else:
        import uvicorn
        from .app import create_app
        cert = args.ssl_certfile or config.get("ssl_certfile") or config.get("tls_cert")
        key = args.ssl_keyfile or config.get("ssl_keyfile") or config.get("tls_key")
        if not cert or not key:
            if not args.behind_tls_proxy or args.host not in {"127.0.0.1", "::1"}:
                raise ValueError("TLS certificate/key required; proxy mode must bind loopback")
        app = create_app(url, artifacts, enforce_tls=True,product_config=config)
        uvicorn.run(app, host=args.host, port=args.port, ssl_certfile=str(cert) if cert else None,
                    ssl_keyfile=str(key) if key else None, proxy_headers=args.behind_tls_proxy,
                    forwarded_allow_ips="127.0.0.1,::1" if args.behind_tls_proxy else "",
                    ws_max_size=2097152 if config.get("product_mode") else 1048576, log_level="warning", access_log=False)


if __name__ == "__main__":
    try:
        main()
    except RelayError as error:
        print(error.message, file=sys.stderr);sys.exit(1)
    except Exception:
        # DB/URL/config errors can contain DSNs or credentials. Routine CLI emits no raw traceback.
        print("Relay operation failed; verify configuration, PostgreSQL and output path", file=sys.stderr);sys.exit(1)
