import pytest
from media.commands.schema import parse_command
from media.domain.errors import AmbiguousIdentityError, ProviderUnavailableError
from media.providers.base import CanonicalMetadata, ProviderCandidate
from media.service.transaction import execute_command
from media.tools.common import load_yaml
from tests.media.fixture_repo import copy_fixture_repo
UUID1="123e4567-e89b-42d3-a456-426614174101"; UUID2="123e4567-e89b-42d3-a456-426614174102"
def add(title,year=None,operation_id=UUID1):
    ref={"title":title}
    if year is not None: ref["year"]=year
    return parse_command({"schema_version":1,"operation_id":operation_id,"operation":"add_work","work_ref":ref})
class FakeProvider:
    def __init__(self,candidates=None,fail=False): self.candidates=candidates; self.fail=fail
    def search_work(self,title,year=None):
        if self.fail: raise ProviderUnavailableError("offline")
        return list(self.candidates or [ProviderCandidate("movie",329865,"Прибытие","Arrival",2016)])
    def fetch_work(self,media_type,provider_id):
        if self.fail: raise ProviderUnavailableError("offline")
        return CanonicalMetadata(identity={"format":"movie","title_original":"Arrival","title_ru":"Прибытие","year":2016,"release_date":"2016-11-10","external_ids":{"tmdb":{"media_type":"movie","id":329865},"imdb":"tt2543164"}},external={"runtime_min":116,"genres":["Science Fiction","Drama"],"provenance":{"provider":"tmdb","provider_id":329865,"fetched_at":"2026-10-01T00:00:00Z"}})
def test_existing_tmdb_identity_returns_no_change_not_duplicate(tmp_path):
    root=copy_fixture_repo(tmp_path); provider=FakeProvider(candidates=[ProviderCandidate("movie",329865,"The Arrival Movie","The Arrival Movie",2016)]); result=execute_command(root,add("The Arrival Movie",2016),provider=provider); assert result.status=="no_change"; assert len(list((root/"media/data/works").glob("*.yaml")))==8
def test_add_new_work_creates_canonical_file_and_generated_index(tmp_path):
    root=copy_fixture_repo(tmp_path)
    class NewProvider(FakeProvider):
        def search_work(self,title,year=None): return [ProviderCandidate("movie",777,"Новый фильм","New Film",2025)]
        def fetch_work(self,media_type,provider_id): return CanonicalMetadata(identity={"format":"movie","title_original":"New Film","title_ru":"Новый фильм","year":2025,"external_ids":{"tmdb":{"media_type":"movie","id":777},"imdb":"tt7777777"}},external={"runtime_min":101,"provenance":{"provider":"tmdb","provider_id":777,"fetched_at":"2026-10-01T00:00:00Z"}})
    result=execute_command(root,add("New Film",2025,UUID2),provider=NewProvider()); assert result.status=="applied"; work=load_yaml(root/"media/data/works/new-film-2025.yaml"); assert work["identity"]["external_ids"]["tmdb"]=={"media_type":"movie","id":777}; assert '"id":"new-film-2025"' in (root/"media/generated/index.jsonl").read_text(encoding="utf-8")
def test_multiple_plausible_results_are_ambiguous(tmp_path):
    root=copy_fixture_repo(tmp_path); provider=FakeProvider(candidates=[ProviderCandidate("movie",1,"Twin","Twin",2020),ProviderCandidate("tv",2,"Twin","Twin",2020)])
    with pytest.raises(AmbiguousIdentityError): execute_command(root,add("Twin",2020),provider=provider)
def test_provider_failure_blocks_only_new_provider_dependent_add(tmp_path):
    root=copy_fixture_repo(tmp_path)
    with pytest.raises(ProviderUnavailableError): execute_command(root,add("Brand New",2030),provider=FakeProvider(fail=True))


def test_today_pool_adds_neutral_candidate_without_taste_evidence_and_excludes_watched(tmp_path):
    from media.domain.digests import compute_viewer_digest
    from media.service.reanalysis_status import snapshot_evidence
    from media.service.web_export import build_web_manifest

    root = copy_fixture_repo(tmp_path)
    media_root = root / "media"

    class NewProvider(FakeProvider):
        def fetch_work(self, media_type, provider_id):
            return CanonicalMetadata(
                identity={
                    "format": "movie",
                    "title_original": "Today Candidate",
                    "title_ru": "Кандидат на сегодня",
                    "year": 2025,
                    "external_ids": {"tmdb": {"media_type": "movie", "id": 777}},
                },
                external={
                    "runtime_min": 101,
                    "provenance": {"provider": "tmdb", "provider_id": 777, "fetched_at": "2026-10-01T00:00:00Z"},
                },
            )

    before = snapshot_evidence(media_root, "primary")
    command = parse_command({
        "schema_version": 1,
        "operation_id": UUID1,
        "operation": "add_work",
        "work_ref": {"tmdb_media_type": "movie", "tmdb_id": 777},
    })
    result = execute_command(root, command, provider=NewProvider())
    assert result.status == "applied"

    work_id = "today-candidate-2025"
    work = load_yaml(media_root / "data/works" / f"{work_id}.yaml")
    assert not work.get("viewer_signals")
    assert not work.get("target_states")
    assert snapshot_evidence(media_root, "primary") == before
    manifest = build_web_manifest(media_root)
    candidates = manifest["recommendations"]["primary"]["candidates"]
    candidate = next(item for item in candidates if item["id"] == work_id)
    assert candidate["evidence"]["viewing"]["primary"] is None
    assert candidate["ranking_basis"] == "none"

    feedback = parse_command({
        "schema_version": 1,
        "operation_id": UUID2,
        "idempotency_key": "123e4567-e89b-42d3-a456-426614174103",
        "operation": "record_media_entry",
        "work_ref": {"id": work_id},
        "create_if_missing": False,
        "target_updates": [{"target": "primary", "viewing": {"status": "watched"}}],
        "preconditions": {"expected_viewer_digests": {"primary": compute_viewer_digest(work, "primary")}},
    })
    assert execute_command(root, feedback).status == "applied"
    after = build_web_manifest(media_root)
    assert work_id not in {item["id"] for item in after["recommendations"]["primary"]["candidates"]}
