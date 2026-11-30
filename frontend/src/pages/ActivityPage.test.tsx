import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ActivityPage from "./ActivityPage";

const activity = {
  generated_at: "2026-11-30T10:00:00Z",
  counters: {
    discovered: 12,
    analysed: 9,
    matched: 7,
    saved: 4,
    prepared: 3,
    submitted: 2,
  },
  scheduler: {
    status: "running",
    leader: "worker-a",
    last_heartbeat_at: "2026-11-30T09:59:00Z",
    running: [],
    paused: [],
  },
  workflows: [
    {
      name: "discovery",
      cron: "0 */3 * * *",
      enabled: true,
      description: "Discover jobs",
      last_run_at: "2026-11-30T09:00:00Z",
      next_run_at: "2026-11-30T12:00:00Z",
    },
  ],
  failures: {
    total: 1,
    recent: [
      {
        source: "workflow",
        name: "discovery",
        status: "failed",
        attempts: 3,
        error: "feed offline",
        occurred_at: "2026-11-30T08:00:00Z",
      },
    ],
  },
  retries: {
    total: 1,
    recent: [
      {
        source: "task",
        name: "discovery.run",
        status: "failed",
        attempts: 2,
        error: "timeout",
        occurred_at: "2026-11-30T08:30:00Z",
      },
    ],
  },
  history: [
    {
      id: "execution-1",
      workflow_name: "discovery",
      trigger: "scheduled",
      status: "success",
      attempts: 1,
      error: null,
      result: { queued: 2 },
      scheduled_at: "2026-11-30T09:00:00Z",
      started_at: "2026-11-30T09:00:00Z",
      finished_at: "2026-11-30T09:00:05Z",
    },
  ],
};

function json(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mockApi(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(handler));
}

beforeEach(() => {
  localStorage.setItem("career_radar_token", "dummy");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("ActivityPage", () => {
  it("renders counters, workflow controls, history, and failures", async () => {
    mockApi(() => Promise.resolve(json(activity)));

    render(<ActivityPage />);

    expect(await screen.findByText("discovered")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("0 */3 * * *")).toBeInTheDocument();
    expect(screen.getByText(/feed offline/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /pause discovery/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /trigger discovery/i })).toBeInTheDocument();
  });

  it("pauses a workflow and refreshes the dashboard", async () => {
    let enabled = true;
    const calls: string[] = [];
    mockApi((url, init) => {
      const method = init?.method ?? "GET";
      calls.push(`${method} ${url}`);
      if (method === "POST") {
        enabled = false;
        return Promise.resolve(json({ name: "discovery", enabled }));
      }
      return Promise.resolve(
        json({ ...activity, workflows: activity.workflows.map((item) => ({ ...item, enabled })) }),
      );
    });

    render(<ActivityPage />);
    await screen.findByRole("button", { name: /pause discovery/i });
    await userEvent.click(screen.getByRole("button", { name: /pause discovery/i }));

    expect(await screen.findByRole("button", { name: /resume discovery/i })).toBeInTheDocument();
    expect(calls.some((call) => call.includes("POST") && call.endsWith("/pause"))).toBe(true);
  });

  it("requires confirmation before triggering a workflow", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const calls: string[] = [];
    mockApi((url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      return Promise.resolve(json(activity));
    });

    render(<ActivityPage />);
    await screen.findByRole("button", { name: /trigger discovery/i });
    await userEvent.click(screen.getByRole("button", { name: /trigger discovery/i }));

    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(calls.some((call) => call.includes("POST"))).toBe(false);

    confirm.mockReturnValue(true);
    await userEvent.click(screen.getByRole("button", { name: /trigger discovery/i }));

    await waitFor(() => {
      expect(calls.some((call) => call.includes("POST") && call.endsWith("/trigger"))).toBe(true);
    });
  });
});
