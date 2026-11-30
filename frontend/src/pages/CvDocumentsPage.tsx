import { FormEvent, useEffect, useRef, useState } from "react";
import { api, apiBlob, ApiError } from "../api";

interface UploadedCv {
  id: string;
  version: number;
  original_filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  extracted_text: string;
  created_at: string;
}

const MAX_UPLOAD_BYTES = 5_000_000;
const ALLOWED_TYPES = new Set([
  "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
]);
const ALLOWED_EXTENSION = /\.(pdf|docx)$/i;

function formatBytes(bytes: number): string {
  return `${(bytes / 1024).toFixed(1)} KB`;
}

export default function CvDocumentsPage() {
  const [documents, setDocuments] = useState<UploadedCv[]>([]);
  const [selected, setSelected] = useState<File | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  async function load() {
    try {
      setDocuments(await api<UploadedCv[]>("/cv/documents"));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Network error");
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setStatus(null);
    setError(null);
    if (!selected) {
      setError("Choose a PDF or DOCX file.");
      return;
    }
    if (
      !ALLOWED_TYPES.has(selected.type) ||
      !ALLOWED_EXTENSION.test(selected.name)
    ) {
      setError("Only PDF and DOCX files are supported.");
      return;
    }
    if (selected.size === 0) {
      setError("The selected file is empty.");
      return;
    }
    if (selected.size > MAX_UPLOAD_BYTES) {
      setError("CV files must be at most 5 MB.");
      return;
    }
    const form = new FormData();
    form.append("file", selected);
    setBusy(true);
    try {
      await api<UploadedCv>("/cv/documents", {
        method: "POST",
        body: form,
      });
      setSelected(null);
      if (fileInput.current) fileInput.current.value = "";
      setStatus("CV uploaded.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Network error");
    } finally {
      setBusy(false);
    }
  }

  async function download(document: UploadedCv) {
    setStatus(null);
    setError(null);
    try {
      const blob = await apiBlob(`/cv/documents/${document.id}/download`);
      const url = URL.createObjectURL(blob);
      const anchor = window.document.createElement("a");
      anchor.href = url;
      anchor.download = document.original_filename;
      window.document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Network error");
    }
  }

  return (
    <section>
      <h2>CV documents</h2>
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error}</p>}

      <form aria-label="Upload CV document" onSubmit={submit}>
        <label>
          PDF or DOCX CV
          <input
            ref={fileInput}
            type="file"
            accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            onChange={(e) => setSelected(e.target.files?.[0] ?? null)}
          />
        </label>
        <button type="submit" disabled={busy}>
          {busy ? "Uploading…" : "Upload CV"}
        </button>
      </form>

      <h3>Uploaded documents</h3>
      {documents.length === 0 ? (
        <p>No CV documents uploaded yet.</p>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Version</th>
              <th>File</th>
              <th>Size</th>
              <th>Uploaded</th>
              <th>Extracted text</th>
              <th>Download</th>
            </tr>
          </thead>
          <tbody>
            {documents.map((document) => (
              <tr key={document.id}>
                <td>{document.version}</td>
                <td>{document.original_filename}</td>
                <td>{formatBytes(document.size_bytes)}</td>
                <td>{document.created_at}</td>
                <td>
                  <details>
                    <summary>View text</summary>
                    <pre>{document.extracted_text}</pre>
                  </details>
                </td>
                <td>
                  <button
                    type="button"
                    aria-label={`Download ${document.original_filename}`}
                    onClick={() => void download(document)}
                  >
                    Download
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
