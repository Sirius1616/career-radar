import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "../api";

type SkillCategory = "skill" | "language" | "framework" | "tool";

interface Skill {
  name: string;
  category: SkillCategory;
}

interface Experience {
  employer: string;
  title: string;
  start_date: string;
  end_date: string | null;
  description: string | null;
}

interface Education {
  institution: string;
  qualification: string;
  start_date: string | null;
  end_date: string | null;
}

interface Project {
  name: string;
  description: string | null;
  url: string | null;
}

interface Certification {
  name: string;
  issuer: string | null;
  issued_on: string | null;
}

interface Achievement {
  id?: string;
  description: string;
  metric: string | null;
  is_verified: boolean;
}

interface Profile {
  professional_summary: string | null;
  github_url: string | null;
  portfolio_url: string | null;
  linkedin_url: string | null;
  skills: Skill[];
  experiences: Experience[];
  education: Education[];
  projects: Project[];
  certifications: Certification[];
  achievements: Achievement[];
}

const EMPTY: Profile = {
  professional_summary: null,
  github_url: null,
  portfolio_url: null,
  linkedin_url: null,
  skills: [],
  experiences: [],
  education: [],
  projects: [],
  certifications: [],
  achievements: [],
};

const SKILL_CATEGORIES: SkillCategory[] = [
  "skill",
  "language",
  "framework",
  "tool",
];

function textOrNull(value: string): string | null {
  return value === "" ? null : value;
}

function replaceAt<T extends object>(
  items: T[],
  index: number,
  patch: Partial<T>,
): T[] {
  return items.map((item, position) =>
    position === index ? { ...item, ...patch } : item,
  );
}

function removeAt<T>(items: T[], index: number): T[] {
  return items.filter((_, position) => position !== index);
}

function invalidUrl(value: string | null): boolean {
  if (!value) return false;
  try {
    const url = new URL(value);
    return url.protocol !== "http:" && url.protocol !== "https:";
  } catch {
    return true;
  }
}

function validate(profile: Profile): string | null {
  if ((profile.professional_summary?.length ?? 0) > 10000) {
    return "Professional summary must be at most 10000 characters.";
  }
  for (const [label, value] of [
    ["GitHub URL", profile.github_url],
    ["Portfolio URL", profile.portfolio_url],
    ["LinkedIn URL", profile.linkedin_url],
  ] as const) {
    if (invalidUrl(value)) return `${label} must be a valid http(s) URL.`;
  }
  for (const skill of profile.skills) {
    if (!skill.name.trim()) return "Skill name is required.";
    if (skill.name.length > 100) return "Skill name must be at most 100 characters.";
  }
  for (const item of profile.experiences) {
    if (!item.employer.trim() || !item.title.trim()) {
      return "Experience employer and title are required.";
    }
    if (item.employer.length > 200 || item.title.length > 200) {
      return "Experience employer and title must be at most 200 characters.";
    }
    if (!item.start_date) return "Experience start date is required.";
    if ((item.description?.length ?? 0) > 5000) {
      return "Experience description must be at most 5000 characters.";
    }
  }
  for (const item of profile.education) {
    if (!item.institution.trim() || !item.qualification.trim()) {
      return "Education institution and qualification are required.";
    }
    if (item.institution.length > 200 || item.qualification.length > 200) {
      return "Education institution and qualification must be at most 200 characters.";
    }
  }
  for (const item of profile.projects) {
    if (!item.name.trim()) return "Project name is required.";
    if (item.name.length > 200) return "Project name must be at most 200 characters.";
    if ((item.description?.length ?? 0) > 5000) {
      return "Project description must be at most 5000 characters.";
    }
    if (invalidUrl(item.url)) return "Project URL must be a valid http(s) URL.";
  }
  for (const item of profile.certifications) {
    if (!item.name.trim()) return "Certification name is required.";
    if (item.name.length > 200) {
      return "Certification name must be at most 200 characters.";
    }
    if ((item.issuer?.length ?? 0) > 200) {
      return "Certification issuer must be at most 200 characters.";
    }
  }
  for (const item of profile.achievements) {
    if (!item.description.trim()) return "Achievement description is required.";
    if (item.description.length > 5000) {
      return "Achievement description must be at most 5000 characters.";
    }
    if ((item.metric?.length ?? 0) > 200) {
      return "Achievement metric must be at most 200 characters.";
    }
  }
  return null;
}

