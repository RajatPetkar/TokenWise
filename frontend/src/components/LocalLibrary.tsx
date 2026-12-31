import { useEffect, useState } from "react";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  Search,
} from "lucide-react";
import { api } from "../api";
import "./library.css";

type Variant = { name: string; bytes: number; size: string; default: boolean };
type Listing = {
  models: Variant[];
  more: boolean;
  stale: boolean;
  partial: boolean;
};

export function LocalLibrary({
  installed,
  disabled,
  pull,
}: {
  installed: string[];
  disabled: boolean;
  pull: (name: string) => void;
}) {
  const [query, search] = useState("");
  const [limit, restrict] = useState(0);
  const [page, go] = useState(0);
  const [listing, set] = useState<Listing>();
  const [retry, refresh] = useState(0);
  const [error, warn] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    set(undefined);
    warn("");
    const timer = setTimeout(
      async () => {
        try {
          const result = await api<Listing>(
            "ollama/library?q=" +
              encodeURIComponent(query.trim()) +
              "&page=" +
              page,
            { signal: controller.signal },
          );
          if (!controller.signal.aborted) set(result);
        } catch (e) {
          if (!controller.signal.aborted) warn((e as Error).message);
        }
      },
      query ? 350 : 0,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, page, retry]);
  const variants = listing?.models.filter(
    (m) => !limit || m.bytes <= limit * 1e9,
  );
  return (
    <div className="local-library">
      <div className="library-title">
        <b>Available to download</b>
        <select
          aria-label="Maximum download size"
          value={limit}
          onChange={(e) => restrict(Number(e.target.value))}
        >
          <option value="0">All sizes</option>
          {[1, 2, 5, 10, 20].map((size) => (
            <option key={size} value={size}>
              Up to {size} GB
            </option>
          ))}
        </select>
      </div>
      <div className="library-search">
        <Search />
        <input
          type="search"
          placeholder="Search Ollama models"
          aria-label="Search Ollama models"
          maxLength={120}
          value={query}
          onChange={(e) => {
            search(e.target.value);
            go(0);
          }}
        />
      </div>
      {error ? (
        <div className="library-notice" role="alert">
          {error} <button onClick={() => refresh((v) => v + 1)}>Retry</button>
        </div>
      ) : !listing ? (
        <div className="library-notice" role="status">
          Loading models and sizes…
        </div>
      ) : (
        <>
          {(listing.stale || listing.partial) && (
            <small role="status">
              {listing.stale ? "Showing cached sizes. " : ""}
              {listing.partial
                ? "Some model families could not be loaded."
                : ""}{" "}
              <button onClick={() => refresh((v) => v + 1)}>Retry</button>
            </small>
          )}
          {variants?.length ? (
            <div
              className="library-list"
              key={query + page + ":" + limit}
              role="list"
              aria-label="Downloadable models"
            >
              {variants.map((m) => {
                const present =
                  installed.includes(m.name) ||
                  (m.default &&
                    installed.includes(m.name.split(":")[0] + ":latest"));
                return (
                  <div key={m.name} className="library-model" role="listitem">
                    <span>{m.name}</span>
                    <span>{m.size}</span>
                    {present ? (
                      <span className="good">
                        <Check />
                        Installed
                      </span>
                    ) : (
                      <button
                        disabled={disabled}
                        aria-label={"Download " + m.name + " · " + m.size}
                        onClick={() => pull(m.name)}
                      >
                        <Download />
                        Download
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <div role="status" className="library-notice">
              No matches {limit ? "within this size limit " : ""}
              {listing.more || page > 0 ? "on this page." : "found."}
            </div>
          )}
          {(page > 0 || listing.more) && (
            <div className="library-page">
              <button disabled={!page} onClick={() => go(page - 1)}>
                <ChevronLeft />
                Previous
              </button>
              <span>Page {page + 1}</span>
              <button disabled={!listing.more} onClick={() => go(page + 1)}>
                Next
                <ChevronRight />
              </button>
            </div>
          )}
        </>
      )}
      <small>
        Full sizes from{" "}
        <a href="https://ollama.com/library" target="_blank" rel="noreferrer">
          Ollama
        </a>
        . Existing files may reduce the download.
      </small>
    </div>
  );
}
