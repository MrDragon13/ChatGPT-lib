from pathlib import Path
from uuid import uuid4

import pytest

from media.commands.schema import parse_command
from media.domain.digests import compute_viewer_digest
from media.domain.errors import CommandValidationError
from media.service.media_entry_context import build_media_entry_context
from media.service.reanalysis_status import snapshot_evidence
from media.service.transaction import execute_command
from media.service.web_export import build_web_manifest
from media.tools.common import dump_yaml, load_yaml
from media.tools.build_index import build_index_rows
from media.tools.build_profiles import build_profile
from tests.media.fixture_repo import copy_fixture_repo, prepare_derived


def series_repo(tmp_path):
    root = copy_fixture_repo(tmp_path)
    path = root / "media/data/works/sample-series-2025.yaml"
    dump_yaml(path, {
        "schema_version": 4, "id": "sample-series-2025", "entity_type": "work",
        "identity": {"format": "series", "title_original": "Sample Series",
                     "title_ru": "Пример", "year": 2025},
    })
    prepare_derived(root)
    return root, path


def command(number, *, target="primary", score=6.5, digest=None, event=None, work_id="sample-series-2025"):
    return {
        "schema_version": 1, "operation": "record_media_entry",
        "operation_id": str(uuid4()), "idempotency_key": event or str(uuid4()),
        "work_ref": {"id": work_id}, "season_number": number, "create_if_missing": False,
        "target_updates": [{"target": target, "viewing": {"status": "watched"},
                            "rating": {"score": score, "source": "explicit", "confidence": "exact"},
                            "feedback": {"summary": "Отзыв о сезоне"}}],
        "preconditions": {"expected_viewer_digests": {target: digest or compute_viewer_digest({}, target)}},
    }


def test_season_write_read_and_evidence_are_independent(tmp_path):
    root, path = series_repo(tmp_path)
    before = snapshot_evidence(root / "media", "primary")
    data = command(4)
    assert execute_command(root, parse_command(data)).status == "applied"
    work = load_yaml(path)
    assert not work.get("viewer_signals")
    assert work["seasons"][0]["number"] == 4
    signal = work["seasons"][0]["viewer_signals"]["primary"]
    assert signal["rating"]["score"] == 6.5
    assert signal["viewing"]["status"] == "watched"
    after = snapshot_evidence(root / "media", "primary")
    assert after.checkpoint.material_event_count == before.checkpoint.material_event_count + 1
    assert after.evidence_digest != before.evidence_digest
    data["operation_id"] = str(uuid4())
    assert execute_command(root, parse_command(data)).status == "already_applied"
    assert snapshot_evidence(root / "media", "primary") == after
    assert execute_command(root, parse_command(command(2, score=9))).status == "applied"
    assert execute_command(root, parse_command(command(4, target="partner", score=8))).status == "applied"
    request = parse_command({"schema_version": 1, "operation": "media_entry_context",
                             "work_ref": {"id": "sample-series-2025"}, "season_number": 4, "target": "primary"})
    context = build_media_entry_context(root / "media", request)
    assert context["viewer"]["state"]["rating"]["score"] == 6.5
    assert context["viewer"]["digest"] == compute_viewer_digest(load_yaml(path)["seasons"][1], "primary")
    with pytest.raises(CommandValidationError):
        execute_command(root, parse_command(command(4, score=7)))
    assert not load_yaml(path).get("viewer_signals")


def test_season_rejects_movies_and_negative_numbers(tmp_path):
    root, _ = series_repo(tmp_path)
    with pytest.raises(CommandValidationError):
        parse_command(command(-1))
    with pytest.raises(CommandValidationError):
        execute_command(root, parse_command(command(1, work_id="arrival-2016")))


def test_season_index_profile_and_web_projection(tmp_path):
    root, path = series_repo(tmp_path)
    before = build_profile(root / "media", "primary")
    assert execute_command(root, parse_command(command(4))).status == "applied"
    row = next(r for r in build_index_rows(root / "media") if r["id"] == "sample-series-2025")
    assert not row["viewer"]
    assert row["seasons"][0]["viewer"]["primary"]["rating"] == 6.5
    profile = build_profile(root / "media", "primary")
    assert profile["summary"]["ratings_count"] == before["summary"].get("ratings_count", 0) + 1
    manifest = build_web_manifest(root / "media")
    work = next(w for w in manifest["works"] if w["id"] == row["id"])
    assert work["seasons"][0]["viewer_signals"]["primary"]["rating"]["score"] == 6.5
    assert not work["viewer_signals"]
    assert row["id"] not in {c["id"] for c in manifest["recommendations"]["primary"]["candidates"]}


