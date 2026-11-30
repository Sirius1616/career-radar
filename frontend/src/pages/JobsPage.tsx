import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "../api";

interface JobSummary {
  job_id: string;
  title: string;
  employer_name: string;
  source_url: string;
  location: string | null;
  job_status: string;
  saved_status: string | null;
  application_status: string | null;
  score: number | null;
  has_disqualifier: boolean;
  sponsorship_class: string | null;
}

const STATUSES = ["saved", "interesting", "rejected", "applied"];
const SPONSORSHIP_CLASSES = [
  "explicitly_available",
  "likely_available",
  "unlikely_available",
  "explicitly_unavailable",
  "unknown",
];

export default function JobsPage() {
  const navigate = useNavigate();
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [status, setStatus] = useState("");
  const [minScore, setMinScore] = useState("");
  const [sponsorship, setSponsorship] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  async function load() {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (minScore) params.set("min_match_score", minScore);
    if (sponsorship) params.set("sponsorship_class", sponsorship);
    const query = params.toString();
    try {
      setJobs(await api<JobSummary[]>(`/jobs${query ? `?${query}` : ""}`));
      setError(null);
      setLoaded(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Network error");
    }
  }

  useEffect(() => {
    void load();
  }, []);

  function toggle(jobId: string) {
    setSelected((current) =>
      current.includes(jobId)
        ? current.filter((item) => item !== jobId)
        : current.length < 5
          ? [...current, jobId]
          : current,
    );
  }

  return (
    <section>
      <h2>Jobs</h2>
      <div>
        <label>
          Status
          <select value={status} onChange={(event) => setStatus(event.target.value)}>
            <option value="">All</option>
            {STATUSES.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </label>
        <label>
          Minimum match score
          <input
            type="number"
            min={0}
            max={100}
            value={minScore}
            onChange={(event) => setMinScore(event.target.value)}
          />
        </label>
        <label>
          Sponsorship
          <select
            value={sponsorship}
            onChange={(event) => setSponsorship(event.target.value)}
          >
            <option value="">All</option>
            {SPONSORSHIP_CLASSES.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </label>
        <button type="button" onClick={() => void load()}>
          Apply filters
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {loaded && jobs.length === 0 && <p>No jobs match these filters.</p>}
      <button
        type="button"
        disabled={selected.length < 2}
        onClick={() => navigate(`/jobs/compare?ids=${selected.join(",")}`)}
      >
        Compare selected ({selected.length})
      </button>
      <table>
        <thead>
          <tr>
            <th>Compare</th>
            <th>Job</th>
            <th>Status</th>
            <th>Match</th>
            <th>Sponsorship</th>
            <th>Official page</th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((job) => (
            <tr key={job.job_id}>
              <td>
                <input
                  type="checkbox"
                  aria-label={`Compare ${job.title}`}
                  checked={selected.includes(job.job_id)}
                  onChange={() => toggle(job.job_id)}
                />
              </td>
              <td>
                <Link to={`/jobs/${job.job_id}/detail`}>{job.title}</Link>
                <small> at {job.employer_name}</small>
              </td>
              <td>{job.saved_status ?? job.job_status}</td>
              <td>
                {job.score ?? "—"}
                {job.has_disqualifier ? " (disqualifier)" : ""}
              </td>
              <td>{job.sponsorship_class ?? "—"}</td>
              <td>
                <a href={job.source_url} target="_blank" rel="noreferrer">
                  Apply
                </a>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
