"use client";

import { useId, useState } from "react";
import { cancelOrder, getErrorMessage, isUnauthorizedError } from "@/lib/api";
import type { CancelOrderResponse } from "@/lib/types";
import { XCircleIcon } from "./Icons";

export default function CancelOrderControl({
  orderId,
  onCancelled,
  onUnauthorized,
}: {
  orderId: string;
  onCancelled: (result: CancelOrderResponse) => void;
  onUnauthorized?: () => void;
}) {
  const reasonId = useId();
  const [phase, setPhase] = useState<"idle" | "confirm" | "submitting">("idle");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function submitCancel() {
    if (phase === "submitting") return;
    setPhase("submitting");
    setError(null);
    try {
      const result = await cancelOrder(orderId, reason);
      setPhase("idle");
      setReason("");
      onCancelled(result);
    } catch (err) {
      if (isUnauthorizedError(err)) {
        onUnauthorized?.();
        return;
      }
      setError(getErrorMessage(err));
      setPhase("confirm");
    }
  }

  if (phase === "idle") {
    return (
      <div>
        <button
          type="button"
          onClick={() => {
            setError(null);
            setPhase("confirm");
          }}
          className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-rose-700 transition-colors hover:bg-rose-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 focus-visible:ring-offset-2"
        >
          <XCircleIcon className="h-3.5 w-3.5" />
          Cancel order
        </button>
      </div>
    );
  }

  return (
    <div
      role="group"
      aria-label="Confirm order cancellation"
      className="w-full rounded-xl border border-rose-200 bg-rose-50/70 p-3"
    >
      <p className="text-sm font-semibold text-rose-900">
        Cancel order{" "}
        <span className="break-all font-mono text-xs font-medium">
          {orderId}
        </span>
        ?
      </p>
      <p className="mt-0.5 text-xs text-rose-800/80">
        This can&apos;t be undone. Cancellation is only possible before the order
        is out for delivery.
      </p>
      <label
        htmlFor={reasonId}
        className="mt-2.5 block text-xs font-semibold text-rose-900"
      >
        Reason <span className="font-normal text-rose-700">(optional)</span>
      </label>
      <input
        id={reasonId}
        type="text"
        value={reason}
        onChange={(event) => setReason(event.target.value)}
        maxLength={200}
        placeholder="e.g. Ordered by mistake"
        disabled={phase === "submitting"}
        className="mt-1 w-full rounded-lg border border-rose-200 bg-white px-2.5 py-1.5 text-sm text-slate-800 placeholder:text-slate-400 focus:border-rose-400 focus:outline-none focus:ring-2 focus:ring-rose-200 disabled:opacity-60"
      />
      {error ? (
        <p role="alert" className="mt-2 text-xs font-medium text-rose-800">
          {error}
        </p>
      ) : null}
      <div className="mt-2.5 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={submitCancel}
          disabled={phase === "submitting"}
          className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-rose-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {phase === "submitting" ? "Cancelling…" : "Yes, cancel order"}
        </button>
        <button
          type="button"
          onClick={() => {
            setPhase("idle");
            setError(null);
          }}
          disabled={phase === "submitting"}
          className="rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:bg-stone-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-400 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
        >
          Keep order
        </button>
      </div>
    </div>
  );
}
