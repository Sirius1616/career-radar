import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import JobsPage from "./JobsPage";

const jobs = [
  {
    job_id: "job-1",
    title: "Backend Engineer",
    employer_name: "Northwind",
    source_url: "https://example.com/job-1",
    location: "London, UK",
    job_status: "analysed",
    saved_status: "interesting",
    application_status: null,
    score: 88,
    has_disqualifier: false,
    sponsorship_class: "explicitly_available",
  },
  {
    job_id: "job-2",
    title: "Data Engineer",
    employer_name: "Contoso",
    source_url: "https://example.com/job-2",
    location: "Remote",
    job_status: "analysed",
    saved_status: null,
    application_status: null,
    score: 61,
    has_disqualifier: true,
    sponsorship_class: null,
  },
];

function mockApi(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(handler));
}

beforeEach(() => {
  localStorage.setItem("career_radar_token", "dummy");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("JobsPage", () => {
  it("loads jobs and sends selected filters to the API", async () => {
    const calls: string[] = [];
    mockApi((url) => {
      calls.push(url);
      return Promise.resolve(
        new Response(JSON.stringify(jobs), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });

    render(
      <MemoryRouter>
        <JobsPage />
      </MemoryRouter>,
    );
    await screen.findByText("Backend Engineer");

    await userEvent.selectOptions(screen.getByLabelText("Status"), "interesting");
    await userEvent.type(screen.getByLabelText("Minimum match score"), "70");
    await userEvent.click(screen.getByRole("button", { name: /apply filters/i }));

    await waitFor(() => {
      expect(calls.at(-1)).toContain("status=interesting");
      expect(calls.at(-1)).toContain("min_match_score=70");
    });
    expect(screen.getAllByRole("link", { name: /apply/i })[0]).toHaveAttribute(
      "href",
      "https://example.com/job-1",
    );
  });

  it("navigates to comparison with the selected job ids", async () => {
    mockApi(() =>
      Promise.resolve(
        new Response(JSON.stringify(jobs), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    render(
      <MemoryRouter initialEntries={["/jobs"]}>
        <Routes>
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/compare" element={<p>Compare view</p>} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByText("Backend Engineer");
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Compare Backend Engineer" }),
    );
    await userEvent.click(screen.getByRole("checkbox", { name: "Compare Data Engineer" }));
    await userEvent.click(screen.getByRole("button", { name: /compare selected/i }));

    expect(await screen.findByText("Compare view")).toBeInTheDocument();
  });
});
