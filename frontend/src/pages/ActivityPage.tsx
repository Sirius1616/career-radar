import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";

interface ActivityCounters {
  discovered: number;
  analysed: number;
  matched: number;
  saved: number;
  prepared: number;
  submitted: number;
}

interface SchedulerState {
  status: string;
  leader: string | null;
  last_heartbeat_at: string | null;
  running: string[];
  paused: string[];
}

interface Workflow {
  name: string;
  cron: string;
  enabled: boolean;
  description: string | null;
  last_run_at: string | null;
  next_run_at: string | null;
}

interface Issue {
  source: string;
  name: string;
  status: string;
  attempts: number;
  error: string | null;
  occurred_at: string | null;
}

interface IssueGroup {
  total: number;
  recent: Issue[];
}

interface Execution {
  id: string;
  workflow_name: string;
  trigger: string;
  status: string;
  attempts: number;
  error: string | null;
  result: Record<string, unknown> | null;
  scheduled_at: string | null;
  started_at: string;
  finished_at: string | null;
}

interface Activity {
  generated_at: string;
  counters: ActivityCounters;
  scheduler: SchedulerState;
  workflows: Workflow[];
  failures: IssueGroup;
  retries: IssueGroup;
  history: Execution[];
}

interface WorkflowMutation {
  enabled: boolean;
}

const REFRESH_MS = 30_000;

function errorText(err: unknown): string {
  return err instanceof ApiError ? err.message : "Network error";
}

function formatDate(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default function ActivityPage() {
  const [activity, setActivity] = useState<Activity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setActivity(await api<Activity>("/activity?limit=100"));
      setError(null);
    } catch (err) {
      setError(errorText(err));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  async function mutate(workflow: string, action: "pause" | "resume" | "trigger") {
    if (action === "trigger") {
      const confirmed = window.confirm(`Trigger ${workflow} now?`);
      if (!confirmed) return;
    }
    const key = `${action}:${workflow}`;
    setBusy(key);
    try {
      const path = `/workflows/${encodeURIComponent(workflow)}/${action}`;
      if (action === "trigger") {
        await api<unknown>(path, { method: "POST" });
      } else {
        const updated = await api<WorkflowMutation>(path, { method: "POST" });
        setActivity((current) =>
          current
            ? {
                ...current,
                workflows: current.workflows.map((item) =>
                  item.name === workflow ? { ...item, enabled: updated.enabled } : item,
                ),
              }
            : current,
        );
      }
      await load();
      setError(null);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  if (error && !activity) return <p role="alert">{error}</p>;
  if (!activity) return <p>Loading activity…</p>;

  return (
    <section>
      <h2>Activity</h2>
      <p role="status">
        Scheduler {activity.scheduler.status} · leader {activity.scheduler.leader ?? "none"} ·
        refreshed {formatDate(activity.generated_at)}
      </p>
      <button type="button" onClick={() => void load()}>
        Refresh
      </button>
      {error && <p role="alert">{error}</p>}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(10rem, 1fr))",
          gap: "1rem",
        }}
      >
        {Object.entries(activity.counters).map(([label, value]) => (
          <article key={label}>
            <h3>{label}</h3>
            <p>{value}</p>
          </article>
        ))}
      </div>
      <h3>Workflow controls</h3>
      <p>
        Running: {activity.scheduler.running.join(", ") || "none"} · Paused:{" "}
        {activity.scheduler.paused.join(", ") || "none"} · Last heartbeat:{" "}
        {formatDate(activity.scheduler.last_heartbeat_at)}
      </p>
      <table>
        <thead>
          <tr>
            <th>Workflow</th>
            <th>Status</th>
            <th>Schedule</th>
            <th>Last run</th>
            <th>Next run</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {activity.workflows.map((workflow) => (
            <tr key={workflow.name}>
              <td>
                <strong>{workflow.name}</strong>
                {workflow.description && <small> — {workflow.description}</small>}
              </td>
              <td>
                {workflow.enabled ? "enabled" : "paused"}
                {activity.scheduler.running.includes(workflow.name) ? " · running" : ""}
              </td>
              <td>{workflow.cron}</td>
              <td>{formatDate(workflow.last_run_at)}</td>
              <td>{formatDate(workflow.next_run_at)}</td>
              <td>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => void mutate(workflow.name, workflow.enabled ? "pause" : "resume")}
                >
                  {workflow.enabled ? "Pause" : "Resume"} {workflow.name}
                </button>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => void mutate(workflow.name, "trigger")}
                >
                  Trigger {workflow.name}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>Execution history</h3>
      <table>
        <thead>
          <tr>
            <th>Workflow</th>
            <th>Trigger</th>
            <th>Status</th>
            <th>Attempts</th>
            <th>Started</th>
            <th>Finished</th>
            <th>Error</th>
          </tr>
        </thead>
        <tbody>
          {activity.history.length === 0 && (
            <tr>
              <td colSpan={7}>No workflow executions yet.</td>
            </tr>
          )}
          {activity.history.map((execution) => (
            <tr key={execution.id}>
              <td>{execution.workflow_name}</td>
              <td>{execution.trigger}</td>
              <td>{execution.status}</td>
              <td>{execution.attempts}</td>
              <td>{formatDate(execution.started_at)}</td>
              <td>{formatDate(execution.finished_at)}</td>
              <td>{execution.error ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>Failures</h3>
      <p>
        {activity.failures.total} failures · {activity.retries.total} retries in progress or repeated
      </p>
      <ul>
        {activity.failures.recent.length === 0 && <li>No recent failures.</li>}
        {activity.failures.recent.map((issue, index) => (
          <li key={`${issue.source}-${issue.name}-${index}`}>
            {issue.source}: {issue.name} · {issue.status} · attempt {issue.attempts} ·{" "}
            {issue.error ?? "no error details"}
          </li>
        ))}
      </ul>
    </section>
  );
}
