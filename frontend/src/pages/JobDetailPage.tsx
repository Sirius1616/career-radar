import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError } from "../api";

interface Saved {
  id: string;
  job_id: string;
  status: string;
  application_status: string;
  saved_at: string;
  updated_at: string;
}

interface JobDetail {
  job_id: string;
  title: string;
  employer_name: string;
  employer_career_url: string;
  source_url: string;
  description: string;
  location: string | null;
  published_at: string | null;
  first_seen_at: string;
  last_seen_at: string;
  last_checked_at: string | null;
  job_status: string;
  provenance: Record<string, unknown>;
  sponsorship: Record<string, unknown> | null;
  match: Record<string, unknown> | null;
  saved: Saved | null;
}

type Tab = "intelligence" | "provenance" | "original";

export default function JobDetailPage() {
  const { jobId } = useParams();
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [tab, setTab] = useState<Tab>("intelligence");
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      setDetail(await api<JobDetail>(`/jobs/${jobId}/detail`));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Network error");
    }
  }

  useEffect(() => {
    void load();
  }, [jobId]);

  async function setStatus(status: string) {
    try {
      const saved = await api<Saved>(`/jobs/${jobId}/status`, {
        method: "PATCH",
        body: { status },
      });
      setDetail((current) => (current ? { ...current, saved } : current));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Network error");
    }
  }

  if (error) return <p role="alert">{error}</p>;
  if (!detail) return <p>Loading job…</p>;

  const breakdown = (detail.match?.breakdown ?? {}) as Record<
    string,
    { score: number; max: number; evidence: string }
  >;
  const disqualifiers = (detail.match?.disqualifiers ?? []) as Array<{
    code: string;
    message: string;
  }>;

  return (
    <section>
      <Link to="/jobs">Back to jobs</Link>
      <h2>{detail.title}</h2>
      <p>
        {detail.employer_name} · {detail.location ?? "Location unknown"}
      </p>
      <p>
        <a href={detail.source_url} target="_blank" rel="noreferrer">
          Open official application page
        </a>
      </p>
      <div>
        <button type="button" onClick={() => void setStatus("saved")}>
          Save
        </button>
        <button type="button" onClick={() => void setStatus("interesting")}>
          Interesting
        </button>
        <button type="button" onClick={() => void setStatus("rejected")}>
          Reject
        </button>
        <button type="button" onClick={() => void setStatus("applied")}>
          Apply
        </button>
        {detail.saved && (
          <p role="status">
            Workflow: {detail.saved.status} · Application: {detail.saved.application_status}
          </p>
        )}
      </div>
      <nav aria-label="Job detail tabs">
        <button type="button" onClick={() => setTab("intelligence")}>
          Intelligence
        </button>
        <button type="button" onClick={() => setTab("provenance")}>
          Provenance
        </button>
        <button type="button" onClick={() => setTab("original")}>
          Original description
        </button>
      </nav>
      {tab === "intelligence" && (
        <div>
          <h3>AI-derived intelligence</h3>
          <p>
            <strong>Sponsorship classification:</strong>{" "}
            {detail.sponsorship?.classification
              ? String(detail.sponsorship.classification)
              : "Not analysed"}
          </p>
          {detail.match ? (
            <>
              <p>
                <strong>Match score:</strong> {String(detail.match.score)} / 100
              </p>
              <ul>
                {Object.entries(breakdown).map(([name, item]) => (
                  <li key={name}>
                    {name}: {item.score}/{item.max} — {item.evidence}
                  </li>
                ))}
              </ul>
              {disqualifiers.length > 0 && (
                <ul>
                  {disqualifiers.map((item) => (
                    <li key={item.code}>
                      Disqualifier: {item.message}
                    </li>
                  ))}
                </ul>
              )}
            </>
          ) : (
            <p>No stored match data yet.</p>
          )}
        </div>
      )}
      {tab === "provenance" && (
        <div>
          <h3>Verified provenance</h3>
          <p>
            <strong>Source:</strong> {detail.source_url}
          </p>
          <p>
            <strong>Published:</strong> {detail.published_at ?? "Unknown"} ·{" "}
            <strong>First seen:</strong> {detail.first_seen_at} ·{" "}
            <strong>Last seen:</strong> {detail.last_seen_at}
          </p>
          <pre>{JSON.stringify(detail.provenance, null, 2)}</pre>
        </div>
      )}
      {tab === "original" && (
        <div>
          <h3>Original description</h3>
          <pre>{detail.description}</pre>
        </div>
      )}
    </section>
  );
}
