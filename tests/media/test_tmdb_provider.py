import json
from pathlib import Path

import pytest

from media.domain.errors import ProviderUnavailableError
from media.providers.base import ProviderCandidate
from media.providers.tmdb import TMDBProvider

FIXTURES = Path(__file__).parents[1] / "fixtures" / "tmdb"


def fake_request(url, headers):
    if "/search/multi" in url:
        return json.loads((FIXTURES / "search_arrival.json").read_text(encoding="utf-8"))
    if "/movie/329865" in url:
        return json.loads((FIXTURES / "movie_arrival.json").read_text(encoding="utf-8"))
    raise AssertionError(url)


def test_tmdb_normalizes_arrival_identity_and_provenance():
    provider = TMDBProvider("token", request_json=fake_request)
    candidates = provider.search_work("Arrival", 2016)
    assert [(c.media_type, c.provider_id) for c in candidates] == [("movie", 329865)]
    metadata = provider.fetch_work("movie", 329865)
    assert metadata.identity["title_original"] == "Arrival"
    assert metadata.identity["title_ru"] == "Прибытие"
    assert metadata.identity["year"] == 2016
    assert metadata.identity["external_ids"]["tmdb"] == {"media_type": "movie", "id": 329865}
    assert metadata.identity["external_ids"]["imdb"] == "tt2543164"
    assert metadata.external["runtime_min"] == 116
    assert metadata.external["provenance"]["provider"] == "tmdb"
    assert metadata.external["directors"][0]["name"] == "Denis Villeneuve"


def test_search_filters_out_person_results():
    assert all(
        candidate.media_type in {"movie", "tv"}
        for candidate in TMDBProvider("token", request_json=fake_request).search_work("Arrival")
    )


def test_provider_wraps_transport_failure():
    def broken(url, headers):
        raise OSError("offline")

    with pytest.raises(ProviderUnavailableError):
        TMDBProvider("token", request_json=broken).search_work("Arrival")


def test_find_by_imdb_returns_movie_and_tv_candidates():
    seen_urls: list[str] = []

    def request_json(url, headers):
        seen_urls.append(url)
        return {
            "movie_results": [
                {
                    "id": 329865,
                    "title": "Прибытие",
                    "original_title": "Arrival",
                    "release_date": "2016-11-10",
                }
            ],
            "tv_results": [
                {
                    "id": 123,
                    "name": "Arrival",
                    "original_name": "Arrival",
                    "first_air_date": "2016-01-01",
                }
            ],
        }

    provider = TMDBProvider("token", request_json=request_json)
    assert provider.find_by_imdb("tt2543164") == [
        ProviderCandidate("movie", 329865, "Прибытие", "Arrival", 2016),
        ProviderCandidate("tv", 123, "Arrival", "Arrival", 2016),
    ]
    assert "/find/tt2543164" in seen_urls[0]
    assert "external_source=imdb_id" in seen_urls[0]


def test_fetch_work_reports_unmapped_genre_ids_without_emitting_unknown_terms():
    def request_json(url, headers):
        return {
            "id": 329865,
            "title": "Прибытие",
            "original_title": "Arrival",
            "release_date": "2016-11-10",
            "runtime": 116,
            "original_language": "en",
            "production_countries": [{"iso_3166_1": "US"}],
            "status": "Released",
            "overview": "Overview",
            "genres": [{"id": 878}, {"id": 10749}, {"id": 18}],
            "vote_average": 7.6,
            "vote_count": 18000,
            "external_ids": {"imdb_id": "tt2543164"},
            "credits": {"crew": [], "cast": []},
        }

    metadata = TMDBProvider("token", request_json=request_json).fetch_work("movie", 329865)
    assert metadata.external["genres"] == ["genre.science_fiction", "genre.drama"]
    assert metadata.unmapped_genre_ids == (10749,)


def test_detail_media_selects_russian_trailer_and_real_images():
    def request(url, headers):
        assert "images" in url and "videos" in url
        assert "include_image_language=" in url and "include_video_language=" in url
        return {
            "id": 329865, "title": "Прибытие", "original_title": "Arrival",
            "release_date": "2016-11-10", "backdrop_path": "/hero.jpg",
            "credits": {"cast": [{"id": 1, "name": "Amy Adams", "character": "Louise", "profile_path": "/portrait.jpg"}]},
            "images": {"backdrops": [
                {"file_path": "/hero.jpg", "iso_639_1": None},
                {"file_path": "/still.jpg", "iso_639_1": None},
                {"file_path": "/still.jpg", "iso_639_1": None},
                {"file_path": "/logo.jpg", "iso_639_1": "en"},
                {"file_path": "https://bad.example/x.jpg"},
            ]},
            "videos": {"results": [
                {"site": "YouTube", "type": "Trailer", "key": "english0001", "iso_639_1": "en", "official": True},
                {"site": "YouTube", "type": "Trailer", "key": "russian0001", "iso_639_1": "ru", "official": False},
                {"site": "YouTube", "type": "Teaser", "key": "russian0002", "iso_639_1": "ru", "official": True},
                {"site": "YouTube", "type": "Trailer", "key": "../invalid", "iso_639_1": "ru", "official": True},
            ]},
        }
    external = TMDBProvider("token", request_json=request).fetch_work("movie", 329865).external
    assert external["main_cast"][0]["profile_path"] == "/portrait.jpg"
    assert external["assets"]["gallery"] == [{"provider": "tmdb", "path": "/still.jpg"}]
    assert external["assets"]["trailer"] == {"provider": "youtube", "key": "russian0001", "language": "ru"}


def test_detail_media_falls_back_to_english_and_omits_missing_assets():
    def request(url, headers):
        return {"title": "Arrival", "credits": {"cast": [{"name": "Amy Adams"}]},
                "videos": {"results": [{"site": "YouTube", "type": "Trailer", "key": "english0001", "iso_639_1": "en", "official": True}]}}
    external = TMDBProvider("token", request_json=request).fetch_work("movie", 329865).external
    assert "profile_path" not in external["main_cast"][0]
    assert "gallery" not in external["assets"]
    assert external["assets"]["trailer"]["language"] == "en"