def test_season_edits_and_semantics_use_independent_scope(tmp_path):
    root, path = series_repo(tmp_path)
    assert execute_command(root, parse_command(command(4))).status == "applied"
    work = load_yaml(path)
    season = work["seasons"][0]
    before = snapshot_evidence(root / "media", "primary")
    edit = {
        "schema_version": 1, "operation": "edit_viewing_feedback",
        "operation_id": str(uuid4()), "work_ref": {"id": work["id"]}, "season_number": 4,
        "target_edits": [{"target": "primary", "set": {"rating": {"score": 8, "source": "explicit", "confidence": "exact"}}}],
        "preconditions": {"expected_viewer_digests": {"primary": compute_viewer_digest(season, "primary")}},
    }
    assert execute_command(root, parse_command(edit)).status == "applied"
    after = snapshot_evidence(root / "media", "primary")
    assert after.checkpoint.material_event_count == before.checkpoint.material_event_count + 1
    edit["operation_id"] = str(uuid4())
    with pytest.raises(CommandValidationError):
        execute_command(root, parse_command(edit))
    semantic = {
        "schema_version": 1, "operation": "set_semantic_fingerprint",
        "operation_id": str(uuid4()), "work_ref": {"id": work["id"]}, "season_number": 4,
        "traits": [{"term": "story.intrigue", "source": "llm_inferred", "confidence": "high"}],
    }
    assert execute_command(root, parse_command(semantic)).status == "applied"
    work = load_yaml(path)
    assert not work.get("metadata")
    assert not work.get("viewer_signals")
    assert snapshot_evidence(root / "media", "primary") == after
    profile = build_profile(root / "media", "primary")
    assert any(e.get("entity_id") == "sample-series-2025#season-4" for e in profile["affinities"]["story.intrigue"]["evidence"])


def test_season_continuation_is_explicit_and_never_uses_watched_season(tmp_path):
    root, path = series_repo(tmp_path)
    assert execute_command(root, parse_command(command(4))).status == "applied"
    next_season = command(5)
    next_season["target_updates"] = [{"target": "primary", "viewing": {"status": "unwatched"}}]
    assert execute_command(root, parse_command(next_season)).status == "applied"
    manifest = build_web_manifest(root / "media")
    candidate = next(c for c in manifest["recommendations"]["primary"]["candidates"] if c["id"] == "sample-series-2025")
    assert candidate["season_number"] == 5
    assert candidate["title_ru"].endswith("сезон 5")
    assert candidate["traits"] == []
    assert candidate["evidence"]["viewing"]["primary"] == "unwatched"
    assert not load_yaml(path).get("viewer_signals")


def test_migration_of_summary_only_review_adds_one_season_event(tmp_path):
    root, path = series_repo(tmp_path)
    old = command(4)
    old.pop("season_number")
    old["target_updates"] = [{"target": "primary", "feedback": {"summary": "Сезон 4: 6,5/10."}}]
    assert execute_command(root, parse_command(old)).status == "applied"
    original = load_yaml(path)["viewer_signals"]["primary"]
    before = snapshot_evidence(root / "media", "primary")
    move = command(4)
    move["target_updates"][0]["feedback"] = original["feedback"]
    assert execute_command(root, parse_command(move)).status == "applied"
    clear = {"schema_version": 1, "operation_id": str(uuid4()), "operation": "edit_viewing_feedback",
             "work_ref": {"id": "sample-series-2025"}, "target_edits": [{"target": "primary", "clear": ["feedback"]}]}
    assert execute_command(root, parse_command(clear)).status == "applied"
    doc = load_yaml(path)
    assert "rating" not in doc["viewer_signals"]["primary"]
    assert "feedback" not in doc["viewer_signals"]["primary"]
    assert doc["viewer_signals"]["primary"]["history"][0] == original["history"][0]
    assert doc["seasons"][0]["viewer_signals"]["primary"]["feedback"] == original["feedback"]
    assert snapshot_evidence(root / "media", "primary").checkpoint.material_event_count == before.checkpoint.material_event_count + 1


def test_season_does_not_invalidate_existing_taste_checkpoint(tmp_path):
    from dataclasses import asdict
    from media.service.reanalysis_status import get_reanalysis_status
    root, path = series_repo(tmp_path)
    before = snapshot_evidence(root / "media", "primary")
    dump_yaml(root / "media/preferences/inferred/primary.yaml", {
        "schema_version": 1, "target": "primary", "hypotheses": [],
        "analysis": {"evidence_checkpoint": asdict(before.checkpoint),
                     "evidence_digest": before.evidence_digest, "algorithm_version": "media-taste-v1"},
    })
    assert execute_command(root, parse_command(command(4))).status == "applied"
    status = get_reanalysis_status(root / "media", "primary")
    assert status.checkpoint_valid
    assert status.outstanding_count == 1
