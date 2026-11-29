"""A provider-neutral learning boundary; no network backend is configured in M1."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .contracts import Frame, LearningRequest, ProposalError, crop_anchors, load_json, validate_proposal
from .store import CandidateStore


@dataclass(frozen=True)
class ModelReply:
    proposal: dict
    origin: str
    provider: str = "unconfigured"
    model: str = "unconfigured"


class PageLearningModel(Protocol):
    def propose(self, request: LearningRequest, image_png: bytes) -> ModelReply:
        """Return structured data bound to request.frame; pixels are the verified original PNG."""
        ...


@dataclass(frozen=True)
class FileProposalModel:
    path: Path
    origin: str = "external_json"
    provider: str = "unconfigured"
    model: str = "unconfigured"

    def propose(self, request: LearningRequest, image_png: bytes) -> ModelReply:
        return ModelReply(load_json(self.path), self.origin, self.provider, self.model)


def learn(request: LearningRequest, model: PageLearningModel, store_root: Path) -> dict:
    frame = Frame.read(Path(request.image_path), request.frame["frame_id"])
    if frame.identity() != request.frame:
        raise ProposalError("Source screenshot changed after the learning request")
    reply = model.propose(request, frame.png)
    if reply.origin not in {"external_json", "synthetic", "model_api"}:
        raise ProposalError("Unsupported proposal origin")
    if any(not isinstance(value, str) or not 1 <= len(value) <= 200 for value in (reply.provider, reply.model)):
        raise ProposalError("Invalid model provenance")
    proposal = validate_proposal(reply.proposal, request, frame)
    if proposal["outcome"] == "unknown":
        return {"outcome": "unknown", "request_id": request.request_id, "reason": proposal["reason"]}
    patches = crop_anchors(proposal, frame)
    provenance = {"origin": reply.origin, "provider": reply.provider, "model": reply.model,
                  "prompt_version": request.prompt_version}
    candidate = CandidateStore(store_root).save(proposal, request, frame, patches, provenance)
    return {"outcome": "candidate", "candidate_id": candidate["candidate_id"], "version": candidate["version"],
            "status": candidate["status"], "template_count": len(candidate["templates"]),
            "independent_validation": "pending"}
