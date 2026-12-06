"""Season scopes reuse the canonical work's identity without creating new works."""
from __future__ import annotations

import copy
from typing import Any, Iterable, Mapping

from media.domain.errors import CommandValidationError


def season_entity_id(work_id: str, number: int) -> str:
    return f"{work_id}#season-{number}"


def find_season(document: Mapping[str, Any], number: int) -> dict[str, Any] | None:
    if document.get("identity", {}).get("format") not in {"series", "miniseries"}:
        raise CommandValidationError("season_number is valid only for a series")
    if not isinstance(number, int) or isinstance(number, bool) or number < 0:
        raise CommandValidationError("season_number must be a nonnegative integer")
    return next((season for season in document.get("seasons") or [] if season["number"] == number), None)


def replace_season(document: Mapping[str, Any], season: Mapping[str, Any], updated_at: str) -> dict[str, Any]:
    doc = copy.deepcopy(dict(document))
    value = copy.deepcopy(dict(season))
    # Feedback mutators use work-level provenance; seasons do not have that field.
    value.pop("provenance", None)
    seasons = [item for item in doc.get("seasons") or [] if item["number"] != value["number"]]
    seasons.append(value)
    doc["seasons"] = sorted(seasons, key=lambda item: item["number"])
    doc.setdefault("provenance", {})["updated_at"] = updated_at
    return doc


def evidence_entities(documents: Iterable[Mapping[str, Any]]) -> Iterable[Mapping[str, Any]]:
    """Internal projection only: seasons have independent evidence keys and no inherited traits."""
    for document in documents:
        yield document
        work_id = document.get("id")
        if not isinstance(work_id, str):
            continue
        for season in sorted(document.get("seasons") or [], key=lambda item: item["number"]):
            if not (season.get("viewer_signals") or season.get("group_signals")):
                continue
            yield {**season, "id": season_entity_id(work_id, season["number"])}
