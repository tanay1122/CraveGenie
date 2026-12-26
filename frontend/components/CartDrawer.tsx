"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { formatRupees } from "@/lib/format";
import { dishImage } from "@/lib/images";
import { useApp } from "./AppProvider";
import FoodImage from "./FoodImage";
import {
  AlertTriangleIcon,
  CartIcon,
  StoreIcon,
  TrashIcon,
  XIcon,
} from "./Icons";
import QuantityStepper from "./QuantityStepper";
import { BudgetMeter, Spinner, VegBadge } from "./ui";

/**
 * Right-side cart editor. All totals and warnings come from the backend cart;
 * nothing is added to the total on the client.
 */
export default function CartDrawer() {
  const { cartOpen } = useApp();
  if (!cartOpen) return null;
  // Remounting the panel on every open resets its local busy/confirm state.
  return <CartDrawerPanel />;
}

function CartDrawerPanel() {
  const {
    cart,
    cartLoading,
    closeCart,
    updateCartQuantity,
    removeCartItem,
    clearCart,
  } = useApp();
  const [busyDish, setBusyDish] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") closeCart();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [closeCart]);

  const items = cart?.items ?? [];
  const itemCount = cart?.item_count ?? items.reduce((sum, item) => sum + item.quantity, 0);
  const restaurantClosed = cart?.restaurant ? !cart.restaurant.is_open : false;

  async function changeQuantity(dishId: string, next: number) {
    if (busyDish) return;
    setBusyDish(dishId);
    try {
      if (next <= 0) {
        await removeCartItem(dishId);
      } else {
        await updateCartQuantity(dishId, next);
      }
    } finally {
      setBusyDish(null);
    }
  }

  async function handleClear() {
    if (busyDish) return;
    if (!confirmClear) {
      setConfirmClear(true);
      return;
    }
    setBusyDish("__clear__");
    try {
      const ok = await clearCart();
      if (ok) setConfirmClear(false);
    } finally {
      setBusyDish(null);
    }
  }

  return (
    <div className="fixed inset-0 z-[70]" role="presentation">
      <button
        type="button"
        aria-label="Close cart"
        onClick={closeCart}
        className="animate-cg-fade absolute inset-0 h-full w-full cursor-default bg-[#1c1c1c]/45 backdrop-blur-[2px]"
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="Your cart"
        className="animate-cg-slide-in-right absolute inset-y-0 right-0 flex w-full max-w-md flex-col bg-[#fff8f8] shadow-[-24px_0_60px_-30px_rgba(110,22,32,0.6)]"
      >
        <header className="flex items-center justify-between gap-3 border-b border-[#f1e1e1] bg-white px-4 py-4 sm:px-5">
          <div className="flex min-w-0 items-center gap-3">
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
              <CartIcon className="h-6 w-6" />
            </span>
            <div className="min-w-0">
              <h2 className="font-display text-xl font-extrabold tracking-tight text-[#1c1c1c]">
                Your cart
              </h2>
              <p className="text-[13px] text-[#7d6a6a]">
                {itemCount > 0
                  ? `${itemCount} ${itemCount === 1 ? "item" : "items"}`
                  : "Nothing here yet"}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={closeCart}
            aria-label="Close cart"
            className="inline-flex h-11 w-11 items-center justify-center rounded-full border border-[#eddada] bg-white text-[#5c4b4b] transition-colors hover:bg-[#fff1f1] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
          >
            <XIcon className="h-5 w-5" />
          </button>
        </header>

        <div className="cg-scroll flex-1 overflow-y-auto px-4 py-4 sm:px-5">
          {cartLoading && !cart ? (
            <div className="space-y-3" role="status" aria-label="Loading cart">
              <div className="cg-skeleton h-16 w-full" />
              <div className="cg-skeleton h-24 w-full" />
              <div className="cg-skeleton h-24 w-full" />
              <span className="sr-only">Loading your cart…</span>
            </div>
          ) : items.length === 0 ? (
            <div className="flex flex-col items-center rounded-3xl border border-dashed border-[#e6d2d2] bg-white px-5 py-10 text-center">
              <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
                <CartIcon className="h-7 w-7" />
              </span>
              <p className="mt-4 font-display text-xl font-bold text-[#1c1c1c]">
                Your cart is empty
              </p>
              <p className="mt-1.5 max-w-xs text-[15px] leading-relaxed text-[#7d6a6a]">
                Browse a restaurant menu or ask the Genie what&apos;s good today.
              </p>
              <Link
                href="/"
                onClick={closeCart}
                className="cg-btn-primary mt-5"
              >
                Browse restaurants
              </Link>
            </div>
          ) : (
            <div className="space-y-4">
              {cart?.restaurant ? (
                <div className="rounded-2xl border border-[#f1e1e1] bg-white p-4">
                  <div className="flex items-start gap-3">
                    <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744]">
                      <StoreIcon className="h-5 w-5" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Link
                          href={`/restaurant/${cart.restaurant.id}`}
                          onClick={closeCart}
                          className="break-words text-base font-bold text-[#1c1c1c] hover:text-[#e23744] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                        >
                          {cart.restaurant.name}
                        </Link>
                        <span
                          className={`rounded-full border px-2.5 py-0.5 text-xs font-bold ${
                            cart.restaurant.is_open
                              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                              : "border-rose-200 bg-rose-50 text-rose-700"
                          }`}
                        >
                          {cart.restaurant.is_open ? "Open" : "Closed"}
                        </span>
                      </div>
                      <p className="mt-1 text-[13px] text-[#7d6a6a]">
                        {[cart.restaurant.cuisine, cart.restaurant.city]
                          .filter(Boolean)
                          .join(" · ")}
                      </p>
                    </div>
                  </div>
                  {restaurantClosed ? (
                    <p className="mt-3 flex items-start gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-[13px] text-rose-800">
                      <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                      <span>
                        This restaurant is marked closed, so this cart cannot be ordered. Remove
                        the items to start fresh elsewhere.
                      </span>
                    </p>
                  ) : null}
                </div>
              ) : null}

              {cart?.warnings.length ? (
                <ul className="space-y-1.5 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3.5 text-[13px] text-amber-900">
                  {cart.warnings.map((warning, index) => (
                    <li key={`${index}-${warning}`} className="flex items-start gap-2">
                      <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                      <span className="break-words">{warning}</span>
                    </li>
                  ))}
                </ul>
              ) : null}

              <ul className="space-y-2.5">
                {items.map((item) => {
                  const unknownAllergens =
                    item.allergens.length === 0 || item.allergen_info_status === "unknown";
                  const busy = busyDish === item.dish_id;
                  return (
                    <li
                      key={item.dish_id}
                      className="flex gap-3 rounded-2xl border border-[#f1e1e1] bg-white p-3.5"
                    >
                      <div className="relative h-20 w-20 shrink-0 overflow-hidden rounded-xl bg-[#fff1f1]">
                        <FoodImage
                          src={dishImage(
                            { name: item.name, veg_type: item.veg_type },
                            cart?.restaurant?.cuisine,
                          )}
                          alt={`Representative photo of ${item.name}`}
                          sizes="80px"
                        />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <VegBadge vegType={item.veg_type} />
                              <p className="break-words text-[15px] font-bold leading-snug text-[#1c1c1c]">
                                {item.name}
                              </p>
                            </div>
                            <p className="mt-1 text-[13px] text-[#7d6a6a]">
                              {formatRupees(item.unit_price)} each
                            </p>
                          </div>
                          <p className="shrink-0 text-[15px] font-bold tabular-nums text-[#1c1c1c]">
                            {formatRupees(item.line_total)}
                          </p>
                        </div>

                        {unknownAllergens ? (
                          <p className="mt-1 text-xs leading-snug text-amber-800">
                            Allergen info unknown — not allergen-free
                          </p>
                        ) : (
                          <p className="mt-1 text-xs leading-snug text-[#7d6a6a]">
                            Declared allergens: {item.allergens.join(", ")}
                          </p>
                        )}
                        {item.safe_for_user === false ? (
                          <p className="mt-1 text-xs font-semibold text-rose-700">
                            Doesn&apos;t fit your saved diet or allergen profile
                          </p>
                        ) : null}

                        <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
                          <QuantityStepper
                            value={item.quantity}
                            size="sm"
                            label={item.name}
                            busy={busy}
                            disabled={busyDish !== null && !busy}
                            onChange={(next) => void changeQuantity(item.dish_id, next)}
                          />
                          <button
                            type="button"
                            onClick={() => void changeQuantity(item.dish_id, 0)}
                            disabled={busyDish !== null}
                            aria-label={`Remove ${item.name} from cart`}
                            className="inline-flex h-10 w-10 items-center justify-center rounded-full text-[#a39292] transition-colors hover:bg-rose-50 hover:text-rose-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 disabled:opacity-50"
                          >
                            <TrashIcon className="h-[18px] w-[18px]" />
                          </button>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>

              {cart ? (
                <BudgetMeter budget={cart.budget} total={cart.pricing.total} />
              ) : null}
            </div>
          )}
        </div>

        {items.length > 0 && cart ? (
          <footer className="border-t border-[#f1e1e1] bg-white px-4 py-4 sm:px-5">
            <dl className="space-y-1.5 text-[15px]">
              <div className="flex items-center justify-between gap-3 text-[#7d6a6a]">
                <dt>Subtotal</dt>
                <dd className="tabular-nums">{formatRupees(cart.pricing.subtotal)}</dd>
              </div>
              <div className="flex items-baseline justify-between gap-3">
                <dt className="font-bold text-[#1c1c1c]">Total</dt>
                <dd className="font-display text-2xl font-extrabold tabular-nums text-[#1c1c1c]">
                  {formatRupees(cart.pricing.total)}
                </dd>
              </div>
            </dl>
            <p className="mt-1.5 text-xs leading-relaxed text-[#918080]">
              Total equals subtotal — the dataset defines no delivery fee or taxes.
            </p>

            <div className="mt-4 flex gap-2">
              <button
                type="button"
                onClick={() => void handleClear()}
                disabled={busyDish !== null}
                className={`cg-btn-secondary shrink-0 px-4 ${
                  confirmClear ? "border-rose-300 text-rose-700 hover:bg-rose-50" : ""
                }`}
              >
                {busyDish === "__clear__" ? (
                  <Spinner className="h-3.5 w-3.5" />
                ) : confirmClear ? (
                  "Yes, clear"
                ) : (
                  "Clear"
                )}
              </button>
              <Link
                href="/checkout"
                onClick={closeCart}
                className="cg-btn-primary flex-1"
              >
                {restaurantClosed ? "Review & checkout" : "Go to checkout"}
              </Link>
            </div>
            {confirmClear ? (
              <button
                type="button"
                onClick={() => setConfirmClear(false)}
                className="mt-2.5 text-[13px] font-semibold text-[#7d6a6a] underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
              >
                Keep my items
              </button>
            ) : null}
          </footer>
        ) : null}
      </aside>
    </div>
  );
}
