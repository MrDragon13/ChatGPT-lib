from __future__ import annotations

from pathlib import Path
from typing import Any

from media.domain.commands import TasteContextRequest
from media.domain.errors import UnknownTargetError
from media.domain.seasons import season_entity_id
from media.repository.index_repo import IndexRepository
from media.repository.yaml_repo import YamlRepository
from media.service.reanalysis_status import build_reanalysis_context
from media.service.similarity import similarity_context
from media.tools.build_profiles import build_profile

_CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1, "none": 0}


def _title(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title_original": row.get("title_original"),
        "title_ru": row.get("title_ru"),
        "year": row.get("year"),
    }


def _strongest_affinities(profile: dict[str, Any], limit: int = 12) -> list[dict[str, Any]]:
    rows=[]
    for term, affinity in (profile.get("affinities") or {}).items():
        rows.append({
            "term": term,
            "score": affinity.get("score", 0),
            "confidence": affinity.get("confidence", "low"),
            "evidence_count": affinity.get("evidence_count", 0),
            "evidence": list((affinity.get("evidence") or [])[:5]),
        })
    rows.sort(key=lambda item: (-_CONFIDENCE_RANK.get(item["confidence"],0), -abs(float(item["score"])), item["term"]))
    return rows[:limit]


def _rated_item(row: dict[str, Any], ratings: dict[str, float]) -> dict[str, Any]:
    result=_title(row); result["ratings"]={key:ratings[key] for key in sorted(ratings)}; result["traits"]=list(row.get("traits") or [])
    return result


def _feedback_rows(repo: YamlRepository, target: str, members: list[str], limit: int) -> list[dict[str, Any]]:
    rows=[]
    for record in repo.iter_works():
        data=record.data; ident=data.get("identity") or {}; updated=(data.get("provenance") or {}).get("updated_at") or ""
        signals=[]
        if members:
            for member in members:
                signal=(data.get("viewer_signals") or {}).get(member) or {}
                feedback=signal.get("feedback") or {}
                if feedback.get("summary") or feedback.get("signals"):
                    signals.append((member,feedback))
            direct=(data.get("group_signals") or {}).get(target) or {}; feedback=direct.get("feedback") or {}
            if feedback.get("summary") or feedback.get("signals"): signals.append((target,feedback))
        else:
            signal=(data.get("viewer_signals") or {}).get(target) or {}; feedback=signal.get("feedback") or {}
            if feedback.get("summary") or feedback.get("signals"): signals.append((target,feedback))
        for source_target,feedback in signals:
            rows.append({
                "id": record.id,
                "title_original": ident.get("title_original"),
                "title_ru": ident.get("title_ru"),
                "year": ident.get("year"),
                "source_target": source_target,
                "updated_at": updated,
                "summary": feedback.get("summary"),
                "signals": list(feedback.get("signals") or []),
            })
        for season in data.get("seasons") or []:
            selected = [(member, (season.get("viewer_signals") or {}).get(member)) for member in (members or [target])]
            if members:
                selected.append((target, (season.get("group_signals") or {}).get(target)))
            for source_target, signal in selected:
                feedback=(signal or {}).get("feedback") or {}
                if feedback.get("summary") or feedback.get("signals"):
                    rows.append({"id": season_entity_id(record.id,season["number"]), "work_id": record.id, "season_number": season["number"], "title_original": ident.get("title_original"), "title_ru": ident.get("title_ru"), "year": season.get("release_year"), "source_target": source_target, "updated_at": updated, "summary": feedback.get("summary"), "signals": list(feedback.get("signals") or [])})
    rows.sort(key=lambda item: (str(item.get("updated_at") or ""), item["id"], item["source_target"]), reverse=True)
    return rows[:limit]


def _direction(affinity: dict[str, Any] | None) -> str | None:
    score = (affinity or {}).get("score")
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        return None
    if score > 0:
        return "positive"
    if score < 0:
        return "negative"
    return None


def _couple_term_signals(media_root: Path, members: list[str]) -> list[dict[str, Any]]:
    profiles = {member: build_profile(media_root, member) for member in members}
    affinities_by_member = {
        member: (profiles[member].get("affinities") or {})
        for member in members
    }
    terms = sorted({
        term
        for affinities in affinities_by_member.values()
        for term in affinities
    })
    rows: list[dict[str, Any]] = []
    for term in terms:
        member_rows: dict[str, dict[str, Any]] = {}
        directions: list[str | None] = []
        for member in members:
            affinity = affinities_by_member[member].get(term)
            direction = _direction(affinity)
            directions.append(direction)
            member_rows[member] = {
                "direction": direction,
                "confidence": affinity.get("confidence") if isinstance(affinity, dict) else None,
                "evidence_count": affinity.get("evidence_count", 0) if isinstance(affinity, dict) else 0,
            }
        if any(direction is None for direction in directions):
            status = "insufficient"
        elif len(set(directions)) == 1:
            status = "agreement"
        else:
            status = "disagreement"
        rows.append({"term": term, "members": member_rows, "status": status})
    return rows


