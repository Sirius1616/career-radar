import { FormEvent, useState } from "react";
import { api, ApiError } from "../api";

const PRESETS = ["24h", "7d", "14d", "30d", "90d"] as const;
type Selection = (typeof PRESETS)[number] | "custom" | "all";

interface DiscoveryReport {
  employers_processed: number;
  employers_failed: string[];
  postings_seen: number;
  jobs_new: number;
  jobs_deduplicated: number;
  window_label: string;
}

export default function OverviewPage() {
  const [selection, setSelection] = useState<Selection>("30d");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setStatus(null);
    setError(null);
    try {
      const body =
        selection === "custom"
          ? { start, end }
          : selection === "all"
            ? { preset: null }
            : { preset: selection };
      const report = await api<DiscoveryReport>("/discovery/run", { method: "POST", body });
      setStatus(
        `Discovered ${report.jobs_new} new vacancies and rechecked ${report.jobs_deduplicated} in the ${report.window_label} window.`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Network error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <h2>Overview</h2>
      <form onSubmit={run}>
        <h3>Historical discovery</h3>
        <label>
          Lookback window
          <select
            value={selection}
            onChange={(event) => setSelection(event.target.value as Selection)}
          >
            {PRESETS.map((preset) => (
              <option key={preset} value={preset}>
                Last {preset}
              </option>
            ))}
            <option value="custom">Custom range</option>
            <option value="all">No window</option>
          </select>
        </label>
        {selection === "custom" && (
          <>
            <label>
              From
              <input
                type="date"
                value={start}
                onChange={(event) => setStart(event.target.value)}
              />
            </label>
            <label>
              To
              <input type="date" value={end} onChange={(event) => setEnd(event.target.value)} />
            </label>
          </>
        )}
        <button type="submit" disabled={busy}>
          {busy ? "Running…" : "Run historical discovery"}
        </button>
      </form>
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
