import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ProfilePage from "./ProfilePage";

const saved = {
  user_id: "u1",
  professional_summary: "Backend engineer",
  github_url: "https://github.com/example",
  portfolio_url: null,
  linkedin_url: null,
  skills: [{ name: "Python", category: "language" }],
  experiences: [
    {
      employer: "Example Corp",
      title: "Engineer",
      start_date: "2024-01-01",
      end_date: null,
      description: "Built APIs",
    },
  ],
  education: [
    {
      institution: "Example University",
      qualification: "BSc",
      start_date: "2018-09-01",
      end_date: "2022-06-01",
    },
  ],
  projects: [
    {
      name: "Project Radar",
      description: "A project",
      url: "https://example.com/project",
    },
  ],
  certifications: [
    {
      name: "Cloud Certificate",
      issuer: "Cloud Org",
      issued_on: "2025-01-15",
    },
  ],
  achievements: [
    {
      id: "a1",
      description: "Shipped a service",
      metric: "20% faster",
      is_verified: false,
    },
  ],
};

function json(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mockApi(handler: (path: string, init: RequestInit | undefined) => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(handler));
}

beforeEach(() => {
  localStorage.setItem("career_radar_token", "dummy");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ProfilePage", () => {
  it("loads all profile sections from the API", async () => {
    mockApi(() => Promise.resolve(json(saved)));
    render(
      <MemoryRouter>
        <ProfilePage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByDisplayValue("Example Corp")).toBeInTheDocument());
    expect(screen.getByDisplayValue("Python")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Example University")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Project Radar")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Cloud Certificate")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Shipped a service")).toBeInTheDocument();
  });

  it("saves edited profile data and strips achievement identifiers", async () => {
    let sentBody: Record<string, unknown> | undefined;
    mockApi((path, init) => {
      if (init?.method === "PUT") {
        sentBody = JSON.parse(init.body as string);
        return Promise.resolve(json(saved));
      }
      if (path.endsWith("/profile")) return Promise.resolve(json(saved));
      return Promise.resolve(json(null, 404));
    });
    render(
      <MemoryRouter>
        <ProfilePage />
      </MemoryRouter>,
    );
    await waitFor(() => screen.getByDisplayValue("Backend engineer"));
    fireEvent.change(screen.getByLabelText("Professional summary"), {
      target: { value: "Updated summary" },
    });
    await userEvent.click(screen.getByRole("button", { name: /save profile/i }));
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("Profile saved."),
    );
    expect(sentBody?.professional_summary).toBe("Updated summary");
    expect(sentBody?.achievements).toEqual([
      {
        description: "Shipped a service",
        metric: "20% faster",
        is_verified: false,
      },
    ]);
  });

  it("blocks invalid client-side edits before calling the API", async () => {
    const put = vi.fn(() => Promise.resolve(json(saved)));
    mockApi((_path, init) => {
      if (init?.method === "PUT") return put();
      return Promise.resolve(json({ detail: "Profile not created yet" }, 404));
    });
    render(
      <MemoryRouter>
        <ProfilePage />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Add skill" }));
    await userEvent.click(screen.getByRole("button", { name: /save profile/i }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Skill name is required."),
    );
    expect(put).not.toHaveBeenCalled();
  });

  it("shows server validation errors", async () => {
    mockApi((_path, init) => {
      if (init?.method === "PUT") {
        return Promise.resolve(json({ detail: "Invalid profile payload" }, 422));
      }
      return Promise.resolve(json(saved));
    });
    render(
      <MemoryRouter>
        <ProfilePage />
      </MemoryRouter>,
    );
    await waitFor(() => screen.getByDisplayValue("Example Corp"));
    await userEvent.click(screen.getByRole("button", { name: /save profile/i }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Invalid profile payload"),
    );
  });
});