def build_taste_context(media_root: Path, request: TasteContextRequest) -> dict[str, Any]:
    media_root=Path(media_root); repo=YamlRepository(media_root); viewers,groups=repo.configured_targets()
    if request.target not in viewers and request.target not in groups:
        raise UnknownTargetError(f"unknown target: {request.target}")
    members=list(groups.get(request.target, [])); profile=build_profile(media_root, request.target)
    reanalysis=build_reanalysis_context(media_root,request.target)
    rows=list(IndexRepository(media_root/"generated"/"index.jsonl").rows())
    season_evidence=[]
    for row in rows:
        for season in row.get("seasons") or []:
            selected={key: value for key, value in (season.get("viewer") or {}).items() if key in (members or [request.target])}
            direct=(season.get("groups") or {}).get(request.target)
            if selected or direct:
                season_evidence.append({**_title(row), "id": season_entity_id(row["id"],season["number"]), "work_id": row["id"], "season_number": season["number"], "viewer": selected, "group": direct, "traits": season.get("traits") or []})
    high=[]; low=[]; watched=[]; not_interested=[]; agreements=[]; disagreements=[]
    for row in rows:
        interest=(row.get("interest") or {}).get(request.target) or {}
        if interest.get("state")=="not_interested": not_interested.append(row["id"])
        if not members:
            signal=(row.get("viewer") or {}).get(request.target) or {}
            if signal.get("viewing")=="watched": watched.append(row["id"])
            rating=signal.get("rating")
            if isinstance(rating,(int,float)):
                item=_rated_item(row,{request.target:float(rating)})
                if float(rating)>=7: high.append((float(rating),row["id"],item))
                if float(rating)<=4: low.append((float(rating),row["id"],item))
        else:
            viewer=row.get("viewer") or {}
            if members and all((viewer.get(member) or {}).get("viewing")=="watched" for member in members): watched.append(row["id"])
            ratings={member:float((viewer.get(member) or {})["rating"]) for member in members if isinstance((viewer.get(member) or {}).get("rating"),(int,float))}
            if ratings:
                values=list(ratings.values())
                if len(values)>=2:
                    item=_rated_item(row,ratings)
                    if all(value>=7 for value in values):
                        agreements.append({**item,"direction":"positive"}); high.append((min(values),row["id"],item))
                    elif all(value<=4 for value in values):
                        agreements.append({**item,"direction":"negative"}); low.append((max(values),row["id"],item))
                    if max(values)-min(values)>=2.5 or (min(values)<=4 and max(values)>=7): disagreements.append(item)
                elif len(values)==1:
                    only=values[0]; item=_rated_item(row,ratings)
                    if only>=7: high.append((only,row["id"],item))
                    if only<=4: low.append((only,row["id"],item))
            group_rating=((row.get("groups") or {}).get(request.target) or {}).get("rating")
            if isinstance(group_rating,(int,float)) and not ratings:
                item=_rated_item(row,{request.target:float(group_rating)})
                if float(group_rating)>=7: high.append((float(group_rating),row["id"],item))
                if float(group_rating)<=4: low.append((float(group_rating),row["id"],item))
    high.sort(key=lambda item:(-item[0],item[1])); low.sort(key=lambda item:(item[0],item[1]))
    result={
        "schema_version":1,
        "target":request.target,
        "profile":{
            "explicit_preferences":list(profile.get("explicit_preferences") or []),
            "inferred_preferences":list(profile.get("inferred_preferences") or []),
            "rules":list(profile.get("rules") or []),
            "constraints":list(profile.get("constraints") or []),
            "strongest_affinities":_strongest_affinities(profile),
            "summary":dict(profile.get("summary") or {}),
        },
        "representative":{
            "high":[item[2] for item in high[:request.representative_limit]],
            "low":[item[2] for item in low[:request.representative_limit]],
        },
        "recent_feedback":_feedback_rows(repo,request.target,members,request.recent_limit),
        **({"season_evidence": season_evidence} if season_evidence else {}),
        "similarities":similarity_context(media_root,request.target),
        "exclusions":{"watched":sorted(watched),"not_interested":sorted(not_interested)},
        "limitations":[],
        "reanalysis":reanalysis,
    }
    if any(not item["traits"] and any(isinstance(signal.get("rating"), (int, float)) for signal in [*item["viewer"].values(), item["group"] or {}]) for item in season_evidence):
        result["limitations"].append("season_semantic_coverage_partial")
    if reanalysis["due"]:
        result["limitations"].append("taste_reanalysis_due")
    if int((profile.get("evidence") or {}).get("entity_count") or 0) == 0:
        result["limitations"].append("cold_start_no_work_evidence")
    if members:
        agreements.sort(key=lambda item:item["id"]); disagreements.sort(key=lambda item:item["id"])
        term_signals = _couple_term_signals(media_root, members)
        result["couple"]={
            "members":members,
            "agreements":agreements[:20],
            "disagreements":disagreements[:20],
            "term_signals":term_signals,
        }
        if any(item["status"] == "disagreement" for item in term_signals):
            result["limitations"].append("couple_term_disagreement")
    return result