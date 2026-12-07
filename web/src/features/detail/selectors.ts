import { tmdbImageUrl } from "../../data/assets";
import type { TargetId, WebManifest, WebWork, WorkSimilarity } from "../../data/types";

type UnknownRecord = Record<string, unknown>;

export type DetailSignal = {
  target: TargetId;
  rating: number | null;
  reaction: string | null;
  viewingStatus: string | null;
  feedbackSummary: string | null;
};

export type DetailPerson = {
  name: string;
  character: string | null;
  portraitUrl: string | null;
};

export type DetailFingerprintTrait = {
  term: string;
  label: string;
  source: string;
  confidence: string;
};

export type DetailSimilarity = {
  key: string;
  kind: "canonical" | "external";
  posterUrl: string | null;
  title: string;
  year: number | null;
  href: string | null;
  terms: string[];
  note: string | null;
  provider: string | null;
};

export type WorkDetailModel = {
  id: string;
  title: string;
  titleOriginal: string | null;
  year: number | null;
  format: string | null;
  runtimeMin: number | null;
  genreLabels: string[];
  synopsis: string | null;
  posterUrl: string | null;
  backdropUrl: string | null;
  directors: DetailPerson[];
  cast: DetailPerson[];
  gallery: { previewUrl: string; fullUrl: string }[];
  trailer: { key: string; language: string | null; label: string; url: string } | null;
  activeSignal: DetailSignal | null;
  signals: Record<TargetId, DetailSignal | null>;
  seasons?: { number: number; title: string | null; signals: Record<TargetId, DetailSignal | null> }[];
  fingerprint: DetailFingerprintTrait[];
  similarities: DetailSimilarity[];
  externalRating: number | null;
  externalVotes: number | null;
};

function record(value: unknown): UnknownRecord | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as UnknownRecord)
    : null;
}

function stringValue(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function numberValue(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function stringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function assetPath(external: UnknownRecord, kind: "poster" | "backdrop"): string | null {
  const asset = record(record(external.assets)?.[kind]);
  return stringValue(asset?.path);
}

function safeImagePath(value: unknown): string | null {
  return typeof value === "string" && /^\/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)$/i.test(value) ? value : null;
}

function galleryFor(external: UnknownRecord): WorkDetailModel["gallery"] {
  const raw = record(external.assets)?.gallery;
  if (!Array.isArray(raw)) return [];
  const paths = new Set<string>();
  for (const item of raw) {
    const entry = record(item);
    const path = safeImagePath(entry?.path);
    if (entry?.provider === "tmdb" && path) paths.add(path);
    if (paths.size >= 8) break;
  }
  return [...paths].map((path) => ({ previewUrl: tmdbImageUrl(path, "w780")!, fullUrl: tmdbImageUrl(path, "w1280")! }));
}

function trailerFor(external: UnknownRecord): WorkDetailModel["trailer"] {
  const entry = record(record(external.assets)?.trailer);
  if (entry?.provider !== "youtube" || typeof entry.key !== "string" || !/^[A-Za-z0-9_-]{11}$/.test(entry.key)) return null;
  const language = typeof entry.language === "string" && /^[a-z]{2}$/.test(entry.language) ? entry.language : null;
  const label = language === "ru" ? "русский" : language === "en" ? "английский" : language ? (new Intl.DisplayNames(["ru"], { type: "language" }).of(language) ?? language) : "язык не указан";
  return { key: entry.key, language, label, url: `https://www.youtube.com/watch?v=${entry.key}` };
}

function people(value: unknown): DetailPerson[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    const entry = record(item);
    const name = stringValue(entry?.name);
    if (!name) return [];
    return [{ name, character: stringValue(entry?.character), portraitUrl: tmdbImageUrl(safeImagePath(entry?.profile_path), "w185") }];
  });
}

function signalFor(work: { viewer_signals?: Record<string, unknown>; group_signals?: Record<string, unknown> }, manifest: WebManifest, target: TargetId): DetailSignal | null {
  const source = manifest.targets.viewers.includes(target)
    ? record(work.viewer_signals?.[target])
    : record(work.group_signals?.[target]);
  if (!source) return null;

  return {
    target,
    rating: numberValue(record(source.rating)?.score),
    reaction: stringValue(record(source.reaction)?.value),
    viewingStatus: stringValue(record(source.viewing)?.status),
    feedbackSummary: stringValue(record(source.feedback)?.summary),
  };
}

