import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import JobDetailPage from "./JobDetailPage";

const detail = {
  job_id: "job-1",
  title: "Backend Engineer",
  employer_name: "Northwind",
  employer_career_url: "https://example.com/careers",
  source_url: "https://example.com/job-1",
  description: "Original full description with salary and skills.",
  location: "London, UK",
  published_at: "2026-11-01T00:00:00Z",
  first_seen_at: "2026-11-02T00:00:00Z",
  last_seen_at: "2026-11-03T00:00:00Z",
  last_checked_at: "2026-11-04T00:00:00Z",
  job_status: "analysed",
  provenance: { feed_metadata: { source: "feed" }, dedupe_key: "abc" },
  sponsorship: { classification: "explicitly_available", evidence: [] },
  match: {
    score: 88,
    breakdown: {
      skills: { score: 24, max: 24, evidence: "Python matched" },
    },
    disqualifiers: [],
  },
  saved: null,
};

function mockApi(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(handler));
}

beforeEach(() => {
  localStorage.setItem("career_radar_token", "dummy");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("JobDetailPage", () => {
  it("labels AI-derived intelligence separately from verified provenance", async () => {
    mockApi(() =>
      Promise.resolve(
        new Response(JSON.stringify(detail), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    render(
      <MemoryRouter initialEntries={["/jobs/job-1/detail"]}>
        <Routes>
          <Route path="/jobs/:jobId/detail" element={<JobDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByText("Backend Engineer");
    expect(screen.getByText("AI-derived intelligence")).toBeInTheDocument();
    expect(screen.getByText(/Python matched/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Provenance" }));
    expect(screen.getByText("Verified provenance")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Original description" }));
    expect(
      screen.getByText("Original full description with salary and skills."),
    ).toBeInTheDocument();
  });

  it("updates workflow status through the API", async () => {
    mockApi((_url, init) => {
      const body =
        init?.method === "PATCH"
          ? {
              id: "saved-1",
              job_id: "job-1",
              status: "interesting",
              application_status: "not_applied",
              saved_at: "2026-11-30T00:00:00Z",
              updated_at: "2026-11-30T00:00:00Z",
            }
          : detail;
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });

    render(
      <MemoryRouter initialEntries={["/jobs/job-1/detail"]}>
        <Routes>
          <Route path="/jobs/:jobId/detail" element={<JobDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByText("Backend Engineer");
    await userEvent.click(screen.getByRole("button", { name: "Interesting" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Workflow: interesting");
  });
});
