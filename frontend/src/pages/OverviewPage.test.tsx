import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import OverviewPage from "./OverviewPage";

const report = {
  employers_processed: 1,
  employers_failed: [],
  postings_seen: 4,
  jobs_new: 3,
  jobs_deduplicated: 1,
  window_label: "30d",
};

function mockApi(status = 200, body: unknown = report) {
  const fetchMock = vi.fn((_path: string, _init?: RequestInit) =>
    Promise.resolve(
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    ),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.removeItem("career_radar_token");
});

describe("OverviewPage historical discovery", () => {
  it("runs a preset window and reports the result", async () => {
    localStorage.setItem("career_radar_token", "dummy");
    const fetchMock = mockApi();
    render(<OverviewPage />);

    await userEvent.click(screen.getByRole("button", { name: /run historical discovery/i }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(/30d/));
    expect(screen.getByRole("status")).toHaveTextContent(/3 new vacancies/);
    const [path, init] = fetchMock.mock.calls[0];
    expect(path).toContain("/discovery/run");
    expect(JSON.parse(init?.body as string)).toEqual({ preset: "30d" });
  });

  it("submits a custom date range", async () => {
    localStorage.setItem("career_radar_token", "dummy");
    const fetchMock = mockApi();
    render(<OverviewPage />);

    fireEvent.change(screen.getByLabelText(/lookback window/i), {
      target: { value: "custom" },
    });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-11-01" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-11-30" } });
    await userEvent.click(screen.getByRole("button", { name: /run historical discovery/i }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(JSON.parse(fetchMock.mock.calls[0][1]?.body as string)).toEqual({
      start: "2026-11-01",
      end: "2026-11-30",
    });
  });

  it("shows server validation errors", async () => {
    localStorage.setItem("career_radar_token", "dummy");
    mockApi(422, { detail: "custom lookback requires start and end" });
    render(<OverviewPage />);

    await userEvent.click(screen.getByRole("button", { name: /run historical discovery/i }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(/requires start and end/),
    );
  });
});
