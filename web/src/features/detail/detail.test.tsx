import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { WebManifest, WebWork } from "../../data/types";
import { WorkDetailView } from "./WorkDetailPage";
import { buildWorkDetailView } from "./selectors";

function work(overrides: Partial<WebWork> = {}): WebWork {
  return {
    id: "arrival-2016",
    identity: {
      format: "movie",
      title_original: "Arrival",
      title_ru: "Прибытие",
      alternate_titles: ["Story of Your Life"],
      year: 2016,
    },
    metadata: {
      external: {
        runtime_min: 116,
        genres: ["genre.science_fiction", "genre.drama"],
        synopsis_short: "Лингвист пытается понять язык пришельцев.",
        directors: [{ name: "Дени Вильнёв" }],
        main_cast: [{ name: "Эми Адамс", character: "Louise Banks" }],
        assets: {
          poster: { provider: "tmdb", path: "/poster.jpg" },
          backdrop: { provider: "tmdb", path: "/backdrop.jpg" },
        },
        external_metrics: { tmdb: { score: 7.6, votes: 19000 } },
      },
    },
    viewer_signals: {
      primary: {
        viewing: { status: "watched" },
        rating: { score: 8.5 },
        reaction: { value: "liked" },
        feedback: { summary: "Умная фантастика без суеты." },
      },
      partner: {
        viewing: { status: "watched" },
        reaction: { value: "mixed" },
      },
    },
    group_signals: {
      couple: {
        rating: { score: 8 },
        feedback: { summary: "Хорошо работает для совместного просмотра." },
      },
    },
    interest: {},
    traits: ["story.intrigue"],
    collections: [],
    provenance: { created_at: "2026-01-01", updated_at: "2026-02-01" },
    ...overrides,
  };
}

function manifest(item = work()): WebManifest {
  return {
    schema_version: 1,
    default_target: "primary",
    targets: { viewers: ["primary", "partner"], groups: { couple: ["primary", "partner"] } },
    vocabulary: {
      "genre.science_fiction": { kind: "genre", label_ru: "Фантастика" },
      "genre.drama": { kind: "genre", label_ru: "Драма" },
    },
    profiles: {},
    recommendations: {},
    works: [item],
  };
}

describe("work detail", () => {
  it("keeps identity and personal signal ahead of the external TMDB rating", () => {
    const data = manifest();
    const view = buildWorkDetailView(data, "arrival-2016", "primary");
    expect(view?.title).toBe("Прибытие");
    expect(view?.activeSignal?.rating).toBe(8.5);
    expect(view?.externalRating).toBe(7.6);

    const { container } = render(<WorkDetailView view={view!} activeTarget="primary" />);
    const text = container.textContent ?? "";
    expect(text.indexOf("8.5"));
    expect(text.indexOf("TMDB")).toBeGreaterThan(text.indexOf("8.5"));
  });

  it("renders primary, partner and couple signals independently without filling missing fields", () => {
    const view = buildWorkDetailView(manifest(), "arrival-2016", "couple")!;
    expect(view.signals.primary?.rating).toBe(8.5);
    expect(view.signals.partner?.rating).toBeNull();
    expect(view.signals.partner?.reaction).toBe("mixed");
    expect(view.signals.couple?.rating).toBe(8);
  });

  it("keeps all configured target contexts visible when some have no signal", () => {
    const sparse = work({
      viewer_signals: {
        primary: {
          viewing: { status: "watched" },
          rating: { score: 8 },
          feedback: { summary: "Хороший." },
        },
      },
      group_signals: {},
    });
    const view = buildWorkDetailView(manifest(sparse), sparse.id, "couple")!;
    const { container } = render(<WorkDetailView view={view} activeTarget="couple" />);
    expect(container.querySelector(".signal-grid")).toHaveClass("signal-grid--3");
    expect(container.querySelectorAll(".signal-panel")).toHaveLength(3);
    expect(screen.getByText("Пока нет общего впечатления.")).toBeInTheDocument();
    expect(screen.getByText("Пока нет впечатления партнёра.")).toBeInTheDocument();
  });

  it("presents the public TMDB score to one decimal place", () => {
    const rated = work({
      metadata: {
        external: {
          external_metrics: { tmdb: { score: 8.272, votes: 18874 } },
        },
      },
    });
    const view = buildWorkDetailView(manifest(rated), rated.id, "primary")!;
    render(<WorkDetailView view={view} activeTarget="primary" />);
    expect(screen.getByText("8.3")).toBeInTheDocument();
    expect(screen.queryByText("8.272")).not.toBeInTheDocument();
  });

  it("does not crash when optional artwork, runtime, synopsis and external metrics are missing", () => {
    const sparse = work({ metadata: { external: {} } });
    const view = buildWorkDetailView(manifest(sparse), sparse.id, "primary")!;
    expect(view.posterUrl).toBeNull();
    expect(view.backdropUrl).toBeNull();
    expect(view.runtimeMin).toBeNull();
    expect(view.synopsis).toBeNull();
    expect(view.externalRating).toBeNull();
    render(<WorkDetailView view={view} activeTarget="primary" />);
    expect(screen.getByRole("heading", { name: "Прибытие" })).toBeInTheDocument();
  });

  it("keeps a read-only fallback when no edit control is supplied", () => {
    const view = buildWorkDetailView(manifest(), "arrival-2016", "primary")!;
    render(<WorkDetailView view={view} activeTarget="primary" />);
    expect(screen.getByTestId("future-edit-boundary")).toHaveTextContent("Режим только для чтения");
  });

  it("renders the legacy edit control beside the published canonical signals", () => {
    const view = buildWorkDetailView(manifest(), "arrival-2016", "primary")!;
    render(<WorkDetailView
      view={view}
      activeTarget="primary"
      editControl={<button type="button">Изменить впечатление</button>}
    />);
    expect(screen.getByText("8.5/10")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Изменить впечатление" })).toBeInTheDocument();
    expect(screen.queryByTestId("future-edit-boundary")).not.toBeInTheDocument();
  });
});


it("renders an independent season rating without filling the whole series rating", () => {
  const item = work({
    identity: { format: "series", title_ru: "Пример" },
    viewer_signals: {},
    group_signals: {},
    seasons: [{ number: 4, viewer_signals: { primary: {
      viewing: { status: "watched" }, rating: { score: 6.5 },
      feedback: { summary: "Отзыв только о четвёртом сезоне." },
    } } }],
  });
  const view = buildWorkDetailView(manifest(item), item.id, "primary")!;
  expect(view.activeSignal).toBeNull();
  expect(view.seasons?.[0]?.signals.primary?.rating).toBe(6.5);
  render(<WorkDetailView view={view} activeTarget="primary" />);
  expect(screen.getByRole("heading", { name: "Сезоны" })).toBeInTheDocument();
  expect(screen.getByText("6.5/10")).toBeInTheDocument();
  expect(screen.getByText("Отзыв только о четвёртом сезоне.")).toBeInTheDocument();
});


it("renders real portraits, gallery and a language-labelled trailer without loading the player before a click", () => {
  const item = work({ metadata: { external: {
    main_cast: [{ name: "Эми Адамс", character: "Louise", profile_path: "/amy.jpg" }, { name: "Другой актёр" }],
    assets: { gallery: [{ provider: "tmdb", path: "/still.jpg" }], trailer: { provider: "youtube", key: "russian0001", language: "ru" } },
  } } });
  const view = buildWorkDetailView(manifest(item), item.id, "primary")!;
  const { container } = render(<WorkDetailView view={view} activeTarget="primary" />);
  expect(view.cast[0].portraitUrl).toContain("/w185/amy.jpg");
  expect(screen.getByText("Другой актёр")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Кадры и трейлер" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Открыть кадр 1" })).toHaveAttribute("href", "https://image.tmdb.org/t/p/w1280/still.jpg");
  expect(screen.getByRole("link", { name: "Трейлер на YouTube (русский)" })).toHaveAttribute("href", "https://www.youtube.com/watch?v=russian0001");
  expect(container.querySelector("iframe")).toBeNull();
});


