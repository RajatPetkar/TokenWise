import { useState } from "react";
import { ChartNoAxesCombined, ArrowUpRight } from "lucide-react";

type Day = {
  day: string;
  tokens: number | null;
  usd: number | null;
  replies: number;
};
export type Stats = {
  tokens: number | null;
  usd: number | null;
  replies: number;
  local: number;
  failed: number;
  localTasks: number;
  fallback: number;
  missing: number;
  unpriced: number;
  trend: Day[];
};

function money(value: number | null) {
  if (value === null) return "—";
  return value.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: Math.abs(value) < 0.01 ? 8 : 4,
  });
}
function percent(num: number, den: number) {
  return den ? Number(((100 * num) / den).toFixed(1)) + "%" : "—";
}
const number = (num: number | null) =>
  num === null ? "—" : num.toLocaleString();

export function Counter({ stats, open }: { stats?: Stats; open: () => void }) {
  return (
    <button className="counter" onClick={open} title="View savings">
      <ChartNoAxesCombined />
      <span>Saved so far</span>
      <strong aria-live="polite">
        {stats?.usd != null
          ? money(stats.usd) + (stats.unpriced ? "*" : "")
          : stats?.tokens != null
            ? number(stats.tokens) + " tokens" + (stats.missing ? "*" : "")
            : "—"}
      </strong>
    </button>
  );
}

export function Savings({
  stats,
  prices,
  setup,
}: {
  stats: Stats;
  prices: boolean;
  setup: () => void;
}) {
  const [metric, pick] = useState<"usd" | "tokens">(
    stats.usd === null ? "tokens" : "usd",
  );
  const { replies, local, failed, localTasks, fallback, tokens, usd, trend } =
    stats;
  const peak = Math.max(
    ...trend.map((d) => Math.abs(d[metric] ?? 0)),
    0.000000001,
  );
  const negative = trend.some((d) => (d[metric] ?? 0) < 0);
  const format = metric === "usd" ? money : number;
  const [selected, choose] = useState(6);
  const active = trend[selected];
  return (
    <div className="savings">
      <div className="period">
        All time · {replies} completed {replies === 1 ? "reply" : "replies"}
        {failed > 0 && " · " + failed + " failed or stopped"}
      </div>
      <div className="metrics-grid">
        {[
          [
            "Net cloud savings",
            money(usd) + (stats.unpriced && usd != null ? "*" : ""),
          ],
          [
            "Cloud tokens saved",
            number(tokens) + (stats.missing && tokens != null ? "*" : ""),
          ],
          ["Answered locally", percent(local, replies)],
          ["Cloud fallback", percent(fallback, localTasks)],
        ].map(([label, value]) => (
          <div key={label}>
            <small>{label}</small>
            <strong>{value}</strong>
          </div>
        ))}
      </div>
      {!prices && (
        <button className="price-link" onClick={setup}>
          Set cloud prices for future estimates
          <ArrowUpRight />
        </button>
      )}
      {!!stats.unpriced && (
        <small>
          * Estimates exclude {stats.unpriced}{" "}
          {stats.unpriced === 1 ? "reply" : "replies"} with missing prices or
          usage.{" "}
          {stats.missing > 0 && (
            <>Token totals exclude {stats.missing} with missing usage.</>
          )}{" "}
          Days with incomplete data show ?.
        </small>
      )}
      <div className="trend-head flex justify-between items-center">
        <b>Last 7 days</b>
        <div className="switch flex">
          <button aria-pressed={metric === "usd"} onClick={() => pick("usd")}>
            USD
          </button>
          <button
            aria-pressed={metric === "tokens"}
            onClick={() => pick("tokens")}
          >
            Tokens
          </button>
        </div>
      </div>
      {trend.some((d) => d.replies) ? (
        <>
          <div className="bars">
            {trend.map((d, i) => {
              const value = d[metric];
              const size =
                (Math.abs(value ?? 0) / peak) * (negative ? 50 : 100);
              const baseline = negative ? 50 : 0;
              return (
                <button
                  key={d.day}
                  aria-label={d.day + " " + format(value)}
                  aria-pressed={selected === i}
                  onClick={() => choose(i)}
                  onFocus={() => choose(i)}
                  onPointerEnter={() => choose(i)}
                >
                  <span
                    style={{ "--axis": baseline + "%" } as React.CSSProperties}
                  >
                    <i
                      style={{
                        height: size + "%",
                        bottom: baseline - ((value ?? 0) < 0 ? size : 0) + "%",
                      }}
                    />
                    {value === null && "?"}
                  </span>
                  {new Date(d.day + "T12:00Z").toLocaleString("en-US", {
                    weekday: "short",
                    timeZone: "UTC",
                  })}
                </button>
              );
            })}
          </div>
          <small aria-live="polite">
            {active.day} UTC · {active.replies} replies ·{" "}
            {format(active[metric])} {metric === "usd" ? "" : "tokens"} saved
          </small>
        </>
      ) : (
        <div className="empty-chart">
          <ChartNoAxesCombined />
          <b>No completed replies this week</b>
          <small>Your trend will appear after a reply.</small>
        </div>
      )}
      <details>
        <summary>How savings are estimated</summary>
        <small>
          We compare each task with one cloud reply. For a local answer we use
          Ollama’s reported input and output tokens at your cloud rates at the
          time. Tokenizers differ. Electricity, hardware, caching and discounts
          are excluded.
        </small>
        <small>
          Local retries add no savings. The first successful cloud retry cancels
          local savings on the retry date. Further cloud retries count against
          savings. Local share counts completed replies. Fallback is the share
          of local-first tasks later answered by cloud, through Auto fallback or
          a manual cloud retry.
        </small>
        <small>
          Tracking began with Phase 2. Failed and stopped requests are excluded,
          even if a provider charged for partial output. Usage totals remain
          after chat deletion.
        </small>
      </details>
    </div>
  );
}
