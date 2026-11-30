import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CvDocumentsPage from "./CvDocumentsPage";

const document = {
  id: "d1",
  version: 2,
  original_filename: "cv.pdf",
  content_type: "application/pdf",
  size_bytes: 2048,
  sha256: "abc123",
  extracted_text: "Python Engineer",
  created_at: "2026-11-30T10:00:00Z",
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

const originalCreateObjectURL = URL.createObjectURL;
const originalRevokeObjectURL = URL.revokeObjectURL;

beforeEach(() => {
  localStorage.setItem("career_radar_token", "dummy");
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    writable: true,
    value: vi.fn(() => "blob:test"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    writable: true,
    value: vi.fn(),
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    writable: true,
    value: originalCreateObjectURL,
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    writable: true,
    value: originalRevokeObjectURL,
  });
});

describe("CvDocumentsPage", () => {
  it("lists uploaded versions and extracted text", async () => {
    mockApi(() => Promise.resolve(json([document])));
    render(
      <MemoryRouter>
        <CvDocumentsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("cv.pdf")).toBeInTheDocument());
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("Python Engineer")).toBeInTheDocument();
  });

  it("uploads a PDF as multipart form data and reloads the list", async () => {
    let uploadInit: RequestInit | undefined;
    mockApi((_path, init) => {
      if (init?.method === "POST") {
        uploadInit = init;
        return Promise.resolve(json(document, 201));
      }
      return Promise.resolve(json([document]));
    });
    render(
      <MemoryRouter>
        <CvDocumentsPage />
      </MemoryRouter>,
    );
    const file = new File([new Uint8Array([37, 80, 68, 70, 45])], "cv.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(screen.getByLabelText("PDF or DOCX CV"), {
      target: { files: [file] },
    });
    await userEvent.click(screen.getByRole("button", { name: "Upload CV" }));
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("CV uploaded."),
    );
    const body = uploadInit?.body as FormData;
    expect((body.get("file") as File).name).toBe("cv.pdf");
    expect(uploadInit?.headers).toMatchObject({ Authorization: "Bearer dummy" });
    expect(
      (uploadInit?.headers as Record<string, string>)["Content-Type"],
    ).toBeUndefined();
  });

  it("rejects unsupported files without calling the upload API", async () => {
    const post = vi.fn(() => Promise.resolve(json(document, 201)));
    mockApi((_path, init) => {
      if (init?.method === "POST") return post();
      return Promise.resolve(json([]));
    });
    render(
      <MemoryRouter>
        <CvDocumentsPage />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByLabelText("PDF or DOCX CV"), {
      target: {
        files: [new File(["notes"], "cv.txt", { type: "text/plain" })],
      },
    });
    await userEvent.click(screen.getByRole("button", { name: "Upload CV" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Only PDF and DOCX files are supported.",
      ),
    );
    expect(post).not.toHaveBeenCalled();
  });

  it("shows server upload errors", async () => {
    mockApi((_path, init) => {
      if (init?.method === "POST") {
        return Promise.resolve(json({ detail: "Unsupported CV file type" }, 415));
      }
      return Promise.resolve(json([]));
    });
    render(
      <MemoryRouter>
        <CvDocumentsPage />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByLabelText("PDF or DOCX CV"), {
      target: {
        files: [new File([new Uint8Array([80, 75, 3, 4])], "cv.docx", {
          type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        })],
      },
    });
    await userEvent.click(screen.getByRole("button", { name: "Upload CV" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Unsupported CV file type"),
    );
  });

  it("downloads an authenticated CV blob", async () => {
    mockApi((path) => {
      if (path === "/cv/documents/d1/download") {
        return Promise.resolve(new Response(new Blob(["cv"]), { status: 200 }));
      }
      return Promise.resolve(json([document]));
    });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    render(
      <MemoryRouter>
        <CvDocumentsPage />
      </MemoryRouter>,
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Download cv.pdf" }),
    );
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(URL.createObjectURL).toHaveBeenCalled();
    await waitFor(() =>
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:test"),
    );
  });
});