it("shows the related film's own poster, preserving the selected target and note", () => {
  const item = work({ similarities: { primary: [
    { other: { kind: "canonical", id: "the-martian-2015", title_ru: "Марсианин", title_original: "The Martian", year: 2015 }, terms: ["genre.science_fiction"], note: "Похожая история.", updated_at: "2026-12-07", provenance: { source: "explicit" } },
  ] } });
  const related = work({ id: "the-martian-2015", metadata: { external: { assets: { poster: { provider: "tmdb", path: "/martian.jpg" } } } } });
  const data = manifest(item);
  data.works.push(related);
  const view = buildWorkDetailView(data, item.id, "primary")!;
  expect(view.similarities[0].posterUrl).toBe("https://image.tmdb.org/t/p/w185/martian.jpg");
  const { container } = render(<WorkDetailView view={view} activeTarget="primary" />);
  expect(container.querySelector(".detail-similarities__list img")).toHaveAttribute("src", "https://image.tmdb.org/t/p/w185/martian.jpg");
  expect(screen.getByRole("link", { name: /^Марсианин/ })).toHaveAttribute("href", "#/work/the-martian-2015?target=primary");
  expect(screen.getByText("Похожая история.").closest(".detail-similarity__copy")).toContainElement(screen.getByText("Марсианин"));
  expect(container.querySelector(".detail-similarity__copy img")).toBeNull();
  expect(screen.getByRole("link", { name: "Открыть фильм «Марсианин»" })).toHaveAttribute("href", "#/work/the-martian-2015?target=primary");
  fireEvent.error(container.querySelector(".detail-similarities__list img")!);
  expect(container.querySelector(".detail-similarity--with-poster")).toBeNull();
  expect(container.querySelector(".detail-similarities__list img")).toBeNull();
  expect(screen.getByRole("link", { name: /^Марсианин/ })).toBeInTheDocument();
});

it("keeps a readable related-film entry when artwork is missing or external", () => {
  const item = work({ similarities: { primary: [
    { other: { kind: "canonical", id: "no-art", title_ru: "Без постера", title_original: "No art", year: 2015 }, terms: [], note: null, updated_at: "2026-12-07", provenance: { source: "explicit" } },
    { other: { kind: "external", provider: "tmdb", id: 123, title: "Внешний фильм", year: 2020 }, terms: [], note: null, updated_at: "2026-12-07", provenance: { source: "explicit" } },
  ] } });
  const view = buildWorkDetailView(manifest(item), item.id, "primary")!;
  expect(view.similarities.map((entry) => entry.posterUrl)).toEqual([null, null]);
  const { container } = render(<WorkDetailView view={view} activeTarget="primary" />);
  expect(container.querySelector(".detail-similarities__list img")).toBeNull();
  expect(screen.getByText("Внешний фильм")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Без постера/ })).toBeInTheDocument();
});
