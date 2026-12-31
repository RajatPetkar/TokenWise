import {
  lazy,
  Suspense,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import {
  ArrowUp,
  Folder,
  BookOpen,
  Command,
  Route,
  Brain,
  ChartNoAxesCombined,
  ChartSpline,
  GraduationCap,
  ChevronDown,
  Cloud,
  CodeXml,
  Cpu,
  FileText,
  Keyboard,
  Lightbulb,
  LockKeyhole,
  Mail,
  MessageSquare,
  Moon,
  PanelLeft,
  Paperclip,
  Plus,
  Search,
  Settings2,
  Square,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import {
  api,
  complete,
  projectQuery,
  type Chat,
  type Config,
  type Mode,
  type ChatMode,
  type Turn,
} from "./api";
const Reply = lazy(() =>
  import("./components/Reply").then((m) => ({ default: m.Reply })),
);
import { Wave } from "./components/Wave";

import { Routing, RoutePreview } from "./components/Routing";
import { Connections } from "./components/Connections";
import { Memory, type Kind } from "./components/Memory";
import { Savings, Counter, type Stats } from "./components/Savings";
import "./phase2.css";
import {
  Workspace,
  personal,
  applyTemplate,
  expandCommand,
  type Project,
  type Template,
} from "./components/Workspace";
import { Palette, type Action } from "./components/Palette";
import { Training } from "./components/Training";
import { Learning } from "./components/Learning";

const starters = [
  ["Fix code", CodeXml, "Find and fix the bug in this code:\n\n"],
  ["Explain", Lightbulb, "Explain the following in simple terms:\n\n"],
  ["Summarize", FileText, "Summarize the main points of this text:\n\n"],
  ["Write email", Mail, "Draft an email about "],
] as const;
type Modal =
  | "Auto routing"
  | "Memory"
  | "Training"
  | "Learning"
  | "Savings"
  | "Connections"
  | "Keyboard shortcuts"
  | "Command palette"
  | "Projects"
  | "Templates"
  | "Delete chat";

export default function App() {
  const [light, theme] = useState(localStorage.theme === "light");
  const [category, categorySelect] = useState<Kind>("preference");
  const [modal, open] = useState<Modal>();
  const [handoff, setHandoff] = useState<Record<number, string>>();
  useEffect(() => {
    if (modal !== "Training") setHandoff(undefined);
  }, [modal]);
  const [mobile, setMobile] = useState(innerWidth <= 760);
  useEffect(() => {
    const resize = () => {
      const isMobile = innerWidth <= 760;
      if (isMobile !== mobile) {
        setMobile(isMobile);
        toggle(!isMobile);
      }
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape" && mobile && !modal) toggle(false);
    };
    window.addEventListener("resize", resize);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("resize", resize);
      window.removeEventListener("keydown", escape);
    };
  }, [mobile, modal]);
  const [sidebar, toggle] = useState(innerWidth > 760);
  const [mode, select] = useState<ChatMode>("auto");
  const [config, configure] = useState<Config>();
  const [stats, setStats] = useState<Stats>();
  const [statsError, statsWarn] = useState(false);
  const [initial, setInitial] = useState<Mode>("local");
  function connect(mode: ChatMode) {
    setInitial(mode === "auto" ? "cloud" : mode);
    open("Connections");
  }
  async function getStats() {
    try {
      setStats(await api<Stats>("savings"));
      statsWarn(false);
    } catch {
      statsWarn(true);
    }
  }
  useEffect(() => {
    void getStats();
    const timer = setInterval(() => {
      if (!document.hidden) void getStats();
    }, 15000);
    return () => clearInterval(timer);
  }, []);
  const [chats, list] = useState<Chat[]>([]);
  const [id, identify] = useState(() => crypto.randomUUID() as string);
  const [turns, show] = useState<Turn[]>([]);
  const [draft, write] = useState("");
  const [generating, setGenerating] = useState<ChatMode>();
  const busy = !!generating;
  const [loading, load] = useState(false);
  const [error, warn] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState(0);
  const project = projects.find((p) => p.id === projectId) ?? personal;
  const [templates, setTemplates] = useState<Template[]>([]);
  const [slashIndex, focusSlash] = useState(0);
  const [hideSlash, dismissSlash] = useState(false);
  const slash =
    !hideSlash && /^\/[a-z0-9_-]*$/i.test(draft)
      ? templates.filter((t) =>
          t.command.startsWith(draft.slice(1).toLowerCase()),
        )
      : [];
  const slashActive = Math.min(slashIndex, slash.length - 1);
  const [jump, setJump] = useState<number>();
  const scope = projectQuery(projectId);
  const [trained, setTrained] = useState<{ id: number; tag: string } | null>(
    null,
  );
  useEffect(() => {
    if (modal) return;
    const ctl = new AbortController();
    const refreshModel = async () => {
      try {
        const active = await api<{ id: number; tag: string } | null>(
          "training/active" + scope,
          { signal: ctl.signal },
        );
        if (!ctl.signal.aborted) setTrained(active);
      } catch {
        if (!ctl.signal.aborted) setTrained(null);
      }
    };
    void refreshModel();
    const timer = setInterval(() => {
      if (!document.hidden) void refreshModel();
    }, 15000);
    return () => {
      ctl.abort();
      clearInterval(timer);
    };
  }, [scope, modal, turns.length]);
  const drafts = useRef(new Map<string, string>());
  const draftKey = (project: number, chat?: string) =>
    project + ":" + (chat ?? "new");
  const activeKey = draftKey(projectId, turns.length ? id : undefined);
  const pendingCursor = useRef<number | undefined>(undefined);
  function insert(t: Template) {
    const input = slash.length ? "" : draft;
    const text = applyTemplate(t, input);
    const cursor = t.body.indexOf("{{input}}");
    write(text);
    close();
    warn("");
    dismissSlash(true);
    if (mobile) toggle(false);
    pendingCursor.current = !input && cursor >= 0 ? cursor : text.length;
  }
  const [target, remove] = useState<Chat>();
  const controller = useRef<AbortController | null>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const feed = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const current = chats.find((c) => c.id === id);
  const active = generating ?? mode;
  const local = active === "local";
  const empty = !turns.length;
  const close = () => open(undefined);
  function problem(err: unknown) {
    warn(
      err instanceof Error ? err.message : "Unexpected error. Please retry.",
    );
  }
  async function refresh() {
    try {
      list(await api<Chat[]>("chats" + scope));
      configure(await api<Config>("config"));
    } catch {
      warn("Cannot reach TokenWise. Start the backend and reload this page.");
    }
  }
  useEffect(() => {
    void refresh();
    void Promise.all([api<Project[]>("projects"), api<Template[]>("templates")])
      .then(([p, t]) => {
        setProjects(p);
        setTemplates(t);
      })
      .catch(() =>
        warn("Could not load projects or templates. Reload to retry."),
      );
  }, []);
  useEffect(() => {
    localStorage.theme = light ? "light" : "dark";
  }, [light]);
  useLayoutEffect(() => {
    if (modal) {
      dialog.current?.showModal();
      if (modal === "Command palette")
        dialog.current?.querySelector("input")?.focus();

      if (modal === "Savings") void getStats();
    } else dialog.current?.close();
  }, [modal]);
  useLayoutEffect(() => {
    const cursor = pendingCursor.current;
    if (cursor === undefined || modal || !composer.current) return;
    pendingCursor.current = undefined;
    composer.current.focus();
    composer.current.setSelectionRange(cursor, cursor);
  });
  useEffect(() => {
    const el = feed.current;
    if (!el?.firstElementChild) return;
    const observer = new ResizeObserver(() => {
      const result = jump && document.getElementById("turn-" + jump);
      if (result) {
        result.scrollIntoView({ block: "start" });
        result.classList.add("search-match");
        setJump(undefined);
        return;
      }
      if (follow.current) el.scrollTop = el.scrollHeight;
    });
    observer.observe(el.firstElementChild);
    return () => observer.disconnect();
  }, [empty, loading, jump]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || modal) return;
      if (e.key.toLowerCase() === "k") {
        e.preventDefault();
        open("Command palette");
      }
      if (e.shiftKey && e.key.toLowerCase() === "o") {
        e.preventDefault();
        void navigate();
      }
      if (e.key === "/") {
        e.preventDefault();
        open("Keyboard shortcuts");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  async function navigate(chat?: Chat, next = projectId, turn?: number) {
    if (busy || loading) return;
    close();
    warn("");
    load(true);
    if (innerWidth <= 760) toggle(false);
    try {
      const targetScope = projectQuery(next);
      const [data, updated] = await Promise.all([
        chat
          ? api<Turn[]>("chats/" + chat.id + targetScope)
          : Promise.resolve([]),
        next !== projectId
          ? api<Chat[]>("chats" + targetScope)
          : Promise.resolve(null),
      ]);
      if (updated) list(updated);
      if (draft && (chat || next !== projectId || turns.length))
        drafts.current.set(activeKey, draft);
      else drafts.current.delete(activeKey);
      setProjectId(next);
      setJump(turn);
      dismissSlash(false);
      identify(chat?.id ?? crypto.randomUUID());
      follow.current = !turn;
      show(data);
      write(drafts.current.get(draftKey(next, chat?.id)) ?? "");
      select(chat ? "local" : "auto");
      requestAnimationFrame(() => composer.current?.focus());
    } catch (err) {
      problem(err);
    } finally {
      load(false);
    }
  }
  async function send(route: ChatMode = mode, text = draft, retry?: number) {
    const prompt = retry ? text.trim() : expandCommand(text, templates).trim();
    if (!prompt || busy || loading) return;
    if (route === "auto" && !config) {
      warn("Refresh provider settings before using Auto.");
      return;
    }
    if (route === "cloud" && (!config?.hasKey || !config.cloud)) {
      connect("cloud");
      return;
    }
    warn("");
    setGenerating(route);
    follow.current = true;
    if (!retry) write("");
    const ctl = new AbortController();
    controller.current = ctl;
    const pending: Turn = {
      id: 0,
      prompt,
      answer: "",
      rating: 0,
      edited: 0,
      meta: {
        provider: route === "cloud" ? config?.name : "Ollama",
        model:
          route === "auto"
            ? "Auto"
            : route === "local" && trained
              ? "Training run #" + trained.id
              : (config?.[route] ?? route),
        mode: route,
        cost: null,
        usage: null,
        reason: "",
      },
    };
    show([...turns, pending]);
    let answer = "";
    try {
      const meta = await complete(
        id,
        route,
        prompt,
        ctl.signal,
        (part) => {
          answer += part;
          show([...turns, { ...pending, answer }]);
        },
        retry,
        config?.provider,
        projectId,
      );
      if (!retry) drafts.current.delete(activeKey);
      show([
        ...turns.map((t) =>
          t.id === retry ? { ...t, savedExample: false } : t,
        ),
        {
          ...pending,
          answer,
          id: meta.id!,
          meta,
          savedExample: meta.savedExample,
        },
      ]);
      await refresh();
    } catch (err) {
      show(turns);
      if (!retry) write((d) => (d ? text + "\n" + d : text));
      if (!ctl.signal.aborted) problem(err);
    } finally {
      void getStats();
      setGenerating(undefined);
      controller.current = null;
      composer.current?.focus();
    }
  }
  async function revise(turn: Turn, changes: Partial<Turn>) {
    try {
      const { savedExample } = await api<{ savedExample: boolean }>(
        "turns/" + turn.id + scope,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(changes),
        },
      );
      show((prev) =>
        prev.map((t) =>
          t.id === turn.id ? { ...t, ...changes, savedExample } : t,
        ),
      );
      return true;
    } catch (err) {
      problem(err);
      return false;
    }
  }
  async function attach(f?: File) {
    if (!f) return;
    const field = composer.current;
    if (f.size > 100000) {
      warn("Choose a text or code file under 100 KB.");
      return;
    }
    try {
      const content = await f.text();
      if (content.includes("\0") || content.includes("\uFFFD"))
        throw Error("Please choose a UTF-8 text or code file.");
      if (!field || composer.current !== field) return;
      write((d) => d + "\n\n" + f.name + ":\n" + content + "\n");
      warn("");
      composer.current?.focus();
    } catch (err) {
      problem(err);
    }
  }
  function pick(p: Project) {
    if (p.id === projectId) close();
    else void navigate(undefined, p.id);
  }
  const actions: Action[] = [
    { title: "New chat", icon: Plus, run: () => void navigate() },
    { title: "Projects", icon: Folder, run: () => open("Projects") },
    { title: "Templates", icon: BookOpen, run: () => open("Templates") },
    { title: "Memory", icon: Brain, run: () => open("Memory") },
    { title: "Learning", icon: GraduationCap, run: () => open("Learning") },
    { title: "Training", icon: ChartSpline, run: () => open("Training") },
    { title: "Savings", icon: ChartNoAxesCombined, run: () => open("Savings") },
    { title: "Auto routing", icon: Route, run: () => open("Auto routing") },
    { title: "Connections", icon: Settings2, run: () => connect(mode) },
    {
      title: light ? "Dark mode" : "Light mode",
      icon: light ? Moon : Sun,
      run: () => {
        theme(!light);
        close();
      },
    },
    {
      title: "Keyboard shortcuts",
      icon: Keyboard,
      run: () => open("Keyboard shortcuts"),
    },
    ...[personal, ...projects].map((p) => ({
      title: "Switch to " + p.name,
      icon: Folder,
      run: () => pick(p),
    })),
    ...templates.map((t) => ({
      title: "/" + t.command,
      hint: t.name,
      icon: Command,
      run: () => insert(t),
    })),
  ];
  const history = (items: Chat[]) => (
    <div className="history">
      {items.map((chat) => (
        <div key={chat.id} className={id === chat.id ? "active" : ""}>
          <button disabled={busy || loading} onClick={() => navigate(chat)}>
            <MessageSquare />
            <span className="truncate">{chat.title}</span>
          </button>
          <button
            title="Delete chat"
            aria-label={"Delete " + chat.title}
            disabled={busy || loading}
            onClick={() => {
              remove(chat);
              open("Delete chat");
            }}
          >
            <Trash2 />
          </button>
        </div>
      ))}
    </div>
  );
  return (
    <div
      className={
        "app flex " + (light ? "light " : "") + (sidebar ? "expanded" : "")
      }
    >
      {sidebar && (
        <>
          <button
            aria-label="Close sidebar"
            className="scrim"
            onClick={() => toggle(false)}
          />
          <aside className="flex flex-col">
            <div className="brand flex items-center gap-2.5">
              <img width="32" alt="" src="/mark.svg" />
              TokenWise
              <button aria-label="Hide sidebar" onClick={() => toggle(false)}>
                <X />
              </button>
            </div>
            <button
              className="project-switch"
              title="Projects"
              aria-label={"Projects · " + project.name}
              disabled={busy || loading}
              onClick={() => open("Projects")}
            >
              <Folder />
              <span className="truncate">{project.name}</span>
              <ChevronDown className="ml-auto" />
            </button>
            <button
              className="new"
              disabled={busy || loading}
              onClick={() => navigate()}
            >
              <Plus />
              New chat
            </button>
            <button
              className="search"
              onClick={() => {
                open("Command palette");
              }}
            >
              <Search />
              Search & commands<kbd>Ctrl K</kbd>
            </button>
            <button
              className="search savings-link"
              onClick={() => open("Savings")}
            >
              <ChartNoAxesCombined />
              Savings
            </button>
            <button
              className="search memory-link"
              onClick={() => {
                categorySelect("preference");
                open("Memory");
              }}
            >
              <Brain />
              Memory
            </button>
            <button className="search" onClick={() => open("Learning")}>
              <GraduationCap /> Learning
            </button>
            <button className="search" onClick={() => open("Training")}>
              <ChartSpline /> Training
            </button>
            <button className="search" onClick={() => open("Templates")}>
              <BookOpen />
              Templates
            </button>
            <h2>Recent chats</h2>
            {chats.length ? (
              history(chats)
            ) : (
              <div className="noChats">
                Your conversations will appear here.
              </div>
            )}
            <div className="bottom mt-auto">
              <button onClick={() => open("Keyboard shortcuts")}>
                <Keyboard />
                Keyboard shortcuts
              </button>
              <button onClick={() => open("Auto routing")}>
                <Route />
                Auto routing
              </button>
              <button onClick={() => connect(mode === "auto" ? "local" : mode)}>
                <Settings2 />
                Connections
              </button>
              <button onClick={() => theme(!light)}>
                {light ? <Moon /> : <Sun />}
                {light ? "Dark" : "Light"} mode
              </button>
            </div>
          </aside>
        </>
      )}
      <main className="flex flex-col flex-1 min-w-0" inert={sidebar && mobile}>
        <header className="flex items-center">
          <button
            title="Toggle sidebar"
            aria-label="Toggle sidebar"
            onClick={() => toggle(!sidebar)}
          >
            <PanelLeft />
          </button>
          <div className="title truncate">{current?.title ?? "New chat"}</div>
          <Counter stats={stats} open={() => open("Savings")} />
          <div className="switch flex" role="group" aria-label="Answer mode">
            <button
              disabled={busy}
              aria-pressed={active === "auto"}
              title="Auto may send this conversation to cloud"
              onClick={() => {
                select("auto");
                warn("");
              }}
            >
              <Route />
              Auto
            </button>
            <button
              aria-pressed={local}
              disabled={busy}
              onClick={() => {
                select("local");
                warn("");
              }}
            >
              <Cpu />
              Local
            </button>
            <button
              aria-pressed={active === "cloud"}
              disabled={busy}
              onClick={() => {
                select("cloud");
                warn("");
              }}
            >
              <Cloud />
              Cloud
            </button>
          </div>
        </header>
        {loading ? (
          <div className="m-auto" role="status">
            Loading chat…
          </div>
        ) : (
          <>
            {!empty && (
              <div
                ref={feed}
                className="feed"
                onScroll={(e) => {
                  const el = e.currentTarget;
                  follow.current =
                    el.scrollHeight - el.scrollTop - el.clientHeight < 90;
                }}
              >
                <div className="column" role="log">
                  <Suspense fallback="Loading…">
                    {turns.map((turn) => (
                      <Reply
                        key={turn.id}
                        turn={turn}
                        cloudName={config?.name ?? "your provider"}
                        memory={() => {
                          categorySelect(
                            turn.savedExample
                              ? "example"
                              : turn.meta.learned === "rule"
                                ? "rule"
                                : "preference",
                          );
                          open("Memory");
                        }}
                        busy={busy}
                        revise={(changes) => revise(turn, changes)}
                        send={(route) => send(route, turn.prompt, turn.id)}
                      />
                    ))}
                  </Suspense>
                </div>
              </div>
            )}
            <div className={empty ? "welcome" : "dock"}>
              <div className="column">
                {empty && (
                  <>
                    <Wave light={light} />
                    <h1>What can I help with?</h1>
                  </>
                )}
                {error && (
                  <div className="error" role="alert">
                    <span>{error}</span>
                    <button onClick={() => connect(mode)}>Connections</button>
                    <button aria-label="Dismiss error" onClick={() => warn("")}>
                      <X />
                    </button>
                  </div>
                )}
                <div className="composer">
                  {!!projectId && (
                    <button
                      className="project-tag"
                      disabled={busy || loading}
                      onClick={() => open("Projects")}
                    >
                      <Folder />
                      <span className="truncate">{project.name}</span>
                      <ChevronDown />
                    </button>
                  )}
                  {project.instructions && active !== "local" && (
                    <small className="project-sharing">
                      {project.share
                        ? "Cloud requests include project instructions"
                        : "Project instructions apply to local answers only"}
                    </small>
                  )}
                  {slash.length > 0 && (
                    <div
                      className="slash-list"
                      id="slash-list"
                      role="listbox"
                      aria-label="Slash commands"
                    >
                      {slash.map((t, i) => (
                        <button
                          role="option"
                          id={"slash-" + i}
                          key={t.command}
                          aria-selected={slashActive === i}
                          onClick={() => insert(t)}
                        >
                          <code>/{t.command}</code>
                          <span className="truncate">{t.name}</span>
                        </button>
                      ))}
                    </div>
                  )}
                  <textarea
                    aria-controls={slash.length ? "slash-list" : undefined}
                    aria-activedescendant={
                      slash.length ? "slash-" + slashActive : undefined
                    }
                    rows={1}
                    ref={composer}
                    aria-label="Message"
                    placeholder="Ask anything or type / for templates"
                    value={draft}
                    onChange={(e) => {
                      write(e.target.value);
                      focusSlash(0);
                      dismissSlash(false);
                    }}
                    onKeyDown={(e) => {
                      if (slash.length && !e.nativeEvent.isComposing) {
                        if (e.key === "Escape") {
                          e.preventDefault();
                          dismissSlash(true);
                          return;
                        }
                        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                          e.preventDefault();
                          const i =
                            (slashActive +
                              (e.key === "ArrowDown" ? 1 : -1) +
                              slash.length) %
                            slash.length;
                          focusSlash(i);
                          document
                            .getElementById("slash-" + i)
                            ?.scrollIntoView({ block: "nearest" });
                          return;
                        }
                        if (
                          (e.key === "Enter" || e.key === "Tab") &&
                          !e.shiftKey
                        ) {
                          e.preventDefault();
                          insert(slash[slashActive]);
                          return;
                        }
                      }
                      if (
                        e.key === "Enter" &&
                        !e.shiftKey &&
                        !e.nativeEvent.isComposing
                      ) {
                        e.preventDefault();
                        void send();
                      }
                    }}
                  />
                  {active === "auto" &&
                    !busy &&
                    !loading &&
                    !modal &&
                    draft.trim() && (
                      <RoutePreview
                        chat={id}
                        project={projectId}
                        prompt={expandCommand(draft, templates).trim()}
                      />
                    )}
                  <div className="tools flex items-center">
                    <input
                      hidden
                      type="file"
                      ref={file}
                      onChange={(e) => {
                        void attach(e.target.files?.[0]);
                        e.target.value = "";
                      }}
                    />
                    <button
                      title="Insert text or code file"
                      aria-label="Insert file"
                      onClick={() => file.current?.click()}
                    >
                      <Paperclip />
                    </button>
                    <button
                      className="model"
                      title={
                        active === "auto"
                          ? "Configure Auto routing"
                          : "Model connections"
                      }
                      onClick={() =>
                        active === "auto"
                          ? open("Auto routing")
                          : local && trained
                            ? open("Training")
                            : connect(mode)
                      }
                    >
                      {active === "auto" ? (
                        <Route />
                      ) : local ? (
                        <Cpu />
                      ) : (
                        <Cloud />
                      )}
                      <span className="truncate">
                        {active === "auto"
                          ? "Auto routing"
                          : local && trained
                            ? "Training run #" + trained.id
                            : (config?.[active] ?? "Connections")}
                      </span>
                      <ChevronDown size={14} />
                    </button>
                    {busy ? (
                      <button
                        className="send"
                        aria-label="Stop generating"
                        onClick={() => controller.current?.abort()}
                      >
                        <Square fill="currentColor" size={16} />
                      </button>
                    ) : (
                      <button
                        className="send"
                        aria-label="Send message"
                        disabled={!draft.trim()}
                        onClick={() =>
                          slash.length ? insert(slash[slashActive]) : send()
                        }
                      >
                        <ArrowUp size={21} />
                      </button>
                    )}
                  </div>
                </div>
                {empty && (
                  <div className="starters flex justify-center flex-wrap">
                    {starters.map(([title, Icon, prefix]) => (
                      <button
                        key={title}
                        onClick={() => {
                          write(prefix + draft);
                          composer.current?.focus();
                        }}
                      >
                        <Icon />
                        {title}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </>
        )}
        <footer>
          {active === "auto" ? (
            <>
              <Route />
              Auto may send this conversation to{" "}
              {config?.name ?? "your cloud provider"}
            </>
          ) : local ? (
            <>
              <LockKeyhole />
              Local mode sends messages only to Ollama
            </>
          ) : (
            <>
              <Cloud />
              Cloud mode sends this conversation to{" "}
              {config?.name ?? "your provider"}
            </>
          )}
        </footer>
      </main>
      <dialog
        aria-label={modal}
        className={
          modal === "Learning"
            ? "learning-modal"
            : modal === "Training"
              ? "training-modal"
              : modal === "Projects" ||
                  modal === "Templates" ||
                  modal === "Command palette"
                ? "workspace-modal"
                : modal === "Auto routing"
                  ? "route-modal"
                  : modal === "Memory"
                    ? "memory-modal"
                    : modal === "Savings"
                      ? "stats-modal"
                      : modal === "Connections"
                        ? "setup-modal"
                        : ""
        }
        ref={dialog}
        onCancel={close}
        onClick={(e) => {
          if (e.target === dialog.current) close();
        }}
      >
        <section>
          <div className="flex items-center justify-between mb-5">
            <h3>{modal}</h3>
            <button aria-label="Close" onClick={close}>
              <X />
            </button>
          </div>
          {(modal === "Projects" || modal === "Templates") && (
            <Workspace
              kind={modal}
              projects={projects}
              current={project}
              templates={templates}
              updateProjects={setProjects}
              updateTemplates={setTemplates}
              pick={pick}
              insert={insert}
            />
          )}
          {modal === "Command palette" && (
            <Palette
              projects={projects}
              actions={
                busy || loading
                  ? actions.filter((a) =>
                      [
                        "Savings",
                        "Memory",
                        "Learning",
                        "Training",
                        "Keyboard shortcuts",
                      ].includes(a.title),
                    )
                  : actions
              }
              navigate={(hit) => {
                if (!busy && !loading)
                  void navigate(hit, hit.project_id ?? 0, hit.turn);
              }}
            />
          )}
          {(modal === "Memory" || modal === "Auto routing") && (
            <small className="scope-label">
              <Folder />
              {project.name}
            </small>
          )}
          {modal === "Auto routing" && (
            <Routing
              project={projectId}
              config={config}
              connect={() => connect("cloud")}
            />
          )}
          {modal === "Learning" && (
            <Learning
              project={projectId}
              name={project.name}
              visit={(chat, turn) =>
                void navigate({ id: chat, title: "" }, projectId, turn)
              }
              train={(selection) => {
                setHandoff(selection);
                open("Training");
              }}
            />
          )}
          {modal === "Training" && (
            <Training
              initial={handoff}
              project={projectId}
              name={project.name}
              memory={() => {
                categorySelect("example");
                open("Memory");
              }}
              connect={() => connect("local")}
              visit={(chat, turn) =>
                void navigate({ id: chat, title: "" }, projectId, turn)
              }
            />
          )}
          {modal === "Memory" && (
            <Memory
              connect={() => connect("local")}
              project={projectId}
              initial={category}
              removed={(turn, kind) =>
                show((previous) =>
                  previous.map((t) =>
                    t.id !== turn
                      ? t
                      : kind === "example"
                        ? { ...t, savedExample: false }
                        : {
                            ...t,
                            meta: {
                              ...t.meta,
                              learned:
                                t.meta.learned
                                  ?.split(" + ")
                                  .filter((k) => k !== kind)
                                  .join(" + ") || undefined,
                            },
                          },
                  ),
                )
              }
            />
          )}
          {modal === "Savings" &&
            (statsError ? (
              <button onClick={getStats}>Cannot load savings. Retry</button>
            ) : stats ? (
              <Savings
                stats={stats}
                prices={
                  config?.inputPrice != null && config.outputPrice != null
                }
                setup={() => connect("cloud")}
              />
            ) : (
              <p role="status">Loading savings…</p>
            ))}
          {modal === "Connections" &&
            (config ? (
              <Connections
                config={config}
                initial={initial}
                saved={(value) => {
                  configure(value);
                  warn("");
                }}
              />
            ) : (
              <button onClick={refresh}>Retry loading settings</button>
            ))}
          {modal === "Keyboard shortcuts" &&
            [
              ["New chat", "Ctrl Shift O"],
              ["Search & commands", "Ctrl K"],
              ["Templates", "/"],
              ["Send", "Enter"],
              ["New line", "Shift Enter"],
              ["Shortcuts", "Ctrl /"],
              ["Close dialog", "Esc"],
            ].map(([name, key]) => (
              <p className="flex" key={key}>
                {name}
                <kbd>{key}</kbd>
              </p>
            ))}
          {modal === "Delete chat" && target && (
            <>
              <p>
                Delete “{target.title}” and all its messages and linked
                memories? Any training runs using those examples will also be
                removed.
              </p>
              <div className="flex gap-3 mt-5">
                <button
                  className="new"
                  onClick={async () => {
                    try {
                      await api("chats/" + target.id + scope, {
                        method: "DELETE",
                      });
                      if (id === target.id) await navigate();
                      await refresh();
                    } catch (err) {
                      problem(err);
                    }
                    close();
                  }}
                >
                  Delete
                </button>
                <button onClick={close}>Cancel</button>
              </div>
            </>
          )}
        </section>
      </dialog>
    </div>
  );
}