function vocabularyLabels(manifest: WebManifest, terms: string[]): string[] {
  return terms.map((term) => manifest.vocabulary[term]?.label_ru ?? term);
}

function fingerprintSourceLabel(source: string): string {
  const labels: Record<string, string> = {
    llm_inferred: "Вывод модели",
    external_source: "Внешний источник",
    manual: "Ручная разметка",
    explicit: "Ручная разметка",
    tmdb: "TMDB",
  };
  return labels[source] ?? "Другой источник";
}

function fingerprintConfidenceLabel(confidence: string): string {
  const labels: Record<string, string> = {
    exact: "Точная",
    high: "Высокая",
    medium: "Средняя",
    low: "Низкая",
    none: "Не указана",
  };
  return labels[confidence] ?? "Не указана";
}

function fingerprintFor(work: WebWork, manifest: WebManifest): DetailFingerprintTrait[] {
  return (work.semantic_fingerprint ?? []).map((trait) => ({
    term: trait.term,
    label: manifest.vocabulary[trait.term]?.label_ru ?? trait.term,
    source: fingerprintSourceLabel(trait.source),
    confidence: fingerprintConfidenceLabel(trait.confidence),
  }));
}

function similarityFor(item: WorkSimilarity, manifest: WebManifest, activeTarget: TargetId): DetailSimilarity {
  const other = item.other;
  if (other.kind === "canonical") {
    const related = manifest.works.find((work) => work.id === other.id);
    const posterPath = related ? safeImagePath(assetPath(related.metadata.external, "poster")) : null;
    return {
      posterUrl: tmdbImageUrl(posterPath, "w185"),
      key: `work:${other.id}`,
      kind: "canonical",
      title: other.title_ru ?? other.title_original ?? other.id,
      year: other.year,
      href: `#/work/${encodeURIComponent(other.id)}?target=${encodeURIComponent(activeTarget)}`,
      terms: vocabularyLabels(manifest, item.terms),
      note: item.note,
      provider: null,
    };
  }
  return {
    key: `external:${other.provider}:${String(other.id)}`,
    kind: "external",
    posterUrl: null,
    title: other.title,
    year: other.year,
    href: null,
    terms: vocabularyLabels(manifest, item.terms),
    note: item.note,
    provider: other.provider.toUpperCase(),
  };
}

function similaritiesFor(work: WebWork, manifest: WebManifest, activeTarget: TargetId): DetailSimilarity[] {
  return (work.similarities?.[activeTarget] ?? []).map((item) => similarityFor(item, manifest, activeTarget));
}

export function buildWorkDetailView(
  manifest: WebManifest,
  workId: string,
  activeTarget: TargetId,
): WorkDetailModel | null {
  const work = manifest.works.find((item) => item.id === workId);
  if (!work) return null;

  const external = work.metadata.external;
  const tmdbMetric = record(record(external.external_metrics)?.tmdb);
  const targets = [...manifest.targets.viewers, ...Object.keys(manifest.targets.groups)];
  const signals = Object.fromEntries(targets.map((target) => [target, signalFor(work, manifest, target)])) as Record<
    TargetId,
    DetailSignal | null
  >;

  return {
    id: work.id,
    title: stringValue(work.identity.title_ru) ?? stringValue(work.identity.title_original) ?? work.id,
    titleOriginal: stringValue(work.identity.title_original),
    year: numberValue(work.identity.year),
    format: stringValue(work.identity.format),
    runtimeMin: numberValue(external.runtime_min),
    genreLabels: vocabularyLabels(manifest, stringArray(external.genres)),
    synopsis: stringValue(external.synopsis_short),
    posterUrl: tmdbImageUrl(assetPath(external, "poster"), "w500"),
    backdropUrl: tmdbImageUrl(assetPath(external, "backdrop"), "w1280"),
    directors: people(external.directors),
    cast: people(external.main_cast),
    gallery: galleryFor(external),
    trailer: trailerFor(external),
    activeSignal: signals[activeTarget] ?? null,
    signals,
    seasons: (work.seasons ?? []).map((season) => ({ number: season.number, title: season.title ?? null, signals: Object.fromEntries(targets.map((target) => [target, signalFor(season, manifest, target)])) })),
    fingerprint: fingerprintFor(work, manifest),
    similarities: similaritiesFor(work, manifest, activeTarget),
    externalRating: numberValue(tmdbMetric?.score),
    externalVotes: numberValue(tmdbMetric?.votes),
  };
}
