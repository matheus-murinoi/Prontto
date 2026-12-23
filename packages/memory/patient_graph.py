from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from packages.domain_clinic.models import PatientProfile


@dataclass
class KnowledgeFact:
    id: str
    topic: str
    content: str
    valid_from: datetime
    valid_until: Optional[datetime] = None
    source_update_id: Optional[str] = None
    tags: List[str] = field(default_factory=list)


class BiTemporalKnowledgeStore:
    """
    Bi-temporal clinic knowledge store (production adapter target: Zep/Graphiti + Qdrant/pgvector).
    When the clinic owner updates a rule by voice, the old fact is expired (`valid_until = now`)
    instead of leaving conflicting entries in RAG.
    """

    def __init__(self) -> None:
        self._facts: List[KnowledgeFact] = []

    def upsert_fact(
        self,
        topic: str,
        content: str,
        now: Optional[datetime] = None,
        source_update_id: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> KnowledgeFact:
        ts = now or datetime.now()
        # Expire any currently active fact for the exact same topic to eliminate RAG contradiction
        for fact in self._facts:
            if fact.topic == topic and fact.valid_until is None:
                fact.valid_until = ts

        new_fact = KnowledgeFact(
            id=f"kf_{uuid.uuid4().hex[:10]}",
            topic=topic,
            content=content,
            valid_from=ts,
            valid_until=None,
            source_update_id=source_update_id,
            tags=list(tags or []),
        )
        self._facts.append(new_fact)
        return new_fact

    def query_active(
        self, query_text: str, as_of: Optional[datetime] = None, limit: int = 4
    ) -> List[KnowledgeFact]:
        ref = as_of or datetime.now()
        terms = {w.lower() for w in query_text.split() if len(w) > 2}

        active = [
            f
            for f in self._facts
            if f.valid_from <= ref and (f.valid_until is None or f.valid_until > ref)
        ]

        def _score(fact: KnowledgeFact) -> int:
            haystack = f"{fact.topic} {fact.content} {' '.join(fact.tags)}".lower()
            return sum(1 for t in terms if t in haystack)

        ranked = sorted(active, key=_score, reverse=True)
        return [f for f in ranked[:limit] if _score(f) > 0 or not terms]


class PatientDossierStore:
    """Prefetches patient history & preferences by `wa_id` before the first 'Alô' or reply."""

    def __init__(self) -> None:
        self._by_wa_id: Dict[str, PatientProfile] = {}

    def get_or_create(self, wa_id: str) -> PatientProfile:
        if wa_id not in self._by_wa_id:
            self._by_wa_id[wa_id] = PatientProfile(
                id=f"pat_{uuid.uuid4().hex[:10]}",
                wa_id=wa_id,
            )
        return self._by_wa_id[wa_id]

    def save(self, profile: PatientProfile) -> None:
        self._by_wa_id[profile.wa_id] = profile
