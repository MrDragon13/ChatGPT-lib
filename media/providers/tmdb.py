from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from media.domain.errors import ProviderUnavailableError
from media.providers.base import CanonicalMetadata, ProviderCandidate

RequestJson = Callable[[str, Mapping[str, str]], Mapping[str, Any]]

TMDB_GENRE_TERM_BY_ID = {
    878: "genre.science_fiction",
    18: "genre.drama",
    28: "genre.action",
    12: "genre.adventure",
    35: "genre.comedy",
    80: "genre.crime",
    9648: "genre.mystery",
    53: "genre.thriller",
}


def _year(value: str | None) -> int | None:
    if not value or len(value) < 4:
        return None
    try:
        return int(value[:4])
    except ValueError:
        return None


def _default_request_json(url: str, headers: Mapping[str, str]) -> Mapping[str, Any]:
    request = Request(url, headers=dict(headers))
    with urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("TMDB response must be an object")
    return payload


def _image_path(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)", value, re.IGNORECASE) is not None


def _select_trailer(videos: list[Mapping[str, Any]], original_language: str | None) -> dict[str, Any] | None:
    candidates = [
        item for item in videos
        if item.get("site") == "YouTube" and item.get("type") == "Trailer"
        and isinstance(item.get("key"), str)
        and re.fullmatch(r"[A-Za-z0-9_-]{11}", item["key"])
    ]
    if not candidates:
        return None

    def rank(item: Mapping[str, Any]) -> tuple[int, bool, str]:
        language = item.get("iso_639_1")
        priority = 0 if language == "ru" else 1 if language == "en" else 2 if language and language == original_language else 3
        return priority, item.get("official") is not True, item["key"]

    selected = min(candidates, key=rank)
    language = selected.get("iso_639_1")
    return {"provider": "youtube", "key": selected["key"],
            "language": language if isinstance(language, str) and re.fullmatch(r"[a-z]{2}", language) else None}


