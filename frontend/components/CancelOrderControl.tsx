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
          className="inline-flex min-h-10 items-center gap-2 rounded-full border border-rose-200 bg-white px-4 py-2.5 text-[13px] font-semibold text-rose-700 transition-colors hover:border-rose-300 hover:bg-rose-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 focus-visible:ring-offset-2"
        >
          <XCircleIcon className="h-4 w-4" />
          Cancel order
        </button>
      </div>
    );
  }

  return (
    <div
      role="group"
      aria-label="Confirm order cancellation"
      className="w-full rounded-2xl border border-rose-200 bg-rose-50/70 p-4"
    >
      <p className="text-base font-semibold text-rose-900">
        Cancel order{" "}
        <span className="break-all font-mono text-[13px] font-medium">
          {orderId}
        </span>
        ?
      </p>
      <p className="mt-1 text-[13px] leading-relaxed text-rose-800/80">
        This can&apos;t be undone. Cancellation is only possible before the order
        is out for delivery.
      </p>
      <label
        htmlFor={reasonId}
        className="mt-3 block text-[13px] font-semibold text-rose-900"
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
        className="mt-1.5 w-full rounded-xl border border-rose-200 bg-white px-3.5 py-3 text-base text-slate-800 placeholder:text-slate-400 focus:border-rose-400 focus:outline-none focus:ring-2 focus:ring-rose-200 disabled:opacity-60"
      />
      {error ? (
        <p role="alert" className="mt-2 text-[13px] font-medium text-rose-800">
          {error}
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap gap-2.5">
        <button
          type="button"
          onClick={submitCancel}
          disabled={phase === "submitting"}
          className="inline-flex min-h-10 items-center gap-1.5 rounded-full bg-rose-600 px-4 py-2.5 text-[13px] font-semibold text-white transition-colors hover:bg-rose-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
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
          className="inline-flex min-h-10 items-center rounded-full border border-stone-300 bg-white px-4 py-2.5 text-[13px] font-semibold text-slate-700 transition-colors hover:bg-stone-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-400 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
        >
          Keep order
        </button>
      </div>
    </div>
  );
}
