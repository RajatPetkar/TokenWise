import { useEffect, useState } from "react";
import { LocalLibrary } from "./LocalLibrary";
import {
  Cloud,
  Cpu,
  Download,
  RefreshCw,
  CheckCircle2,
  LockKeyhole,
  MonitorDown,
} from "lucide-react";
import { api, type Config, type Mode, type Profile } from "../api";

type Status = {
  installed: boolean;
  connected: boolean;
  supported: boolean;
  models: string[];
  chatModels?: string[];
  busy: boolean;
  message: string;
  percent: number | null;
  error: boolean;
};

function change<T>(path: string, body: unknown, method = "POST") {
  return api<T>(path, {
    method,
    headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
    body: JSON.stringify(body),
  });
}

function Ollama({
  name,
  set,
  readyToSave,
}: {
  name: string;
  set: (v: string) => void;
  readyToSave: (v: boolean) => void;
}) {
  const [manual, setManual] = useState("");
  const [status, update] = useState<Status>();
  const [error, warn] = useState("");
  const [waiting, wait] = useState(false);
  const [checking, check] = useState(0);
  useEffect(() => {
    let alive = true;
    let timer: number;
    async function refresh() {
      try {
        const s = await api<Status>("ollama");
        if (!alive) return;
        update(s);
        timer = window.setTimeout(refresh, s.busy ? 1100 : 30000);
      } catch {
        if (alive) warn("Could not check Ollama. Try refreshing.");
      } finally {
        if (alive) wait(false);
      }
    }
    refresh();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [checking]);
  async function act(action: string, model = name) {
    wait(true);
    warn("");
    try {
      if (action !== "refresh")
        await change("ollama", {
          action,
          model: action === "pull" ? model : undefined,
        });
      if (action === "pull") set(model);
      check((n) => n + 1);
    } catch (e) {
      warn((e as Error).message);
      wait(false);
    }
  }
  const choices = status?.chatModels ?? status?.models ?? [];
  const ready = choices.some((m) => m === name || m === name + ":latest");
  useEffect(() => {
    readyToSave(ready && !waiting && !status?.busy);
  }, [ready, waiting, status?.busy, readyToSave]);
  const incompatible =
    !ready && status?.models.some((m) => m === name || m === name + ":latest");
  return (
    <>
      <div className="connection-status">
        <div>
          <b>Ollama</b>
          <span className={status?.connected ? "good" : ""}>
            {!status
              ? "Checking…"
              : status.connected
                ? "Connected"
                : status.installed
                  ? "Offline"
                  : "Not installed"}
          </span>
        </div>
        <button
          aria-label="Refresh Ollama"
          title="Refresh Ollama"
          disabled={waiting}
          onClick={() => act("refresh")}
        >
          <RefreshCw />
        </button>
      </div>
      {status && !status.busy && !status.connected && (
        <div className="setup-box">
          {status.installed ? (
            <>
              <small>Start the local server on this computer.</small>
              <button disabled={waiting} onClick={() => act("start")}>
                <Cpu />
                Start and connect
              </button>
            </>
          ) : status.supported ? (
            <>
              <small>
                Install Ollama for your account and start it here. The verified
                Linux download is 1.76 GB. Models download separately.
              </small>
              <button disabled={waiting} onClick={() => act("install")}>
                <Download />
                Install and connect
              </button>
            </>
          ) : (
            <small>
              Automatic installation requires Linux x86-64 with tar and zstd.{" "}
              <a
                href="https://ollama.com/download"
                target="_blank"
                rel="noreferrer"
              >
                Download Ollama
              </a>{" "}
              and refresh.
            </small>
          )}
        </div>
      )}
      {status?.message &&
        (status.busy ||
          status.error ||
          status.message.includes("downloaded")) && (
          <div className="setup-box" role="status">
            <small className={status.error ? "bad" : ""}>
              {status.message} {status.percent !== null && status.percent + "%"}
            </small>
            {status.busy && (
              <>
                <progress
                  aria-label="Setup progress"
                  max="100"
                  value={status.percent ?? undefined}
                />
                <button disabled={waiting} onClick={() => act("cancel")}>
                  Cancel setup
                </button>
              </>
            )}
          </div>
        )}
      {status?.connected && (
        <>
          {choices.length > 0 && (
            <label>
              Installed chat models
              <select
                value={
                  ready
                    ? choices.find((m) => m === name || m === name + ":latest")
                    : ""
                }
                onChange={(e) => set(e.target.value)}
              >
                <option disabled value="">
                  Choose a model
                </option>
                {choices.map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </select>
            </label>
          )}
          {ready ? (
            <small className="good flex gap-2">
              <CheckCircle2 />
              Ready for local chat
            </small>
          ) : (
            !status.busy && (
              <small>
                {incompatible
                  ? "The selected model only supports embeddings. "
                  : ""}
                {choices.length
                  ? "Select an installed chat model or download one below."
                  : "Download a chat model below, then save your selection."}
              </small>
            )
          )}
          <LocalLibrary
            installed={choices}
            disabled={waiting || status.busy}
            pull={(m) => act("pull", m)}
          />
          <details className="local-manual">
            <summary>Download by exact tag</summary>
            <input
              aria-label="Model tag"
              autoComplete="off"
              value={manual}
              onChange={(e) => setManual(e.target.value)}
              placeholder="Model name or name:tag"
            />
            <small>Size may be unknown for custom tags.</small>
            <button
              disabled={!manual.trim() || status.busy || waiting}
              onClick={() => act("pull", manual.trim())}
            >
              <Download />
              Download model
            </button>
          </details>
        </>
      )}
      {error && (
        <small role="alert" className="bad">
          {error}
        </small>
      )}
    </>
  );
}

function CloudSettings({
  profile,
  config,
  saved,
}: {
  profile: Profile;
  config: Config;
  saved: (c: Config) => void;
}) {
  const [key, setKey] = useState("");
  const [remove, clear] = useState(false);
  const [cloud, setCloud] = useState(profile.cloud);
  const [input, setInput] = useState(profile.inputPrice?.toString() ?? "");
  const [output, setOutput] = useState(profile.outputPrice?.toString() ?? "");
  const [models, list] = useState<string[]>();
  const [refresh, reload] = useState(0);
  const [allowKey, allow] = useState(false);
  const [fetching, loading] = useState(false);
  const [pending, wait] = useState(false);
  const [message, note] = useState("");
  const [error, warn] = useState("");
  const [catalogError, report] = useState("");
  const canLoad = key.trim() ? allowKey : profile.hasKey;
  useEffect(() => {
    if (remove || !canLoad) {
      loading(false);
      return;
    }
    let active = true;
    let timer: number;
    let running = false;
    async function sync() {
      if (running || !active) return;
      running = true;
      loading(true);
      window.clearTimeout(timer);
      try {
        const { models } = await change<{ models: string[] }>("cloud/models", {
          provider: profile.id,
          key: key.trim() || undefined,
        });
        if (active) {
          list(models);
          report(
            models.length ? "" : "No chat models were returned for this key.",
          );
        }
      } catch (e) {
        if (active) report((e as Error).message);
      } finally {
        running = false;
        if (active) {
          loading(false);
          timer = window.setTimeout(sync, 300000);
        }
      }
    }
    const focus = () => {
      if (!document.hidden) void sync();
    };
    document.addEventListener("visibilitychange", focus);
    void sync();
    return () => {
      active = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", focus);
    };
  }, [canLoad, profile.id, refresh, key, remove]);
  function choose(value: string) {
    setCloud(value);
    note("");
    warn("");
    setInput(
      value === profile.cloud ? (profile.inputPrice?.toString() ?? "") : "",
    );
    setOutput(
      value === profile.cloud ? (profile.outputPrice?.toString() ?? "") : "",
    );
  }
  const unavailable = models !== undefined && !models.includes(cloud);
  async function save(test = false) {
    wait(true);
    note("");
    warn("");
    try {
      const result = await change<Config>(
        "config",
        {
          provider: profile.id,
          local: config.local,
          cloud: remove ? profile.cloud : cloud,
          key: key.trim() || undefined,
          removeKey: remove,
          inputPrice: remove
            ? profile.inputPrice
            : input === ""
              ? null
              : Number(input),
          outputPrice: remove
            ? profile.outputPrice
            : output === ""
              ? null
              : Number(output),
        },
        "PUT",
      );
      saved(result);
      setKey("");
      allow(false);
      clear(false);
      if (remove) {
        list(undefined);
        choose(profile.cloud);
      }
      note(remove ? "Key removed." : "Changes saved.");
      if (test)
        note((await change<{ message: string }>("cloud/test", {})).message);
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <>
      <div className="connection-status">
        <div>
          <b>API key</b>
          <span className={profile.hasKey ? "good" : ""}>
            {profile.hasKey ? "Key saved" : "No key"}
          </span>
        </div>
        {profile.hasKey && (
          <button
            disabled={pending}
            onClick={() => {
              clear(!remove);
              setKey("");
              allow(false);
              note("");
              report("");
            }}
          >
            {remove ? "Undo" : "Remove key"}
          </button>
        )}
      </div>
      {remove ? (
        <small>Save changes to remove the stored {profile.name} key.</small>
      ) : (
        <>
          <input
            aria-label="API key"
            type="password"
            autoComplete="new-password"
            value={key}
            disabled={pending}
            placeholder={
              profile.hasKey
                ? "Leave blank to keep current key"
                : "Enter your " + profile.name + " API key"
            }
            onChange={(e) => {
              setKey(e.target.value);
              allow(false);
              report("");
              list(undefined);
              note("");
              warn("");
            }}
          />
          <small className="flex items-center gap-2">
            <LockKeyhole />
            Stored on the server when you save.
          </small>
          <div className="model-heading">
            <label htmlFor="cloud-model">Cloud model</label>
            <button
              title="Refresh models"
              disabled={pending || fetching || (!profile.hasKey && !key.trim())}
              onClick={() => {
                allow(true);
                reload((v) => v + 1);
              }}
            >
              <RefreshCw className={fetching ? "animate-spin" : ""} />
              {fetching
                ? "Loading…"
                : key && !allowKey
                  ? "Load models"
                  : "Refresh"}
            </button>
          </div>
          <select
            id="cloud-model"
            value={cloud}
            disabled={pending || !models?.length}
            onChange={(e) => choose(e.target.value)}
          >
            <option value="" disabled>
              {models?.length
                ? "Choose a model"
                : fetching
                  ? "Loading models…"
                  : "Load models with your key"}
            </option>
            {cloud && !models?.includes(cloud) && (
              <option disabled value={cloud}>
                {cloud}
                {unavailable ? " · unavailable" : ""}
              </option>
            )}
            {models?.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
          {catalogError ? (
            <small role="alert" className="bad">
              {catalogError} {models?.length ? "Showing the last list." : ""}
            </small>
          ) : unavailable && cloud ? (
            <small className="bad">
              The saved model is no longer listed. Choose another model.
            </small>
          ) : models ? (
            <small>
              {models.length} {models.length === 1 ? "model" : "models"} ·
              Refreshes every 5 minutes while open.
            </small>
          ) : (
            !fetching && (
              <small>
                {key
                  ? "Select Load models to check this key before saving."
                  : "Enter a key to see models available to your account."}
              </small>
            )
          )}
          <div className="pricing">
            <b>Cloud pricing</b>
            <small>USD per million tokens</small>
          </div>
          <div className="flex gap-3">
            <label>
              Input
              <input
                type="number"
                min="0"
                step="any"
                placeholder="Optional"
                value={input}
                onChange={(e) => setInput(e.target.value)}
              />
            </label>
            <label>
              Output
              <input
                type="number"
                min="0"
                step="any"
                placeholder="Optional"
                value={output}
                onChange={(e) => setOutput(e.target.value)}
              />
            </label>
          </div>
          {profile.id === "openai" && cloud === "gpt-4.1-mini" && (
            <button
              className="preset"
              onClick={() => {
                setInput("0.40");
                setOutput("1.60");
              }}
            >
              Use standard rates · $0.40 / $1.60
            </button>
          )}
        </>
      )}
      {message && (
        <small role="status" className="good">
          {message}
        </small>
      )}
      {error && (
        <small role="alert" className="bad">
          {error}
        </small>
      )}
      <div className="save-row flex gap-2">
        {!remove && (
          <button
            disabled={
              pending ||
              !cloud ||
              unavailable ||
              (!key && !profile.hasKey) ||
              (!!key && !models)
            }
            onClick={() => save(true)}
          >
            Save & test
          </button>
        )}
        <button
          className="new ml-auto"
          disabled={
            pending ||
            (!remove && (!cloud || unavailable || (!!key && !models)))
          }
          onClick={() => save()}
        >
          {pending
            ? "Saving…"
            : remove
              ? "Confirm removal"
              : profile.id !== config.provider
                ? "Use provider"
                : "Save changes"}
        </button>
      </div>
    </>
  );
}

export function Connections({
  config,
  initial,
  saved,
}: {
  config: Config;
  initial: Mode;
  saved: (v: Config) => void;
}) {
  const [tab, select] = useState(initial);
  const [local, setLocal] = useState(config.local);
  const [canSave, readyToSave] = useState(false);
  const [provider, pick] = useState(config.provider);
  const [pending, wait] = useState(false);
  const [error, warn] = useState("");
  const [message, note] = useState("");
  const [ides, setIdes] = useState<{ id: string; name: string }[]>([]);
  const [installing, setInstalling] = useState("");
  const profile = config.providers?.find((p) => p.id === provider) ?? config;
  useEffect(() => {
    api<{ ides: { id: string; name: string }[] }>("ides")
      .then((result) => setIdes(result.ides))
      .catch(() => setIdes([]));
  }, []);
  async function installIde(id: string) {
    setInstalling(id);
    warn("");
    note("");
    try {
      const result = await change<{ message: string }>("ides/install", { id });
      note(result.message);
    } catch (e) {
      warn((e as Error).message);
    } finally {
      setInstalling("");
    }
  }
  async function saveLocal() {
    wait(true);
    warn("");
    note("");
    try {
      saved(await change<Config>("config", { local }, "PUT"));
      note("Changes saved.");
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <div className="connections">
      <div className="switch flex">
        <button aria-pressed={tab === "local"} onClick={() => select("local")}>
          <Cpu />
          Ollama
        </button>
        <button aria-pressed={tab === "cloud"} onClick={() => select("cloud")}>
          <Cloud />
          Cloud
        </button>
      </div>
      {tab === "local" ? (
        <>
          <Ollama
            name={local}
            readyToSave={readyToSave}
            set={(v) => {
              setLocal(v);
              note("");
            }}
          />
          {error && (
            <small role="alert" className="bad">
              {error}
            </small>
          )}
          {message && (
            <small role="status" className="good">
              {message}
            </small>
          )}
          <div className="save-row flex">
            <button
              className="new ml-auto"
              disabled={pending || !local || !canSave}
              onClick={saveLocal}
            >
              {pending ? "Saving…" : "Save changes"}
            </button>
          </div>
        </>
      ) : (
        <>
          <label>
            Cloud provider
            <select value={provider} onChange={(e) => pick(e.target.value)}>
              {config.providers?.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                  {p.id === config.provider ? " · Active" : ""}
                </option>
              ))}
            </select>
          </label>
          <CloudSettings
            key={provider}
            config={config}
            profile={profile}
            saved={saved}
          />
        </>
      )}
      <section className="ide-installer" aria-label="Install in your IDE">
        <div className="ide-installer-title"><MonitorDown /> <b>Developer editors</b></div>
        <p>Install TokenWise in any supported editor found on this computer.</p>
        {ides.length ? ides.map((ide) => (
          <div className="ide-row" key={ide.id}>
            <span>{ide.name}</span>
            <button disabled={!!installing} onClick={() => installIde(ide.id)}>
              {installing === ide.id ? "Installing…" : "Install extension"}
            </button>
          </div>
        )) : <small>No supported VS Code based editors were detected.</small>}
        {error && <small role="alert" className="bad">{error}</small>}
        {message && <small role="status" className="good">{message}</small>}
      </section>
    </div>
  );
}