class TMDBProvider:
    def __init__(self, token: str, request_json: RequestJson | None = None):
        self.token = token
        self.request_json = request_json or _default_request_json
        self.base_url = "https://api.themoviedb.org/3"

    def _get(self, path: str, params: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        try:
            return self.request_json(url, {"Authorization": f"Bearer {self.token}", "Accept": "application/json"})
        except ProviderUnavailableError:
            raise
        except Exception as exc:
            raise ProviderUnavailableError(f"TMDB request failed: {exc}") from exc

    def search_work(self, title: str, year: int | None = None) -> list[ProviderCandidate]:
        payload = self._get("/search/multi", {"query": title, "language": "ru-RU", "include_adult": "false"})
        candidates: list[ProviderCandidate] = []
        for item in payload.get("results") or []:
            media_type = item.get("media_type")
            if media_type not in {"movie", "tv"}:
                continue
            localized = item.get("title") if media_type == "movie" else item.get("name")
            original = item.get("original_title") if media_type == "movie" else item.get("original_name")
            date_value = item.get("release_date") if media_type == "movie" else item.get("first_air_date")
            if not isinstance(item.get("id"), int):
                continue
            candidates.append(ProviderCandidate(media_type, item["id"], str(localized or original or ""), str(original or localized or ""), _year(date_value)))
        return candidates

    def find_by_imdb(self, imdb_id: str) -> list[ProviderCandidate]:
        payload = self._get(f"/find/{imdb_id}", {"external_source": "imdb_id", "language": "ru-RU"})
        candidates: list[ProviderCandidate] = []
        for item in payload.get("movie_results") or []:
            if not isinstance(item.get("id"), int):
                continue
            localized = item.get("title")
            original = item.get("original_title")
            candidates.append(
                ProviderCandidate(
                    "movie",
                    item["id"],
                    str(localized or original or ""),
                    str(original or localized or ""),
                    _year(item.get("release_date")),
                )
            )
        for item in payload.get("tv_results") or []:
            if not isinstance(item.get("id"), int):
                continue
            localized = item.get("name")
            original = item.get("original_name")
            candidates.append(
                ProviderCandidate(
                    "tv",
                    item["id"],
                    str(localized or original or ""),
                    str(original or localized or ""),
                    _year(item.get("first_air_date")),
                )
            )
        return candidates

    def fetch_work(self, media_type: str, provider_id: int) -> CanonicalMetadata:
        payload = self._get(f"/{media_type}/{provider_id}", {"language": "ru-RU", "append_to_response": "external_ids,credits,release_dates,content_ratings,images,videos", "include_image_language": "null", "include_video_language": "ru,en,null"})
        localized = payload.get("title") if media_type == "movie" else payload.get("name")
        original = payload.get("original_title") if media_type == "movie" else payload.get("original_name")
        date_value = payload.get("release_date") if media_type == "movie" else payload.get("first_air_date")
        year = _year(date_value)
        show_type = payload.get("type") if media_type == "tv" else None
        canonical_format = "movie" if media_type == "movie" else ("miniseries" if show_type == "Miniseries" else "series")
        external_ids = payload.get("external_ids") or {}
        identity: dict[str, Any] = {
            "format": canonical_format,
            "title_original": str(original or localized or f"TMDB {provider_id}"),
            "title_ru": str(localized or original or f"TMDB {provider_id}"),
            "year": year,
            "release_date": date_value or None,
            "external_ids": {"tmdb": {"media_type": media_type, "id": provider_id}, "imdb": external_ids.get("imdb_id") or None},
        }
        runtime = payload.get("runtime")
        if runtime is None and media_type == "tv":
            episode_runtime = payload.get("episode_run_time") or []
            runtime = episode_runtime[0] if episode_runtime else None
        crew = (payload.get("credits") or {}).get("crew") or []
        cast = (payload.get("credits") or {}).get("cast") or []
        directors = [self._person(person) for person in crew if person.get("job") == "Director"]
        writers = [self._person(person) for person in crew if person.get("job") in {"Writer", "Screenplay", "Teleplay"}]
        status_raw = str(payload.get("status") or "")
        status = "completed" if status_raw in {"Released", "Ended"} else "cancelled" if status_raw == "Canceled" else "ongoing" if status_raw in {"Returning Series", "In Production", "Planned"} else "unknown"
        genre_items = payload.get("genres") or []
        mapped_genres = [TMDB_GENRE_TERM_BY_ID[item["id"]] for item in genre_items if item.get("id") in TMDB_GENRE_TERM_BY_ID]
        unmapped_genre_ids = tuple(dict.fromkeys(item["id"] for item in genre_items if isinstance(item.get("id"), int) and item["id"] not in TMDB_GENRE_TERM_BY_ID))
        external: dict[str, Any] = {
            "genres": mapped_genres,
            "runtime_min": runtime,
            "original_language": payload.get("original_language"),
            "countries": [str(item.get("iso_3166_1")) for item in payload.get("production_countries") or [] if item.get("iso_3166_1")],
            "production_status": status,
            "synopsis_short": payload.get("overview") or None,
            "directors": directors,
            "writers": writers,
            "main_cast": [self._person(person, character=True) for person in cast[:12]],
            "assets": {},
            "external_metrics": {"tmdb": {"score": payload.get("vote_average"), "votes": payload.get("vote_count"), "observed_at": datetime.now(timezone.utc).date().isoformat()}},
            "provenance": {"provider": "tmdb", "provider_id": provider_id, "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")},
        }
        if payload.get("poster_path"):
            external["assets"]["poster"] = {"provider": "tmdb", "path": payload["poster_path"]}
        if payload.get("backdrop_path"):
            external["assets"]["backdrop"] = {"provider": "tmdb", "path": payload["backdrop_path"]}
        gallery = []
        seen = {payload.get("backdrop_path")}
        for image in (payload.get("images") or {}).get("backdrops") or []:
            path = image.get("file_path")
            if image.get("iso_639_1") is not None or not _image_path(path) or path in seen:
                continue
            seen.add(path)
            gallery.append({"provider": "tmdb", "path": path})
            if len(gallery) == 8:
                break
        if gallery:
            external["assets"]["gallery"] = gallery
        trailer = _select_trailer((payload.get("videos") or {}).get("results") or [], payload.get("original_language"))
        if trailer:
            external["assets"]["trailer"] = trailer
        if not external["assets"]:
            external.pop("assets")
        return CanonicalMetadata(identity=identity, external=external, unmapped_genre_ids=unmapped_genre_ids)

    @staticmethod
    def _person(person: Mapping[str, Any], character: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {"name": str(person.get("name") or "")}
        if character:
            result["character"] = person.get("character") or None
        if _image_path(person.get("profile_path")):
            result["profile_path"] = person["profile_path"]
        if isinstance(person.get("id"), int):
            result["external_ids"] = {"tmdb": person["id"]}
        return result
