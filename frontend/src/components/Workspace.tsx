import { useState } from "react";
import { Check, Folder, Pencil, Plus, Trash2, UserRound } from "lucide-react";
import { api } from "../api";
import "./workspace.css";

export type Project = {
  id: number;
  name: string;
  instructions: string;
  share: boolean;
};
export type Template = {
  id?: number;
  name: string;
  command: string;
  body: string;
};
export const personal: Project = {
  id: 0,
  name: "Personal",
  instructions: "",
  share: false,
};

export function applyTemplate(template: Template, input: string) {
  return template.body.includes("{{input}}")
    ? template.body.replaceAll("{{input}}", () => input)
    : template.body + (input ? "\n\n" + input : "");
}

export function expandCommand(text: string, templates: Template[]) {
  const match = text.match(/^\/([a-z][\w-]*)(?:\s+([\s\S]*))?$/i);
  const t =
    match && templates.find((t) => t.command === match[1].toLowerCase());
  return t ? applyTemplate(t, match?.[2] ?? "") : text;
}

function mutate<T>(path: string, method: string, body?: unknown) {
  return api<T>(path, {
    method,
    headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
    body: JSON.stringify(body),
  });
}

type Entry = Project | Template;
export function Workspace({
  projects,
  current,
  templates,
  pick,
  insert,
  updateProjects,
  updateTemplates,
  kind,
}: {
  projects: Project[];
  current: Project;
  templates: Template[];
  pick: (project: Project) => void;
  insert: (template: Template) => void;
  updateProjects: (items: Project[]) => void;
  updateTemplates: (items: Template[]) => void;
  kind: "Projects" | "Templates";
}) {
  const projectMode = kind === "Projects";
  const noun = projectMode ? "project" : "template";
  const [draft, edit] = useState<Entry>();
  const [removing, confirm] = useState(false);
  const [busy, wait] = useState(false);
  const [error, warn] = useState("");
  function start(row?: Entry) {
    edit(row);
    confirm(false);
    warn("");
  }
  async function save() {
    if (!draft || busy) return;
    wait(true);
    warn("");
    const path = kind.toLowerCase() + (draft.id ? "/" + draft.id : "");
    const method = removing ? "DELETE" : draft.id ? "PUT" : "POST";
    try {
      const result = await mutate<Entry>(
        path,
        method,
        removing ? undefined : draft,
      );
      if (projectMode) {
        const rest = projects.filter((p) => p.id !== draft.id);
        updateProjects(removing ? rest : [...rest, result as Project]);
        if (removing && current.id === draft.id) pick(personal);
        if (!removing && !draft.id) pick(result as Project);
      } else {
        const rest = templates.filter((t) => !draft.id || t.id !== draft.id);
        updateTemplates(removing ? rest : [...rest, result as Template]);
      }
      start();
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
    }
  }
  if (draft)
    return (
      <form
        className="workspace"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        {removing ? (
          <>
            <strong>Delete “{draft.name}”?</strong>
            <small>
              {projectMode
                ? "All chats, instructions, memories and training runs in this project will be permanently deleted. Usage totals are retained."
                : "The command will be removed. Past chats are kept."}
            </small>
          </>
        ) : (
          <>
            <label>
              {projectMode ? "Project name" : "Template name"}
              <input
                required
                autoFocus
                maxLength={64}
                value={draft.name}
                onChange={(e) => edit({ ...draft, name: e.target.value })}
                placeholder={
                  projectMode ? "Website redesign" : "Review a pull request"
                }
              />
            </label>
            {"instructions" in draft ? (
              <>
                <label>
                  Project instructions
                  <textarea
                    rows={5}
                    maxLength={4000}
                    value={draft.instructions}
                    onChange={(e) =>
                      edit({ ...draft, instructions: e.target.value })
                    }
                    placeholder="Describe your goals, preferred style or tools…"
                  />
                </label>
                <label className="share-choice">
                  <input
                    type="checkbox"
                    checked={draft.share}
                    onChange={(e) =>
                      edit({ ...draft, share: e.target.checked })
                    }
                  />
                  Include instructions in cloud requests
                </label>
                <small>
                  Applies to Cloud and Auto fallback. Saved memory stays local.
                  Earlier replies may include project details.
                </small>
              </>
            ) : (
              <>
                <label>
                  Slash command
                  <div className="command-name">
                    /
                    <input
                      aria-label="Slash command"
                      required
                      pattern="[a-z][a-z0-9_\-]*"
                      maxLength={32}
                      value={draft.command}
                      placeholder="review"
                      onChange={(e) =>
                        edit({
                          ...draft,
                          command: e.target.value
                            .toLowerCase()
                            .replace(/^\//, ""),
                        })
                      }
                    />
                  </div>
                </label>
                <label>
                  Prompt
                  <textarea
                    required
                    maxLength={8000}
                    rows={5}
                    value={draft.body}
                    onChange={(e) => edit({ ...draft, body: e.target.value })}
                    placeholder="Review this change for bugs and suggest tests.&#10;&#10;{{input}}"
                  />
                </label>
                <small>
                  Use <code>{"{{input}}"}</code> where your text belongs.
                  Otherwise it goes at the end.
                </small>
              </>
            )}
          </>
        )}
        {error && <small role="alert">{error}</small>}
        <div className="flex gap-2 items-center">
          {draft.id && !removing ? (
            <button
              type="button"
              disabled={busy}
              aria-label={"Delete " + noun}
              onClick={() => confirm(true)}
            >
              <Trash2 />
              Delete
            </button>
          ) : null}
          <button
            className="ml-auto"
            type="button"
            disabled={busy}
            onClick={() => start()}
          >
            Cancel
          </button>
          <button
            className="new"
            disabled={
              busy ||
              !draft.name.trim() ||
              ("body" in draft && !draft.body.trim())
            }
          >
            {busy ? "Saving…" : removing ? "Confirm delete" : "Save " + noun}
          </button>
        </div>
      </form>
    );
  const rows: Entry[] = projectMode ? [personal, ...projects] : templates;
  return (
    <div className="workspace">
      <small>
        {projectMode
          ? "Each project has its own chats, instructions and memory."
          : "Select a prompt to insert it into your draft. Templates are available across projects."}
      </small>
      <div className="workspace-list">
        {rows.map((row) => (
          <div
            className="workspace-row"
            key={"command" in row ? row.command : row.id}
          >
            <button
              onClick={() => ("command" in row ? insert(row) : pick(row))}
            >
              {"command" in row ? (
                <code>/{row.command}</code>
              ) : row.id ? (
                <Folder />
              ) : (
                <UserRound />
              )}
              <span className="truncate">{row.name}</span>
              {projectMode && current.id === row.id && (
                <Check className="good ml-auto" />
              )}
            </button>
            {!!row.id && (
              <button
                aria-label={"Edit " + row.name}
                onClick={() => start(row)}
              >
                <Pencil />
              </button>
            )}
          </div>
        ))}
      </div>
      <button
        className="new"
        onClick={() =>
          start(
            projectMode
              ? { ...personal, name: "" }
              : { name: "", command: "", body: "" },
          )
        }
      >
        <Plus />
        New {noun}
      </button>
    </div>
  );
}
