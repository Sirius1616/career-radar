import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../api";

interface Detail {
  job_id: string;
  title: string;
  employer_name: string;
  source_url: string;
  location: string | null;
  job_status: string;
  provenance: Record<string, unknown>;
  sponsorship: Record<string, unknown> | null;
  match: Record<string, unknown> | null;
  saved: { status: string; application_status: string } | null;
}

export default function JobsComparePage() {
  const [params] = useSearchParams();
  const ids = (params.get("ids") ?? "").split(",").filter(Boolean);
  const [jobs, setJobs] = useState<Detail[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (ids.length < 2 || ids.length > 5) {
      setError("Select between 2 and 5 jobs to compare.");
      return;
    }
    api<{ jobs: Detail[] }>("/jobs/compare", {
      method: "POST",
      body: { job_ids: ids },
    })
      .then((body) => {
        setJobs(body.jobs);
        setError(null);
      })
      .catch((err: ApiError) => setError(err.message));
  }, [params]);

  if (error) return <p role="alert">{error}</p>;

  return (
    <section>
      <Link to="/jobs">Back to jobs</Link>
      <h2>Compare jobs</h2>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(16rem, 1fr))", gap: "1rem" }}>
        {jobs.map((job) => (
          <article key={job.job_id}>
            <h3>{job.title}</h3>
            <p>
              {job.employer_name} · {job.location ?? "Location unknown"}
            </p>
            <p>
              <strong>Workflow:</strong> {job.saved?.status ?? "Not saved"}
            </p>
            <p>
              <strong>Verified sponsorship evidence:</strong>{" "}
              {job.sponsorship
                ? String(job.sponsorship.classification)
                : "Not analysed"}
            </p>
            <p>
              <strong>AI-derived match:</strong> {job.match ? String(job.match.score) : "—"}
            </p>
            <a href={job.source_url} target="_blank" rel="noreferrer">
              Official application page
            </a>
          </article>
        ))}
      </div>
    </section>
  );
}
