import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import JobsComparePage from "./JobsComparePage";

function job(id: string, title: string) {
  return {
    job_id: id,
    title,
    employer_name: "Northwind",
    source_url: `https://example.com/${id}`,
    location: "London, UK",
    job_status: "analysed",
    provenance: { feed_metadata: { source: "feed" } },
    sponsorship: { classification: "explicitly_available" },
    match: { score: 88 },
    saved: { status: "interesting", application_status: "not_applied" },
  };
}

beforeEach(() => {
  localStorage.setItem("career_radar_token", "dummy");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("JobsComparePage", () => {
  it("renders selected jobs side by side from the mocked API", async () => {
    const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
      expect(init?.method).toBe("POST");
      expect(JSON.parse(init?.body as string)).toEqual({ job_ids: ["job-1", "job-2"] });
      return Promise.resolve(
        new Response(JSON.stringify({ jobs: [job("job-1", "Backend Engineer"), job("job-2", "Data Engineer")] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter initialEntries={["/jobs/compare?ids=job-1,job-2"]}>
        <Routes>
          <Route path="/jobs/compare" element={<JobsComparePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Backend Engineer")).toBeInTheDocument();
    expect(screen.getByText("Data Engineer")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Official application page" })).toHaveLength(2);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
  });
});
