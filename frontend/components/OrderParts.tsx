import {
  ORDER_LIFECYCLE,
  formatAllergens,
  formatDateTime,
  formatRupees,
  formatShortTimestamp,
  isCancelledStatus,
  statusLabel,
} from "@/lib/format";
import type { CartItemView, OrderView } from "@/lib/types";
import { CheckIcon, ClockIcon, XCircleIcon } from "./Icons";
import { VegBadge } from "./ui";

const STATUS_STYLES: Record<string, string> = {
  PLACED: "border-slate-200 bg-slate-100 text-slate-700",
  ACCEPTED: "border-sky-200 bg-sky-50 text-sky-800",
  PREPARING: "border-amber-200 bg-amber-50 text-amber-900",
  OUT_FOR_DELIVERY: "border-orange-200 bg-orange-50 text-orange-900",
  DELIVERED: "border-emerald-200 bg-emerald-50 text-emerald-800",
  CANCELLED: "border-rose-200 bg-rose-50 text-rose-800",
  UNKNOWN: "border-stone-200 bg-stone-100 text-stone-700",
};

const STEP_LABELS: Record<(typeof ORDER_LIFECYCLE)[number], string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
};

export function OrderStatusBadge({ status }: { status: string }) {
  const key = status.trim().toUpperCase();
  const style = STATUS_STYLES[key] ?? STATUS_STYLES.UNKNOWN;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-bold leading-4 ${style}`}
    >
      <span aria-hidden="true" className="h-2 w-2 rounded-full bg-current opacity-80" />
      {statusLabel(status)}
    </span>
  );
}

export function OrderItems({ items }: { items: CartItemView[] }) {
  if (items.length === 0) {
    return (
      <p className="rounded-xl border border-stone-200 bg-stone-50 px-3.5 py-3 text-[13px] text-slate-500">
        Item details aren&apos;t available for this order.
      </p>
    );
  }
  return (
    <ul className="space-y-2.5">
      {items.map((item, index) => {
        const infoUnknown =
          item.allergens.length === 0 || item.allergen_info_status === "unknown";
        return (
          <li
            key={`${item.dish_id || item.name}-${index}`}
            className="flex items-start justify-between gap-3 text-[15px]"
          >
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
                <VegBadge vegType={item.veg_type} />
                <span className="min-w-0 break-words font-semibold text-slate-800">
                  {item.name || "Unnamed dish"}
                </span>
              </div>
              <p className="mt-1 text-[13px] text-slate-500">
                {item.quantity} &times; {formatRupees(item.unit_price)}
              </p>
              {infoUnknown ? (
                <p className="mt-1 text-xs leading-snug text-amber-800">
                  Allergen info unknown — not allergen-free
                </p>
              ) : (
                <p className="mt-1 text-xs leading-snug text-slate-500">
                  Declared allergens: {formatAllergens(item.allergens)}
                </p>
              )}
            </div>
            <span className="shrink-0 text-[15px] font-bold tabular-nums text-slate-900">
              {formatRupees(item.line_total)}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

export function OrderTimeline({ order }: { order: OrderView }) {
  const normalizedStatus = order.status.trim().toUpperCase();

  if (isCancelledStatus(normalizedStatus)) {
    return (
      <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-3.5">
        <p className="flex items-center gap-2 text-[15px] font-bold text-rose-900">
          <XCircleIcon className="h-[18px] w-[18px]" />
          Order cancelled
        </p>
        {order.cancelled_at ? (
          <p className="mt-1.5 text-[13px] text-rose-800">
            Cancelled on {formatDateTime(order.cancelled_at)}
          </p>
        ) : null}
        {order.cancellation_reason ? (
          <p className="mt-1 break-words text-[13px] text-rose-800">
            Reason: {order.cancellation_reason}
          </p>
        ) : null}
        {order.history.length > 0 ? (
          <ul className="mt-3 space-y-1 border-t border-rose-200/70 pt-2.5 text-xs text-rose-800/90">
            {order.history.map((entry, index) => (
              <li key={`${entry.status}-${index}`} className="flex justify-between gap-2">
                <span className="font-semibold">{statusLabel(entry.status)}</span>
                <span>{formatDateTime(entry.at)}</span>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    );
  }

  const currentIndex = ORDER_LIFECYCLE.findIndex(
    (step) => step === normalizedStatus,
  );

  if (currentIndex === -1) {
    return order.history.length > 0 ? (
      <ol className="space-y-2">
        {order.history.map((entry, index) => (
          <li key={`${entry.status}-${index}`} className="flex items-center gap-2 text-xs">
            <span className="h-2 w-2 rounded-full bg-orange-400" />
            <span className="font-semibold text-slate-700">
              {statusLabel(entry.status)}
            </span>
            <span className="ml-auto text-slate-500">{formatDateTime(entry.at)}</span>
          </li>
        ))}
      </ol>
    ) : (
      <p className="flex items-center gap-1.5 text-xs text-slate-500">
        <ClockIcon className="h-3.5 w-3.5" />
        Status updates will appear here as the order progresses.
      </p>
    );
  }

  const stamps = new Map<string, string | null>();
  for (const entry of order.history) {
    stamps.set(entry.status.trim().toUpperCase(), entry.at);
  }

  return (
    <ol className="flex items-start" aria-label="Order status timeline">
      {ORDER_LIFECYCLE.map((step, index) => {
        const reached = index <= currentIndex;
        const isCurrent = index === currentIndex;
        const isDone = reached && !isCurrent;
        const nextReached = index + 1 <= currentIndex;
        const stamp = stamps.get(step);
        return (
          <li
            key={step}
            className="min-w-0 flex-1"
            aria-current={isCurrent ? "step" : undefined}
          >
            <div className="flex items-center" aria-hidden="true">
              <span
                className={`h-0.5 flex-1 rounded-full ${
                  index === 0
                    ? "bg-transparent"
                    : reached
                      ? "bg-emerald-400"
                      : "bg-stone-200"
                }`}
              />
              <span
                className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-bold ${
                  isDone
                    ? "bg-emerald-500 text-white"
                    : isCurrent
                      ? "bg-orange-500 text-white ring-4 ring-orange-100"
                      : "border-2 border-stone-300 bg-white text-stone-400"
                }`}
              >
                {isDone ? <CheckIcon className="h-3 w-3" /> : index + 1}
              </span>
              <span
                className={`h-0.5 flex-1 rounded-full ${
                  index === ORDER_LIFECYCLE.length - 1
                    ? "bg-transparent"
                    : nextReached
                      ? "bg-emerald-400"
                      : "bg-stone-200"
                }`}
              />
            </div>
            <p
              className={`mt-2 px-0.5 text-center text-[11px] font-semibold leading-tight ${
                isCurrent
                  ? "text-orange-700"
                  : reached
                    ? "text-slate-700"
                    : "text-slate-400"
              }`}
            >
              {STEP_LABELS[step]}
            </p>
            <p className="mt-0.5 min-h-[14px] px-0.5 text-center text-[10px] leading-tight text-slate-400">
              {stamp ? formatShortTimestamp(stamp) : ""}
            </p>
          </li>
        );
      })}
    </ol>
  );
}
