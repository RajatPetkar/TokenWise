import { useEffect, useState, useRef } from "react";
import {
  Search,
  MessageSquare,
  CornerDownLeft,
  type LucideIcon,
} from "lucide-react";
import { api, type Chat } from "../api";
import type { Project } from "./Workspace";

type Hit = Chat & { project_id: number | null; turn: number; snippet: string };
export type Action = {
  title: string;
  hint?: string;
  icon: LucideIcon;
  run: () => void;
};
export function Palette({
  actions,
  projects,
  navigate,
}: {
  actions: Action[];
  projects: Project[];
  navigate: (chat: Hit) => void;
}) {
  const [query, search] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [index, select] = useState(0);
  const [status, note] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const term = query.trim();
  useEffect(() => {
    field.current?.focus();
  }, []);
  useEffect(() => {
    if (!term) {
      note("");
      return;
    }
    const ctl = new AbortController();
    note("Searching chats…");
    const timer = setTimeout(async () => {
      try {
        const data = await api<Hit[]>("search?q=" + encodeURIComponent(term), {
          signal: ctl.signal,
        });
        if (!ctl.signal.aborted) {
          setHits(data);
          note("");
        }
      } catch {
        if (!ctl.signal.aborted) note("Could not search chats. Try again.");
      }
    }, 140);
    return () => {
      clearTimeout(timer);
      ctl.abort();
    };
  }, [term]);
  const filtered = actions.filter((a) =>
    (a.title + " " + (a.hint ?? "")).toLowerCase().includes(term.toLowerCase()),
  );
  const rows: Action[] = [
    ...filtered,
    ...hits.map((h) => ({
      title: h.title,
      hint:
        (projects.find((p) => p.id === h.project_id)?.name ?? "Personal") +
        " · " +
        h.snippet,
      icon: MessageSquare,
      run: () => navigate(h),
    })),
  ];
  const selected = Math.min(index, rows.length - 1);
  useEffect(() => {
    document
      .getElementById("action-" + selected)
      ?.scrollIntoView({ block: "nearest" });
  }, [selected]);
  return (
    <div className="palette">
      <div className="palette-input">
        <Search />
        <input
          ref={field}
          role="combobox"
          aria-expanded="true"
          aria-controls="action-list"
          aria-activedescendant={
            selected >= 0 ? "action-" + selected : undefined
          }
          aria-label="Search commands and chats"
          placeholder="Search actions, prompts and replies…"
          value={query}
          maxLength={200}
          onChange={(e) => {
            if (e.target.value.trim() !== term) setHits([]);
            search(e.target.value);
            select(0);
          }}
          onKeyDown={(e) => {
            if (!rows.length || e.nativeEvent.isComposing) return;
            if (e.key === "Enter") {
              e.preventDefault();
              rows[selected].run();
            }
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              select(
                (selected + (e.key === "ArrowDown" ? 1 : -1) + rows.length) %
                  rows.length,
              );
            }
          }}
        />
      </div>
      <div
        id="action-list"
        role="listbox"
        aria-label="Results"
        className="workspace-list"
      >
        {rows.map(({ title, icon: Icon, hint, run }, i) => (
          <button
            type="button"
            role="option"
            key={i}
            id={"action-" + i}
            aria-selected={selected === i}
            tabIndex={-1}
            onClick={run}
          >
            <Icon />
            <span className="min-w-0">
              <span className="block truncate">{title}</span>
              {hint && <small className="block truncate">{hint}</small>}
            </span>
            {selected === i && <CornerDownLeft className="ml-auto" />}
          </button>
        ))}
      </div>
      <small role="status">
        {status ||
          (!rows.length
            ? "No matching actions or chats."
            : "↑ ↓ to move · Enter to open · Esc to close")}
      </small>
    </div>
  );
}
