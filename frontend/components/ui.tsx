import type { ReactNode } from "react";
import { formatRupees, vegTypeLabel } from "@/lib/format";
import type { BudgetView } from "@/lib/types";
import { FlameIcon, StarIcon, WalletIcon } from "./Icons";

/**
 * CraveGenie brand mark: a warm bowl with a genie flame rising from it.
 * Simple flat shapes — no heavy gradients.
 */
export function BrandMark({ className = "h-10 w-10" }: { className?: string }) {
  return (
    <span
      className={`relative inline-flex shrink-0 items-center justify-center rounded-[30%] bg-[#e23744] text-white shadow-[0_10px_20px_-10px_rgba(226,55,68,0.9)] ${className}`}
    >
      <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" className="h-[68%] w-[68%]">
        <path
          d="M12 2.6c1.9 2.5 2.9 4.4 2.9 6.1a2.9 2.9 0 0 1-5.8 0c0-1.7 1-3.6 2.9-6.1z"
          fill="currentColor"
        />
        <path
          d="M3.6 12.2h16.8c-.5 4.6-3.8 7.4-8.4 7.4s-7.9-2.8-8.4-7.4z"
          fill="currentColor"
        />
        <path
          d="M8.6 21.4h6.8"
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinecap="round"
        />
      </svg>
    </span>
  );
}

export function GenieAvatar({
  className = "h-9 w-9",
  label,
}: {
  className?: string;
  label?: string;
}) {
  return (
    <span
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={`inline-flex shrink-0 items-center justify-center rounded-full bg-[#fff0f1] text-[#e23744] ring-1 ring-inset ring-[#f7c9cd] ${className}`}
    >
      <svg viewBox="0 0 24 24" fill="currentColor" className="h-[58%] w-[58%]" aria-hidden="true">
        <path d="M12 2.8l1.8 4.4 4.4 1.8-4.4 1.8L12 15.2l-1.8-4.4-4.4-1.8 4.4-1.8L12 2.8z" />
        <path d="M18.6 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8.8-2z" opacity="0.85" />
        <circle cx="5.6" cy="18.4" r="1.3" opacity="0.8" />
      </svg>
    </span>
  );
}

const VEG_STYLES: Record<
  string,
  { wrap: string; dotWrap: string; dot: string }
> = {
  veg: {
    wrap: "border-emerald-200 bg-emerald-50 text-emerald-800",
    dotWrap: "border-emerald-600",
    dot: "bg-emerald-600",
  },
  egg: {
    wrap: "border-amber-200 bg-amber-50 text-amber-800",
    dotWrap: "border-amber-500",
    dot: "bg-amber-500",
  },
  nonveg: {
    wrap: "border-rose-200 bg-rose-50 text-rose-800",
    dotWrap: "border-rose-600",
    dot: "bg-rose-600",
  },
  unknown: {
    wrap: "border-stone-200 bg-stone-50 text-stone-600",
    dotWrap: "border-stone-400",
    dot: "bg-stone-400",
  },
};

function vegKey(vegType: string): "veg" | "egg" | "nonveg" | "unknown" {
  const normalized = vegType.trim().toLowerCase();
  return normalized === "veg" || normalized === "egg" || normalized === "nonveg"
    ? normalized
    : "unknown";
}

/** Compact veg/non-veg square mark used on dish cards. */
export function VegMark({
  vegType,
  className = "h-4 w-4",
  title,
}: {
  vegType: string;
  className?: string;
  title?: string;
}) {
  const style = VEG_STYLES[vegKey(vegType)];
  const label = title ?? vegTypeLabel(vegType);
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className={`inline-flex shrink-0 items-center justify-center rounded-[5px] border-[1.5px] bg-white ${style.dotWrap} ${className}`}
    >
      <span className={`h-[46%] w-[46%] rounded-full ${style.dot}`} />
    </span>
  );
}

export function VegBadge({
  vegType,
  jainFriendly = false,
  className = "",
}: {
  vegType: string;
  jainFriendly?: boolean;
  className?: string;
}) {
  const key = vegKey(vegType);
  const style = VEG_STYLES[key];
  const label = vegTypeLabel(vegType);
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold leading-4 ${style.wrap} ${className}`}
    >
      <span
        aria-hidden="true"
        className={`flex h-3 w-3 items-center justify-center rounded-[3px] border bg-white ${style.dotWrap}`}
      >
        <span className={`h-1.5 w-1.5 rounded-full ${style.dot}`} />
      </span>
      <span>{label}</span>
      {jainFriendly && key === "veg" ? (
        <span className="font-medium opacity-80">· Jain</span>
      ) : null}
    </span>
  );
}

export function SpiceMeter({
  level,
  compact = false,
}: {
  level: number | null;
  compact?: boolean;
}) {
  if (level === null) {
    return <span className="text-xs text-[#a39292]">Spice unknown</span>;
  }
  const clamped = Math.max(0, Math.min(5, Math.round(level)));
  const caption =
    clamped === 0 ? "No heat" : clamped <= 2 ? "Mild" : clamped <= 4 ? "Medium" : "Hot";
  return (
    <span
      className="inline-flex items-center gap-1 text-[13px] text-[#7d6a6a]"
      aria-label={`Spice level ${clamped} out of 5, ${caption}`}
      title={`Spice level ${clamped}/5 — ${caption}`}
    >
      <span className="flex items-center gap-0.5" aria-hidden="true">
        {Array.from({ length: 5 }).map((_, index) => (
          <FlameIcon
            key={index}
            className={`h-3.5 w-3.5 ${
              index < clamped ? "text-[#e23744]" : "text-[#eedede]"
            }`}
          />
        ))}
      </span>
      {compact ? null : (
        <span className="whitespace-nowrap text-xs font-medium">{caption}</span>
      )}
    </span>
  );
}

export function RatingBadge({
  value,
  className = "",
}: {
  value: number | null;
  className?: string;
}) {
  if (value === null) return null;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-lg bg-emerald-700 px-2 py-0.5 text-[13px] font-bold text-white ${className}`}
      title={`Rating ${value.toFixed(1)} out of 5`}
    >
      <StarIcon className="h-3 w-3" />
      {value.toFixed(1)}
    </span>
  );
}