export default function ProfilePage() {
  const [profile, setProfile] = useState<Profile>(EMPTY);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api<Profile>("/profile")
      .then((loaded) => {
        if (active) setProfile(loaded);
      })
      .catch((err: unknown) => {
        if (active && !(err instanceof ApiError && err.status === 404)) {
          setError(err instanceof ApiError ? err.message : "Network error");
        }
      });
    return () => {
      active = false;
    };
  }, []);

  function update(patch: Partial<Profile>) {
    setProfile((current) => ({ ...current, ...patch }));
  }

  function updateSkill(index: number, patch: Partial<Skill>) {
    setProfile((current) => ({
      ...current,
      skills: replaceAt(current.skills, index, patch),
    }));
  }

  function updateExperience(index: number, patch: Partial<Experience>) {
    setProfile((current) => ({
      ...current,
      experiences: replaceAt(current.experiences, index, patch),
    }));
  }

  function updateEducation(index: number, patch: Partial<Education>) {
    setProfile((current) => ({
      ...current,
      education: replaceAt(current.education, index, patch),
    }));
  }

  function updateProject(index: number, patch: Partial<Project>) {
    setProfile((current) => ({
      ...current,
      projects: replaceAt(current.projects, index, patch),
    }));
  }

  function updateCertification(index: number, patch: Partial<Certification>) {
    setProfile((current) => ({
      ...current,
      certifications: replaceAt(current.certifications, index, patch),
    }));
  }

  function updateAchievement(index: number, patch: Partial<Achievement>) {
    setProfile((current) => ({
      ...current,
      achievements: replaceAt(current.achievements, index, patch),
    }));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const validationError = validate(profile);
    if (validationError) {
      setStatus(null);
      setError(validationError);
      return;
    }
    setBusy(true);
    setStatus(null);
    setError(null);
    try {
      const saved = await api<Profile>("/profile", {
        method: "PUT",
        body: {
          professional_summary: profile.professional_summary,
          github_url: profile.github_url,
          portfolio_url: profile.portfolio_url,
          linkedin_url: profile.linkedin_url,
          skills: profile.skills,
          experiences: profile.experiences,
          education: profile.education,
          projects: profile.projects,
          certifications: profile.certifications,
          achievements: profile.achievements.map((item) => ({
            description: item.description,
            metric: item.metric,
            is_verified: item.is_verified,
          })),
        },
      });
      setProfile(saved);
      setStatus("Profile saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Network error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit}>
      <h2>Profile</h2>
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error}</p>}

      <label>
        Professional summary
        <textarea
          maxLength={10000}
          value={profile.professional_summary ?? ""}
          onChange={(e) => update({ professional_summary: textOrNull(e.target.value) })}
        />
      </label>
      <fieldset>
        <legend>Links</legend>
        <label>
          GitHub URL
          <input
            type="url"
            value={profile.github_url ?? ""}
            onChange={(e) => update({ github_url: textOrNull(e.target.value) })}
          />
        </label>
        <label>
          Portfolio URL
          <input
            type="url"
            value={profile.portfolio_url ?? ""}
            onChange={(e) => update({ portfolio_url: textOrNull(e.target.value) })}
          />
        </label>
        <label>
          LinkedIn URL
          <input
            type="url"
            value={profile.linkedin_url ?? ""}
            onChange={(e) => update({ linkedin_url: textOrNull(e.target.value) })}
          />
        </label>
      </fieldset>

      <fieldset>
        <legend>Skills</legend>
        {profile.skills.map((skill, index) => (
          <div key={index}>
            <label>
              Skill name
              <input
                maxLength={100}
                value={skill.name}
                onChange={(e) => updateSkill(index, { name: e.target.value })}
              />
            </label>
            <label>
              Category
              <select
                value={skill.category}
                onChange={(e) =>
                  updateSkill(index, { category: e.target.value as SkillCategory })
                }
              >
                {SKILL_CATEGORIES.map((category) => (
                  <option key={category} value={category}>
                    {category}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              aria-label={`Remove skill ${index + 1}`}
              onClick={() => update({ skills: removeAt(profile.skills, index) })}
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() =>
            update({
              skills: [...profile.skills, { name: "", category: "skill" }],
            })
          }
        >
          Add skill
        </button>
      </fieldset>

      <fieldset>
        <legend>Experience</legend>
        {profile.experiences.map((item, index) => (
          <div key={index}>
            <label>
              Employer
              <input
                maxLength={200}
                value={item.employer}
                onChange={(e) => updateExperience(index, { employer: e.target.value })}
              />
            </label>
            <label>
              Title
              <input
                maxLength={200}
                value={item.title}
                onChange={(e) => updateExperience(index, { title: e.target.value })}
              />
            </label>
            <label>
              Start date
              <input
                type="date"
                value={item.start_date}
                onChange={(e) => updateExperience(index, { start_date: e.target.value })}
              />
            </label>
            <label>
              End date
              <input
                type="date"
                value={item.end_date ?? ""}
                onChange={(e) => updateExperience(index, { end_date: textOrNull(e.target.value) })}
              />
            </label>
            <label>
              Description
              <textarea
                maxLength={5000}
                value={item.description ?? ""}
                onChange={(e) =>
                  updateExperience(index, { description: textOrNull(e.target.value) })
                }
              />
            </label>
            <button
              type="button"
              aria-label={`Remove experience ${index + 1}`}
              onClick={() =>
                update({ experiences: removeAt(profile.experiences, index) })
              }
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() =>
            update({
              experiences: [
                ...profile.experiences,
                {
                  employer: "",
                  title: "",
                  start_date: "",
                  end_date: null,
                  description: null,
                },
              ],
            })
          }
        >
          Add experience
        </button>
      </fieldset>

      <fieldset>
        <legend>Education</legend>
        {profile.education.map((item, index) => (
          <div key={index}>
            <label>
              Institution
              <input
                maxLength={200}
                value={item.institution}
                onChange={(e) => updateEducation(index, { institution: e.target.value })}
              />
            </label>
            <label>
              Qualification
              <input
                maxLength={200}
                value={item.qualification}
                onChange={(e) => updateEducation(index, { qualification: e.target.value })}
              />
            </label>
            <label>
              Start date
              <input
                type="date"
                value={item.start_date ?? ""}
                onChange={(e) =>
                  updateEducation(index, { start_date: textOrNull(e.target.value) })
                }
              />
            </label>
            <label>
              End date
              <input
                type="date"
                value={item.end_date ?? ""}
                onChange={(e) =>
                  updateEducation(index, { end_date: textOrNull(e.target.value) })
                }
              />
            </label>
            <button
              type="button"
              aria-label={`Remove education ${index + 1}`}
              onClick={() => update({ education: removeAt(profile.education, index) })}
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() =>
            update({
              education: [
                ...profile.education,
                {
                  institution: "",
                  qualification: "",
                  start_date: null,
                  end_date: null,
                },
              ],
            })
          }
        >
          Add education
        </button>
      </fieldset>

      <fieldset>
        <legend>Projects</legend>
        {profile.projects.map((item, index) => (
          <div key={index}>
            <label>
              Project name
              <input
                maxLength={200}
                value={item.name}
                onChange={(e) => updateProject(index, { name: e.target.value })}
              />
            </label>
            <label>
              Description
              <textarea
                maxLength={5000}
                value={item.description ?? ""}
                onChange={(e) =>
                  updateProject(index, { description: textOrNull(e.target.value) })
                }
              />
            </label>
            <label>
              Project URL
              <input
                type="url"
                value={item.url ?? ""}
                onChange={(e) => updateProject(index, { url: textOrNull(e.target.value) })}
              />
            </label>
            <button
              type="button"
              aria-label={`Remove project ${index + 1}`}
              onClick={() => update({ projects: removeAt(profile.projects, index) })}
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() =>
            update({
              projects: [
                ...profile.projects,
                { name: "", description: null, url: null },
              ],
            })
          }
        >
          Add project
        </button>
      </fieldset>

      <fieldset>
        <legend>Certifications</legend>
        {profile.certifications.map((item, index) => (
          <div key={index}>
            <label>
              Certification name
              <input
                maxLength={200}
                value={item.name}
                onChange={(e) => updateCertification(index, { name: e.target.value })}
              />
            </label>
            <label>
              Issuer
              <input
                maxLength={200}
                value={item.issuer ?? ""}
                onChange={(e) =>
                  updateCertification(index, { issuer: textOrNull(e.target.value) })
                }
              />
            </label>
            <label>
              Issued on
              <input
                type="date"
                value={item.issued_on ?? ""}
                onChange={(e) =>
                  updateCertification(index, { issued_on: textOrNull(e.target.value) })
                }
              />
            </label>
            <button
              type="button"
              aria-label={`Remove certification ${index + 1}`}
              onClick={() =>
                update({ certifications: removeAt(profile.certifications, index) })
              }
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() =>
            update({
              certifications: [
                ...profile.certifications,
                { name: "", issuer: null, issued_on: null },
              ],
            })
          }
        >
          Add certification
        </button>
      </fieldset>

      <fieldset>
        <legend>Achievements</legend>
        {profile.achievements.map((item, index) => (
          <div key={item.id ?? index}>
            <label>
              Achievement description
              <textarea
                maxLength={5000}
                value={item.description}
                onChange={(e) =>
                  updateAchievement(index, { description: e.target.value })
                }
              />
            </label>
            <label>
              Metric
              <input
                maxLength={200}
                value={item.metric ?? ""}
                onChange={(e) =>
                  updateAchievement(index, { metric: textOrNull(e.target.value) })
                }
              />
            </label>
            <label>
              Verified by Career Radar
              <input
                type="checkbox"
                checked={item.is_verified}
                disabled
                onChange={() => undefined}
              />
            </label>
            <button
              type="button"
              aria-label={`Remove achievement ${index + 1}`}
              onClick={() =>
                update({ achievements: removeAt(profile.achievements, index) })
              }
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() =>
            update({
              achievements: [
                ...profile.achievements,
                { description: "", metric: null, is_verified: false },
              ],
            })
          }
        >
          Add achievement
        </button>
      </fieldset>

      <button type="submit" disabled={busy}>
        {busy ? "Saving…" : "Save profile"}
      </button>
    </form>
  );
}
