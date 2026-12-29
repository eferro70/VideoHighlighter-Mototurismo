"""Application service for reviewing and reconciling Mototurismo moments."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from modules.mototurismo.library.moment_entities import (
    Moment, MomentCategory, MomentEvidence, MomentRevision, MomentVersion,
)
from modules.mototurismo.library.repositories.moments import MomentRepository


class MomentService:
    """Coordinate moment lifecycle operations over a shared library connection.

    Matching an incoming candidate to an existing identity is deliberately not
    guessed here. The caller must supply an already-resolved moment_id to
    reconcile(); ambiguous matches must remain separate candidates for review.
    """

    def __init__(self, connection: sqlite3.Connection):
        self.repository = MomentRepository(connection)

    def create_candidate(self, **candidate: Any) -> Moment:
        return self.repository.create(**candidate)

    def get(self, moment_id: str) -> Moment | None:
        return self.repository.get(moment_id)

    def get_current_version(self, moment_id: str) -> MomentVersion | None:
        return self.repository.get_current_version(moment_id)

    def list_for_video(
        self, video_id: str, *, review_status: str | None = None
    ) -> list[Moment]:
        return self.repository.list_for_video(video_id, review_status=review_status)

    def list_versions(self, moment_id: str) -> list[MomentVersion]:
        return self.repository.list_versions(moment_id)

    def list_evidence(self, version_id: str) -> list[MomentEvidence]:
        return self.repository.list_evidence(version_id)

    def list_categories(self, version_id: str) -> list[MomentCategory]:
        return self.repository.list_categories(version_id)

    def list_history(self, moment_id: str) -> list[MomentRevision]:
        return self.repository.list_history(moment_id)

    def revise(
        self, moment_id: str, *, actor: str,
        start_seconds: float | None = None,
        end_seconds: float | None = None,
        title: str | None = None,
        categories: Sequence[Mapping[str, str]] | None = None,
    ) -> Moment:
        return self.repository.revise(
            moment_id, actor=actor, start_seconds=start_seconds,
            end_seconds=end_seconds, title=title, categories=categories,
        )

    def approve(self, moment_id: str, *, actor: str) -> Moment:
        return self.repository.set_review_status(moment_id, "approved", actor=actor)

    def reject(self, moment_id: str, *, actor: str) -> Moment:
        return self.repository.set_review_status(moment_id, "rejected", actor=actor)

    def reopen(self, moment_id: str, *, actor: str) -> Moment:
        return self.repository.set_review_status(moment_id, "pending_review", actor=actor)

    def reconcile(self, moment_id: str, **analysis: Any) -> Moment:
        return self.repository.reconcile(moment_id, **analysis)
