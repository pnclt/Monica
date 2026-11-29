"""Append-only SQLite candidate versions and content-addressed PNG evidence."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .contracts import Frame, LearningRequest, ProposalError, canonical


class CandidateStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.assets = self.root / "assets"
        self.root.mkdir(parents=True, exist_ok=True)
        self.assets.mkdir(exist_ok=True)
        self.database = self.root / "candidates.sqlite"
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS candidates (
                id TEXT PRIMARY KEY, profile_key TEXT NOT NULL, version INTEGER NOT NULL,
                request_id TEXT NOT NULL, proposal_sha256 TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status='candidate'),
                created_at TEXT NOT NULL, document TEXT NOT NULL,
                UNIQUE(profile_key, version), UNIQUE(request_id, proposal_sha256))""")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _put_blob(self, data: bytes) -> dict:
        digest = hashlib.sha256(data).hexdigest()
        target = self.assets / (digest + ".png")
        if target.exists():
            if target.read_bytes() != data:
                raise ProposalError("Stored image evidence is corrupted")
        else:
            descriptor, temporary = tempfile.mkstemp(prefix=".writing-", dir=self.assets)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, target)
            finally:
                Path(temporary).unlink(missing_ok=True)
        return {"path": target.relative_to(self.root).as_posix(), "sha256": digest, "bytes": len(data)}

    def save(self, proposal: dict, request: LearningRequest, frame: Frame, patches: dict[str, bytes], provenance: dict) -> dict:
        if proposal.get("outcome") != "candidate" or set(patches) != {a["id"] for a in proposal["anchors"]}:
            raise ProposalError("Only complete candidate evidence can be stored")
        proposal_hash = hashlib.sha256(canonical(proposal).encode("utf8")).hexdigest()
        key_data = {"package": request.environment["package"], "app_version": request.environment["app_version"],
                    "page_kind": proposal["page_kind"], "variant": proposal["variant"],
                    "orientation": request.environment["orientation"], "source_size": [frame.width, frame.height]}
        profile_key = hashlib.sha256(canonical(key_data).encode("utf8")).hexdigest()
        # Serialize version allocation and commit; files are complete before a candidate becomes visible.
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT document FROM candidates WHERE request_id=? AND proposal_sha256=?", (request.request_id, proposal_hash)).fetchone()
            if previous:
                return json.loads(previous["document"])
            version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM candidates WHERE profile_key=?", (profile_key,)).fetchone()[0]
            source_asset = self._put_blob(frame.png)
            templates = {name: self._put_blob(data) for name, data in patches.items()}
            document = {"candidate_id": uuid.uuid4().hex, "profile_key": profile_key, "version": version,
                        "status": "candidate", "created_at": datetime.now(timezone.utc).isoformat(),
                        "proposal_sha256": proposal_hash, "proposal": proposal, "request": request.to_dict(),
                        "provenance": provenance, "source_image": source_asset, "templates": templates,
                        "validation": {"schema": "passed", "source_crops": "passed", "independent_pages": "pending"}}
            db.execute("INSERT INTO candidates VALUES (?,?,?,?,?,?,?,?)", (document["candidate_id"], profile_key, version,
                       request.request_id, proposal_hash, "candidate", document["created_at"], canonical(document)))
            return document

    def list(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT id,profile_key,version,status,created_at FROM candidates ORDER BY created_at,id").fetchall()
        return [dict(row) for row in rows]

    def get(self, candidate_id: str) -> dict:
        with self._connect() as db:
            row = db.execute("SELECT document FROM candidates WHERE id=?", (candidate_id,)).fetchone()
        if row is None:
            raise ProposalError("Candidate not found")
        return json.loads(row["document"])
