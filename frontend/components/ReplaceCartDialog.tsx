"use client";

import { useEffect } from "react";
import { useApp } from "./AppProvider";
import { AlertTriangleIcon, RepeatIcon } from "./Icons";

/**
 * Explicit consent dialog shown when adding a dish would replace the current
 * cart's restaurant. We never replace a cart silently.
 */
export default function ReplaceCartDialog() {
  const { pendingConflict, resolveConflict } = useApp();

  useEffect(() => {
    if (!pendingConflict) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") void resolveConflict(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pendingConflict, resolveConflict]);

  if (!pendingConflict) return null;

  return (
    <div className="fixed inset-0 z-[90] flex items-end justify-center px-4 pb-6 sm:items-center sm:pb-0">
      <button
        type="button"
        aria-label="Cancel replacing cart"
        onClick={() => void resolveConflict(false)}
        className="animate-cg-fade absolute inset-0 h-full w-full cursor-default bg-[#1c1c1c]/50 backdrop-blur-[2px]"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="replace-cart-title"
        aria-describedby="replace-cart-desc"
        className="animate-cg-slide-up relative w-full max-w-md rounded-3xl border border-[#f1e1e1] bg-white p-5 shadow-[0_30px_70px_-30px_rgba(110,22,32,0.65)] sm:p-6"
      >
        <div className="flex items-start gap-3">
          <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-200">
            <AlertTriangleIcon className="h-6 w-6" />
          </span>
          <div className="min-w-0">
            <h2
              id="replace-cart-title"
              className="font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c]"
            >
              Start a new cart?
            </h2>
            <p id="replace-cart-desc" className="mt-2 text-[15px] leading-relaxed text-[#6e5b5b]">
              Your cart already has items from{" "}
              <span className="font-semibold text-[#1c1c1c]">
                {pendingConflict.currentRestaurantName ?? "another restaurant"}
              </span>
              . A cart can only hold dishes from one restaurant at a time.
            </p>
          </div>
        </div>

        <div className="mt-4 rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-4 py-3.5 text-[15px] text-[#453535]">
          <p className="flex items-start gap-2.5">
            <RepeatIcon className="mt-0.5 h-[18px] w-[18px] shrink-0 text-[#e23744]" />
            <span>
              Replacing clears the current cart and adds{" "}
              <span className="font-semibold">{pendingConflict.dish.name}</span>
              {pendingConflict.quantity > 1 ? ` × ${pendingConflict.quantity}` : ""} instead.
            </span>
          </p>
        </div>

        <div className="mt-5 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            onClick={() => void resolveConflict(false)}
            className="cg-btn-secondary w-full sm:w-auto"
          >
            Keep current cart
          </button>
          <button
            type="button"
            onClick={() => void resolveConflict(true)}
            className="cg-btn-primary w-full sm:w-auto"
          >
            Replace cart &amp; add dish
          </button>
        </div>
      </div>
    </div>
  );
}