export function BudgetMeter({
  budget,
  total,
  compact = false,
  tone = "light",
}: {
  budget: BudgetView | null;
  total: number | null;
  compact?: boolean;
  tone?: "light" | "dark";
}) {
  if (!budget || budget.limit === null || budget.limit <= 0) {
    const subtle =
      tone === "dark"
        ? "border-[#3a2c2c] bg-[#281f1f] text-[#d9c8c8]"
        : "border-[#f0e0e0] bg-[#fff8f8] text-[#7d6a6a]";
    return (
      <div className={`flex items-center gap-2.5 rounded-2xl border px-4 py-3 text-[13px] ${subtle}`}>
        <WalletIcon className="h-[18px] w-[18px] shrink-0" />
        <span>No budget cap set on this profile.</span>
      </div>
    );
  }

  const limit = budget.limit;
  const spent =
    total !== null
      ? total
      : budget.remaining !== null
        ? limit - budget.remaining
        : 0;
  const remaining = budget.remaining ?? limit - spent;
  const exceeded = budget.exceeded || spent > limit || remaining < 0;
  const pct = Math.max(0, Math.min(100, (spent / limit) * 100));
  const barColor = exceeded
    ? "bg-rose-500"
    : pct >= 80
      ? "bg-amber-500"
      : "bg-emerald-500";

  return (
    <div
      className={`rounded-2xl border px-4 py-3 ${
        exceeded
          ? "border-rose-200 bg-rose-50"
          : tone === "dark"
            ? "border-[#3a2c2c] bg-[#281f1f]"
            : "border-[#f0e0e0] bg-[#fff8f8]"
      }`}
    >
      <div
        className={`flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[13px] ${
          tone === "dark" && !exceeded ? "text-[#e6d2d2]" : "text-[#2d2424]"
        }`}
      >
        <span className="flex items-center gap-1.5 font-semibold">
          <WalletIcon className="h-4 w-4" />
          {exceeded ? "Over budget" : "Budget"}
        </span>
        <span className={`font-semibold tabular-nums ${exceeded ? "text-rose-700" : ""}`}>
          {formatRupees(spent)} of {formatRupees(limit)}
        </span>
      </div>
      <div
        className={`mt-2 h-2 w-full overflow-hidden rounded-full ${
          tone === "dark" && !exceeded ? "bg-white/10" : "bg-[#f0e0e0]"
        }`}
        role="progressbar"
        aria-label="Budget used"
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={Math.round(spent)}
      >
        <div
          className={`h-full rounded-full transition-[width] duration-300 ${barColor}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      {!compact ? (
        <p
          className={`mt-2 text-[13px] ${
            exceeded
              ? "font-semibold text-rose-700"
              : tone === "dark"
                ? "text-[#cbbaba]"
                : "text-[#7d6a6a]"
          }`}
        >
          {exceeded
            ? `Over budget by ${formatRupees(Math.abs(remaining))}. Remove an item to continue.`
            : `${formatRupees(Math.max(0, remaining))} left in your budget.`}
        </p>
      ) : null}
    </div>
  );
}

export function SectionHeader({
  eyebrow,
  title,
  subtitle,
  action,
  className = "",
}: {
  eyebrow?: string;
  title: string;
  subtitle?: string;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={`flex flex-wrap items-end justify-between gap-x-4 gap-y-2 ${className}`}>
      <div className="min-w-0">
        {eyebrow ? (
          <p className="cg-eyebrow flex items-center gap-2">
            <span aria-hidden="true" className="h-[3px] w-5 rounded-full bg-[#e23744]" />
            {eyebrow}
          </p>
        ) : null}
        <h2 className="mt-1.5 font-display text-[26px] font-extrabold leading-tight tracking-tight text-[#1c1c1c] sm:text-[32px]">
          {title}
        </h2>
        {subtitle ? (
          <p className="mt-2 max-w-2xl text-[15px] leading-relaxed text-[#7d6a6a]">{subtitle}</p>
        ) : null}
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  );
}

export function PanelCard({
  title,
  subtitle,
  icon,
  action,
  children,
  className = "",
}: {
  title: string;
  subtitle?: string;
  icon?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`overflow-hidden rounded-3xl border border-[#f1e1e1] bg-white ${className}`}>
      <header className="flex items-center justify-between gap-3 border-b border-[#f7e9e9] px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          {icon ? (
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744]">
              {icon}
            </span>
          ) : null}
          <div className="min-w-0">
            <h2 className="truncate font-display text-[15px] font-bold text-[#1c1c1c]">
              {title}
            </h2>
            {subtitle ? (
              <p className="truncate text-xs text-[#918080]">{subtitle}</p>
            ) : null}
          </div>
        </div>
        {action ? <div className="shrink-0">{action}</div> : null}
      </header>
      {children}
    </section>
  );
}

export function Spinner({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-block animate-spin rounded-full border-2 border-current/25 border-t-current ${className}`}
    />
  );
}
