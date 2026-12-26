"use client";

import { MinusIcon, PlusIcon } from "./Icons";
import { Spinner } from "./ui";

/**
 * Accessible quantity control used on menus, in the cart drawer and at checkout.
 * The parent owns the value; this component only requests the next value.
 */
export default function QuantityStepper({
  value,
  onChange,
  min = 0,
  max = 20,
  disabled = false,
  busy = false,
  label = "item",
  size = "md",
}: {
  value: number;
  onChange: (next: number) => void;
  min?: number;
  max?: number;
  disabled?: boolean;
  busy?: boolean;
  label?: string;
  size?: "sm" | "md";
}) {
  const locked = disabled || busy;
  const buttonSize = size === "sm" ? "h-9 w-9" : "h-11 w-11";
  const valueWidth = size === "sm" ? "min-w-7 text-[15px]" : "min-w-9 text-base";

  return (
    <div
      className={`inline-flex shrink-0 items-center rounded-full border border-[#e6d2d2] bg-white p-1 shadow-[0_6px_16px_-12px_rgba(128,24,36,0.5)] ${
        locked ? "opacity-70" : ""
      }`}
    >
      <button
        type="button"
        onClick={() => onChange(value - 1)}
        disabled={locked || value <= min}
        aria-label={`Decrease ${label} quantity`}
        className={`inline-flex ${buttonSize} items-center justify-center rounded-full text-[#2d2424] transition-colors hover:bg-[#fff1f1] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] disabled:cursor-not-allowed disabled:opacity-35`}
      >
        <MinusIcon className="h-[18px] w-[18px]" />
      </button>
      <span
        aria-live="polite"
        aria-label={`${label} quantity ${value}`}
        className={`${valueWidth} text-center font-bold tabular-nums text-[#1c1c1c]`}
      >
        {busy ? <Spinner className="mx-auto h-3.5 w-3.5 text-[#e23744]" /> : value}
      </span>
      <button
        type="button"
        onClick={() => onChange(value + 1)}
        disabled={locked || value >= max}
        aria-label={`Increase ${label} quantity`}
        className={`inline-flex ${buttonSize} items-center justify-center rounded-full bg-[#1c1c1c] text-white transition-colors hover:bg-[#332828] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-1 disabled:cursor-not-allowed disabled:bg-[#e6d2d2] disabled:text-[#a39292]`}
      >
        <PlusIcon className="h-[18px] w-[18px]" />
      </button>
    </div>
  );
}
