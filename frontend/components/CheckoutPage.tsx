"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  ApiError,
  getErrorMessage,
  isUnauthorizedError,
  placeOrder,
  previewOrder,
} from "@/lib/api";
import {
  formatAllergens,
  formatClockTime,
  formatDateTime,
  formatEta,
  formatRupees,
  locationLabel,
} from "@/lib/format";
import { dishImage, restaurantCover } from "@/lib/images";
import type { CartView, OrderView, PreviewSession } from "@/lib/types";
import { useApp } from "./AppProvider";
import FoodImage from "./FoodImage";
import {
  AlertTriangleIcon,
  ArrowLeftIcon,
  CartIcon,
  CheckCircleIcon,
  ClockIcon,
  InfoIcon,
  ReceiptIcon,
  RefreshIcon,
  ShieldIcon,
  SparklesIcon,
  StoreIcon,
  TrashIcon,
} from "./Icons";
import { OrderItems, OrderStatusBadge } from "./OrderParts";
import QuantityStepper from "./QuantityStepper";
import { BudgetMeter, Spinner, VegBadge } from "./ui";

interface PreviewState {
  session: PreviewSession;
  deadlineMs: number | null;
  cartFingerprint: string;
}

function fingerprintOf(cart: CartView): string {
  return [
    cart.version ?? "v?",
    cart.restaurant?.id ?? "",
    cart.items.map((item) => `${item.dish_id}:${item.quantity}`).join(","),
  ].join("|");
}

function deadlineFor(session: PreviewSession): number | null {
  if (session.expiresAt) {
    const parsed = Date.parse(session.expiresAt);
    if (!Number.isNaN(parsed)) return parsed;
  }
  if (session.preview.expires_in_seconds !== null) {
    return Date.now() + session.preview.expires_in_seconds * 1000;
  }
  return null;
}

function formatCountdown(seconds: number): string {
  const safe = Math.max(0, seconds);
  const minutes = Math.floor(safe / 60);
  const rest = safe % 60;
  return `${minutes}:${String(rest).padStart(2, "0")}`;
}

function CheckoutSkeleton() {
  return (
    <div
      className="cg-container py-4 sm:py-7"
      role="status"
      aria-label="Loading checkout"
    >
      <div className="cg-skeleton h-5 w-32" />
      <div className="cg-skeleton mt-3 h-9 w-64" />
      <div className="mt-6 grid gap-6 lg:grid-cols-[1.4fr_0.9fr]">
        <div className="space-y-4">
          <div className="cg-skeleton h-24 w-full" />
          <div className="cg-skeleton h-28 w-full" />
          <div className="cg-skeleton h-28 w-full" />
        </div>
        <div className="cg-skeleton h-72 w-full" />
      </div>
      <span className="sr-only">Loading your cart…</span>
    </div>
  );
}

export default function CheckoutPage() {
  const {
    cart,
    cartLoading,
    refreshCart,
    updateCartQuantity,
    removeCartItem,
    clearCart,
    handleUnauthorized,
    bumpOrdersVersion,
    pushToast,
    openGenie,
  } = useApp();

  const [busyDish, setBusyDish] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const [previewState, setPreviewState] = useState<PreviewState | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [placing, setPlacing] = useState(false);
  const [highValueAck, setHighValueAck] = useState(false);
  const [forceHighValue, setForceHighValue] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [previewNotice, setPreviewNotice] = useState<string | null>(null);
  const [placedOrder, setPlacedOrder] = useState<OrderView | null>(null);
  const [now, setNow] = useState(() => Date.now());

  // Sync with the server when the page opens.
  useEffect(() => {
    void refreshCart();
  }, [refreshCart]);

  const currentFingerprint = cart ? fingerprintOf(cart) : "";

  // Any cart change (from this page, the Genie, or another device) invalidates
  // the confirmation token so a stale preview can never be used to order. The
  // token is only treated as active while its cart fingerprint still matches.
  const activePreviewState =
    previewState && previewState.cartFingerprint === currentFingerprint
      ? previewState
      : null;
  const previewInvalidated =
    previewState !== null &&
    previewState.cartFingerprint !== currentFingerprint &&
    !placedOrder &&
    cart !== null &&
    cart.items.length > 0;
  const shownPreviewNotice =
    previewNotice ??
    (previewInvalidated
      ? "Your cart changed, so the previous preview was cleared. Preview the order again before placing it."
      : null);

  // Countdown ticker while a preview is on screen.
  const activeDeadlineMs = activePreviewState?.deadlineMs ?? null;
  useEffect(() => {
    if (activeDeadlineMs === null) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [activeDeadlineMs]);

  function resetPreview(notice?: string) {
    setPreviewState(null);
    setHighValueAck(false);
    setForceHighValue(false);
    setActionError(null);
    if (notice) setPreviewNotice(notice);
  }

  async function changeQuantity(dishId: string, next: number) {
    if (busyDish || placing) return;
    if (previewState) {
      resetPreview(
        "Your cart changed, so the previous preview was cleared. Preview the order again before placing it.",
      );
    } else {
      setPreviewNotice(null);
    }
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

  async function handleClearCart() {
    if (busyDish || placing) return;
    if (!confirmClear) {
      setConfirmClear(true);
      return;
    }
    resetPreview();
    setPreviewNotice(null);
    setBusyDish("__clear__");
    try {
      const ok = await clearCart();
      if (ok) setConfirmClear(false);
    } finally {
      setBusyDish(null);
    }
  }

  async function handlePreview() {
    if (previewing || placing || !cart || cart.items.length === 0) return;
    setPreviewing(true);
    setActionError(null);
    setPreviewNotice(null);
    try {
      const session = await previewOrder();
      setNow(Date.now());
      setPreviewState({
        session,
        deadlineMs: deadlineFor(session),
        cartFingerprint: fingerprintOf(cart),
      });
      setHighValueAck(false);
      setForceHighValue(false);
    } catch (err) {
      if (isUnauthorizedError(err)) {
        handleUnauthorized();
        return;
      }
      setActionError(getErrorMessage(err));
      void refreshCart();
    } finally {
      setPreviewing(false);
    }
  }

  async function handlePlaceOrder() {
    const active = activePreviewState;
    if (!active || placing || previewing) return;
    const { session, deadlineMs } = active;
    const expired = deadlineMs !== null && Date.now() >= deadlineMs;
    if (expired) {
      setActionError(
        "This preview has expired. Generate a fresh preview to get a new confirmation.",
      );
      return;
    }
    const needsHighValue =
      session.preview.requires_high_value_confirmation || forceHighValue;
    if (needsHighValue && !highValueAck) {
      setActionError(
        "Tick the high-value confirmation box before placing this order.",
      );
      return;
    }

    setPlacing(true);
    setActionError(null);
    try {
      const order = await placeOrder(
        session.confirmationToken,
        needsHighValue && highValueAck,
      );
      setPreviewState(null);
      setHighValueAck(false);
      setForceHighValue(false);
      setPreviewNotice(null);
      setPlacedOrder(order);
      bumpOrdersVersion();
      pushToast("Order placed successfully", "success");
      void refreshCart();
    } catch (err) {
      if (isUnauthorizedError(err)) {
        handleUnauthorized();
        return;
      }
      const code = err instanceof ApiError ? err.code : "";
      const message = getErrorMessage(err);
      if (code === "HIGH_VALUE_CONFIRMATION_REQUIRED") {
        // The server did not consume the token — keep the preview and ask again.
        setForceHighValue(true);
        setHighValueAck(false);
        setActionError(
          "This order needs the extra high-value confirmation. Tick the box and place it again.",
        );
      } else if (code === "CONFIRMATION_STALE") {
        resetPreview();
        setActionError(
          `${message} Your cart changed — generate a fresh preview to continue.`,
        );
        void refreshCart();
      } else if (code === "CONFIRMATION_INVALID") {
        resetPreview();
        setActionError(
          `${message} Generate a fresh preview to continue.`,
        );
        void refreshCart();
      } else {
        resetPreview();
        setActionError(message);
        void refreshCart();
      }
    } finally {
      setPlacing(false);
    }
  }

  // ---- Success view ---------------------------------------------------------
  if (placedOrder) {
    const order = placedOrder;
    const eta = order.eta;
    return (
      <div className="mx-auto w-full max-w-3xl px-4 py-6 sm:px-6 sm:py-10 lg:px-8">
        <div className="cg-card animate-cg-rise overflow-hidden">
          <div className="border-b border-[#f1e1e1] bg-emerald-50/70 px-5 py-7 text-center sm:px-8">
            <span className="mx-auto flex h-[72px] w-[72px] items-center justify-center rounded-full bg-emerald-600 text-white shadow-[0_16px_30px_-14px_rgba(5,150,105,0.9)]">
              <CheckCircleIcon className="h-9 w-9" />
            </span>
            <p className="cg-eyebrow mt-4">Order confirmed</p>
            <h1 className="mt-1.5 font-display text-[34px] font-extrabold tracking-tight text-[#1c1c1c] sm:text-[40px]">
              Your order is placed!
            </h1>
            <p className="mx-auto mt-2.5 max-w-md text-[15px] leading-relaxed text-[#6e5b5b] sm:text-base">
              {order.restaurant?.name
                ? `We sent your order to ${order.restaurant.name}.`
                : "We sent your order to the restaurant."}{" "}
              Track its progress from the Orders page.
            </p>
            <div className="mt-3.5 flex justify-center">
              <OrderStatusBadge status={order.status} />
            </div>
          </div>

          <div className="space-y-5 px-5 py-6 sm:px-8">
            <dl className="grid grid-cols-2 gap-3 text-[13px] sm:grid-cols-4">
              <div className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-3.5 py-3.5">
                <dt className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                  Order ID
                </dt>
                <dd className="mt-1 break-all font-mono text-[13px] font-bold text-[#1c1c1c]">
                  {order.order_id}
                </dd>
              </div>
              <div className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-3.5 py-3.5">
                <dt className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                  Total charged
                </dt>
                <dd className="mt-1 font-display text-lg font-extrabold tabular-nums text-[#1c1c1c]">
                  {formatRupees(order.pricing.total)}
                </dd>
              </div>
              <div className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-3.5 py-3.5">
                <dt className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                  Placed
                </dt>
                <dd className="mt-1 text-[13px] font-semibold text-[#2d2424]">
                  {formatDateTime(order.placed_at)}
                </dd>
              </div>
              <div className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-3.5 py-3.5">
                <dt className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                  Estimated arrival
                </dt>
                <dd className="mt-1 text-[13px] font-semibold text-[#2d2424]">
                  {order.remaining_eta_minutes !== null
                    ? formatEta(order.remaining_eta_minutes)
                    : order.estimated_delivery_at
                      ? formatDateTime(order.estimated_delivery_at)
                      : "—"}
                </dd>
              </div>
            </dl>

            {eta && eta.total_minutes !== null ? (
              <p className="flex items-start gap-2.5 rounded-2xl border border-[#f1e1e1] bg-white px-4 py-3 text-[13px] leading-relaxed text-[#6e5b5b]">
                <ClockIcon className="mt-0.5 h-[18px] w-[18px] shrink-0 text-[#e23744]" />
                <span>
                  ETA estimate: {formatEta(eta.total_minutes)} from {order.restaurant?.name ?? "the restaurant"}
                  {eta.user_location ? ` using ${locationLabel(eta.user_location)}` : ""}.
                  Timings are estimates from the dataset, not a live rider feed.
                </span>
              </p>
            ) : null}

            <section aria-labelledby="placed-items-heading">
              <h2
                id="placed-items-heading"
                className="text-xs font-bold uppercase tracking-[0.12em] text-[#a39292]"
              >
                Items ordered
              </h2>
              <div className="mt-2.5 rounded-2xl border border-[#f1e1e1] bg-white px-4 py-4">
                <OrderItems items={order.items} />
              </div>
            </section>

            <dl className="space-y-1.5 rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-4 py-4 text-[15px]">
              <div className="flex items-center justify-between gap-3 text-[#7d6a6a]">
                <dt>Subtotal</dt>
                <dd className="tabular-nums">
                  {formatRupees(order.pricing.subtotal)}
                </dd>
              </div>
              <div className="flex items-baseline justify-between gap-3 border-t border-[#f1e1e1] pt-2">
                <dt className="font-bold text-[#1c1c1c]">Total</dt>
                <dd className="font-display text-2xl font-extrabold tabular-nums text-[#1c1c1c]">
                  {formatRupees(order.pricing.total)}
                </dd>
              </div>
              <p className="pt-1 text-xs leading-relaxed text-[#918080]">
                Total equals subtotal — the dataset defines no delivery fee, packaging charge
                or tax, and CraveGenie adds none.
              </p>
            </dl>

            {order.can_cancel ? (
              <p className="flex items-start gap-2.5 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-[13px] leading-relaxed text-amber-900">
                <InfoIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
                <span>
                  Plans changed? You can cancel this order from the Orders page until it
                  goes out for delivery.
                </span>
              </p>
            ) : null}

            <div className="flex flex-wrap gap-3 pt-1">
              <Link href="/orders" className="cg-btn-primary min-h-12 px-6 text-base">
                <ReceiptIcon className="h-5 w-5" />
                Track your order
              </Link>
              <Link href="/" className="cg-btn-secondary min-h-12 px-6 text-base">
                Order something else
              </Link>
              <button
                type="button"
                onClick={() => openGenie("What else is good that fits my profile?")}
                className="cg-btn-secondary min-h-12 px-6 text-base"
              >
                <SparklesIcon className="h-5 w-5 text-[#e23744]" />
                Ask the Genie
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ---- Loading --------------------------------------------------------------
  if (cartLoading && !cart) return <CheckoutSkeleton />;

  // ---- Empty cart -----------------------------------------------------------
  if (!cart || cart.items.length === 0) {
    return (
      <div className="mx-auto w-full max-w-2xl px-4 py-12 sm:px-6 sm:py-16">
        <div className="cg-card flex flex-col items-center px-5 py-10 text-center sm:px-8 sm:py-12">
          <span className="flex h-[72px] w-[72px] items-center justify-center rounded-3xl bg-[#fff0f1] text-[#e23744]">
            <CartIcon className="h-9 w-9" />
          </span>
          <h1 className="mt-5 font-display text-[34px] font-extrabold tracking-tight text-[#1c1c1c] sm:text-[40px]">
            Your cart is empty
          </h1>
          <p className="mt-2.5 max-w-md text-[15px] leading-relaxed text-[#7d6a6a]">
            Add dishes from a restaurant menu, or ask the Genie to find something that fits
            your diet, allergens and budget. Then come back here to review and place your
            order.
          </p>
          <div className="mt-6 flex flex-wrap justify-center gap-3">
            <Link href="/" className="cg-btn-primary min-h-12 px-6 text-base">
              <ArrowLeftIcon className="h-5 w-5" />
              Browse restaurants
            </Link>
            <button
              type="button"
              onClick={() =>
                openGenie("Recommend something good that fits my profile and budget")
              }
              className="cg-btn-secondary min-h-12 px-6 text-base"
            >
              <SparklesIcon className="h-5 w-5 text-[#e23744]" />
              Ask the Genie
            </button>
          </div>
        </div>
      </div>
    );
  }

  // ---- Cart contents --------------------------------------------------------
  const preview = activePreviewState?.session.preview ?? null;
  const deadlineMs = activePreviewState?.deadlineMs ?? null;
  const expired = deadlineMs !== null && now >= deadlineMs;
  const remainingSeconds =
    deadlineMs === null ? null : Math.max(0, Math.ceil((deadlineMs - now) / 1000));
  const requiresHighValue =
    (preview?.requires_high_value_confirmation ?? false) || forceHighValue;
  const highValueThreshold = preview?.high_value_threshold ?? 2000;
  const restaurantClosed = cart.restaurant ? !cart.restaurant.is_open : false;
  const total = cart.pricing.total;
  const itemCount = cart.item_count;

  const previewEta = preview?.eta ?? null;
  const previewLocation = previewEta?.user_location
    ? locationLabel(previewEta.user_location)
    : null;

  return (
    <div className="cg-container pb-24 pt-4 sm:pb-28 sm:pt-7">
      <section className="cg-hero-grid relative overflow-hidden rounded-[26px] border border-[#f7dede] bg-[#fff1ee] px-5 py-6 sm:rounded-[32px] sm:px-8 sm:py-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="cg-eyebrow flex items-center gap-2">
              <span aria-hidden="true" className="h-[3px] w-5 rounded-full bg-[#e23744]" />
              Checkout
            </p>
            <h1 className="mt-2 font-display text-[34px] font-extrabold leading-[1.08] tracking-tight text-[#1c1c1c] sm:text-[44px]">
              Review your order
            </h1>
            <p className="mt-2.5 max-w-xl text-[15px] leading-relaxed text-[#6e5b5b] sm:text-base">
              Adjust quantities, preview your total and ETA, then confirm. Adding items to your
              cart never places an order — only the Place order button does.
            </p>
          </div>
          <Link href="/" className="cg-btn-secondary min-h-12 shrink-0 px-6 text-base">
            <ArrowLeftIcon className="h-5 w-5" />
            Keep browsing
          </Link>
        </div>
      </section>

      <div className="mt-6 grid items-start gap-6 lg:grid-cols-[1.35fr_0.95fr]">
        {/* Left: cart editor */}
        <div className="space-y-4">
          <section aria-labelledby="cart-items-heading" className="cg-card overflow-hidden">
            <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[#f1e1e1] px-4 py-4 sm:px-5">
              <div className="flex items-center gap-3">
                <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
                  <CartIcon className="h-6 w-6" />
                </span>
                <div>
                  <h2
                    id="cart-items-heading"
                    className="font-display text-xl font-extrabold tracking-tight text-[#1c1c1c]"
                  >
                    Cart items
                  </h2>
                  <p className="text-[13px] text-[#7d6a6a]">
                    {itemCount} {itemCount === 1 ? "item" : "items"} · one restaurant per cart
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                {cartLoading ? (
                  <span className="inline-flex items-center gap-1.5 text-[13px] text-[#918080]">
                    <Spinner className="h-4 w-4 text-[#e23744]" />
                    Syncing…
                  </span>
                ) : null}
                <button
                  type="button"
                  onClick={() => void handleClearCart()}
                  disabled={busyDish !== null || placing}
                  className={`cg-btn-secondary min-h-10 px-4 py-2 text-[13px] ${
                    confirmClear
                      ? "border-rose-300 text-rose-700 hover:border-rose-300 hover:bg-rose-50"
                      : ""
                  }`}
                >
                  {busyDish === "__clear__" ? (
                    <Spinner className="h-4 w-4" />
                  ) : (
                    <TrashIcon className="h-4 w-4" />
                  )}
                  {confirmClear ? "Yes, clear cart" : "Clear cart"}
                </button>
                {confirmClear ? (
                  <button
                    type="button"
                    onClick={() => setConfirmClear(false)}
                    disabled={busyDish !== null}
                    className="inline-flex min-h-10 items-center px-2 text-[13px] font-semibold text-[#7d6a6a] underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                  >
                    Keep
                  </button>
                ) : null}
              </div>
            </header>

            <div className="space-y-4 px-4 py-4 sm:px-5 sm:py-5">
              {cart.restaurant ? (
                <div className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] p-3.5">
                  <div className="flex items-center gap-3.5">
                    <div className="relative h-16 w-16 shrink-0 overflow-hidden rounded-xl bg-[#fff1f1]">
                      <FoodImage
                        src={restaurantCover(cart.restaurant, "card")}
                        alt={`Representative photo for ${cart.restaurant.name}`}
                        sizes="64px"
                      />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Link
                          href={`/restaurant/${cart.restaurant.id}`}
                          className="break-words text-base font-bold text-[#1c1c1c] hover:text-[#e23744] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                        >
                          {cart.restaurant.name}
                        </Link>
                        <span
                          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-bold ${
                            cart.restaurant.is_open
                              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                              : "border-rose-200 bg-rose-50 text-rose-700"
                          }`}
                        >
                          <span
                            aria-hidden="true"
                            className={`h-2 w-2 rounded-full ${
                              cart.restaurant.is_open ? "bg-emerald-500" : "bg-rose-500"
                            }`}
                          />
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
                    <p
                      role="alert"
                      className="mt-3 flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-[13px] leading-relaxed text-rose-800"
                    >
                      <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                      <span>
                        This restaurant is marked closed in the dataset, so this cart can&apos;t
                        be ordered. Remove these items and pick another open restaurant.
                      </span>
                    </p>
                  ) : null}
                </div>
              ) : null}

              {cart.warnings.length > 0 ? (
                <ul
                  role="alert"
                  className="space-y-2 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3.5 text-[13px] text-amber-900"
                >
                  {cart.warnings.map((warning, index) => (
                    <li key={`${index}-${warning}`} className="flex items-start gap-2">
                      <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                      <span className="break-words">{warning}</span>
                    </li>
                  ))}
                </ul>
              ) : null}

              <ul className="space-y-3">
                {cart.items.map((item) => {
                  const unknownAllergens =
                    item.allergens.length === 0 ||
                    item.allergen_info_status === "unknown";
                  const busy = busyDish === item.dish_id;
                  const locked = placing || (busyDish !== null && !busy);
                  return (
                    <li
                      key={item.dish_id}
                      className="flex gap-3 rounded-2xl border border-[#f1e1e1] bg-white p-3.5 sm:gap-4 sm:p-4"
                    >
                      <div className="relative h-20 w-20 shrink-0 overflow-hidden rounded-2xl bg-[#fff1f1] sm:h-24 sm:w-24">
                        <FoodImage
                          src={dishImage(
                            { name: item.name, veg_type: item.veg_type },
                            cart.restaurant?.cuisine,
                          )}
                          alt={`Representative photo of ${item.name}`}
                          sizes="(max-width: 640px) 80px, 96px"
                        />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <VegBadge vegType={item.veg_type} />
                              <p className="break-words text-base font-bold leading-snug text-[#1c1c1c]">
                                {item.name}
                              </p>
                            </div>
                            <p className="mt-1 text-[13px] text-[#7d6a6a]">
                              {formatRupees(item.unit_price)} each
                            </p>
                          </div>
                          <p className="shrink-0 text-base font-bold tabular-nums text-[#1c1c1c]">
                            {formatRupees(item.line_total)}
                          </p>
                        </div>

                        {unknownAllergens ? (
                          <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-snug text-amber-800">
                            <AlertTriangleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                            <span>
                              Allergen info unknown — not allergen-free. Confirm with the
                              restaurant.
                            </span>
                          </p>
                        ) : (
                          <p className="mt-1.5 text-xs leading-snug text-[#7d6a6a]">
                            Declared allergens: {formatAllergens(item.allergens)}
                          </p>
                        )}
                        {item.safe_for_user === false ? (
                          <p className="mt-1 text-xs font-semibold text-rose-700">
                            Doesn&apos;t fit your saved diet or allergen profile — remove it or
                            update your profile.
                          </p>
                        ) : null}

                        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                          <QuantityStepper
                            value={item.quantity}
                            size="sm"
                            label={item.name}
                            busy={busy}
                            disabled={locked}
                            max={restaurantClosed ? item.quantity : 20}
                            onChange={(next) => void changeQuantity(item.dish_id, next)}
                          />
                          <button
                            type="button"
                            onClick={() => void changeQuantity(item.dish_id, 0)}
                            disabled={locked}
                            aria-label={`Remove ${item.name} from cart`}
                            className="inline-flex min-h-10 items-center gap-1.5 rounded-full px-3.5 py-2 text-[13px] font-semibold text-[#918080] transition-colors hover:bg-rose-50 hover:text-rose-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 disabled:opacity-50"
                          >
                            <TrashIcon className="h-[18px] w-[18px]" />
                            Remove
                          </button>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>

              <dl className="space-y-1.5 rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-4 py-4 text-[15px]">
                <div className="flex items-center justify-between gap-3 text-[#7d6a6a]">
                  <dt>Subtotal</dt>
                  <dd className="tabular-nums">{formatRupees(cart.pricing.subtotal)}</dd>
                </div>
                <div className="flex items-baseline justify-between gap-3">
                  <dt className="font-bold text-[#1c1c1c]">Total</dt>
                  <dd className="font-display text-2xl font-extrabold tabular-nums text-[#1c1c1c]">
                    {formatRupees(total)}
                  </dd>
                </div>
                <p className="pt-1 text-xs leading-relaxed text-[#918080]">
                  Total equals subtotal. The dataset defines no delivery fee, packaging charge
                  or tax, so none is invented here.
                </p>
              </dl>

              <BudgetMeter budget={cart.budget} total={total} />
            </div>
          </section>

          <p className="flex items-start gap-2.5 rounded-2xl border border-[#f1e1e1] bg-white px-5 py-4 text-[13px] leading-relaxed text-[#7d6a6a]">
            <ShieldIcon className="mt-0.5 h-[18px] w-[18px] shrink-0 text-emerald-600" />
            <span>
              Diet, allergen, budget and restaurant-open checks run on the server when you
              preview and again when you place the order. Food photos are representative.
            </span>
          </p>
        </div>

        {/* Right: preview + confirm */}
        <aside className="space-y-4 lg:sticky lg:top-[172px] xl:top-24">
          <section aria-labelledby="place-order-heading" className="cg-card overflow-hidden">
            <header className="border-b border-[#f1e1e1] px-4 py-4 sm:px-5">
              <div className="flex items-center gap-3">
                <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
                  <ReceiptIcon className="h-6 w-6" />
                </span>
                <div>
                  <h2
                    id="place-order-heading"
                    className="font-display text-xl font-extrabold tracking-tight text-[#1c1c1c]"
                  >
                    Preview &amp; confirm
                  </h2>
                  <p className="text-[13px] text-[#7d6a6a]">
                    Two steps: preview, then place.
                  </p>
                </div>
              </div>
            </header>

            <div className="space-y-4 px-4 py-4 sm:px-5 sm:py-5">
              {shownPreviewNotice ? (
                <p
                  role="status"
                  className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-3 text-[13px] leading-relaxed text-amber-900"
                >
                  <InfoIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
                  <span className="break-words">{shownPreviewNotice}</span>
                </p>
              ) : null}

              {actionError ? (
                <p
                  role="alert"
                  className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-[13px] leading-relaxed text-rose-800"
                >
                  <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
                  <span className="break-words">{actionError}</span>
                </p>
              ) : null}

              {!preview || !activePreviewState ? (
                <div className="space-y-3.5">
                  <div className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-4 py-4">
                    <div className="flex items-center justify-between gap-3 text-[15px]">
                      <span className="text-[#7d6a6a]">
                        {itemCount} {itemCount === 1 ? "item" : "items"}
                      </span>
                      <span className="font-display text-2xl font-extrabold tabular-nums text-[#1c1c1c]">
                        {formatRupees(total)}
                      </span>
                    </div>
                    <p className="mt-2 text-[13px] leading-relaxed text-[#918080]">
                      Generate a preview to confirm the final total, check your budget, see
                      the estimated arrival, and get a single-use confirmation valid for 10
                      minutes.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handlePreview()}
                    disabled={previewing || placing || restaurantClosed}
                    className="cg-btn-primary w-full py-3.5 text-base"
                  >
                    {previewing ? (
                      <>
                        <Spinner className="h-[18px] w-[18px]" />
                        Building preview…
                      </>
                    ) : (
                      "Preview order"
                    )}
                  </button>
                  {restaurantClosed ? (
                    <p className="text-center text-[13px] font-medium text-rose-700">
                      Remove the items to order from an open restaurant.
                    </p>
                  ) : (
                    <p className="text-center text-[13px] leading-relaxed text-[#918080]">
                      Previewing doesn&apos;t place an order or charge you.
                    </p>
                  )}
                </div>
              ) : (
                <div className="space-y-4">
                  {/* Preview status row */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs font-bold text-amber-900">
                      <ClockIcon className="h-4 w-4" />
                      Awaiting your confirmation
                    </span>
                    {remainingSeconds !== null ? (
                      expired ? (
                        <span className="rounded-full border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-bold text-rose-800">
                          Preview expired
                        </span>
                      ) : (
                        <span
                          className="rounded-full border border-[#eddada] bg-white px-3 py-1.5 text-xs font-semibold tabular-nums text-[#5c4b4b]"
                          aria-label={`Confirmation expires in ${formatCountdown(remainingSeconds)}`}
                        >
                          Valid {formatCountdown(remainingSeconds)}
                          {deadlineMs !== null ? ` · until ${formatClockTime(deadlineMs)}` : ""}
                        </span>
                      )
                    ) : null}
                  </div>

                  {expired ? (
                    <p
                      role="alert"
                      className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-[13px] leading-relaxed text-rose-800"
                    >
                      <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
                      <span>
                        This preview expired after 10 minutes, so it can&apos;t be used to
                        place the order. Generate a fresh preview — your cart is unchanged.
                      </span>
                    </p>
                  ) : null}

                  {/* Preview restaurant / items */}
                  {preview.restaurant ? (
                    <div className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-4 py-3.5">
                      <p className="break-words text-[15px] font-bold text-[#1c1c1c]">
                        {preview.restaurant.name}
                      </p>
                      <p className="mt-0.5 text-[13px] text-[#7d6a6a]">
                        {[preview.restaurant.cuisine, preview.restaurant.city]
                          .filter(Boolean)
                          .join(" · ")}
                      </p>
                    </div>
                  ) : null}

                  <ul className="space-y-2">
                    {preview.items.map((item, index) => (
                      <li
                        key={`${item.dish_id || item.name}-${index}`}
                        className="flex items-start justify-between gap-2.5 text-[13px]"
                      >
                        <span className="min-w-0">
                          <span className="break-words font-semibold text-[#2d2424]">
                            {item.quantity} × {item.name}
                          </span>
                          <span className="block text-xs text-[#918080]">
                            {formatRupees(item.unit_price)} each
                          </span>
                        </span>
                        <span className="shrink-0 font-semibold tabular-nums text-[#2d2424]">
                          {formatRupees(item.line_total)}
                        </span>
                      </li>
                    ))}
                  </ul>

                  {/* Preview pricing */}
                  <dl className="space-y-2 rounded-2xl border border-[#f1e1e1] bg-white px-4 py-3.5 text-[13px]">
                    <div className="flex items-center justify-between gap-3 text-[#7d6a6a]">
                      <dt>Subtotal</dt>
                      <dd className="tabular-nums">{formatRupees(preview.pricing.subtotal)}</dd>
                    </div>
                    <div className="flex items-baseline justify-between gap-3 border-t border-[#f7e9e9] pt-2">
                      <dt className="font-bold text-[#1c1c1c]">
                        Total{" "}
                        <span className="font-normal text-[#918080]">(equals subtotal)</span>
                      </dt>
                      <dd className="font-display text-2xl font-extrabold tabular-nums text-[#1c1c1c]">
                        {formatRupees(preview.pricing.total)}
                      </dd>
                    </div>
                    {previewEta && previewEta.total_minutes !== null ? (
                      <div className="flex items-start justify-between gap-3 border-t border-[#f7e9e9] pt-2 text-xs text-[#6e5b5b]">
                        <dt className="flex items-center gap-1.5">
                          <ClockIcon className="h-4 w-4 text-[#e23744]" />
                          Estimated arrival
                        </dt>
                        <dd className="text-right">
                          {formatEta(previewEta.total_minutes)}
                          {previewEta.distance_km !== null
                            ? ` · ~${previewEta.distance_km.toFixed(1)} km`
                            : ""}
                          {previewLocation ? (
                            <span className="block text-[11px] text-[#918080]">
                              via {previewLocation}
                            </span>
                          ) : null}
                        </dd>
                      </div>
                    ) : (
                      <div className="border-t border-[#f7e9e9] pt-2 text-xs text-[#918080]">
                        ETA isn&apos;t available for this profile location.
                      </div>
                    )}
                  </dl>

                  <BudgetMeter
                    budget={preview.budget}
                    total={preview.pricing.total}
                    compact
                  />

                  {/* High-value safeguard */}
                  {requiresHighValue ? (
                    <div className="rounded-2xl border border-amber-300 bg-amber-50 px-4 py-3.5">
                      <p className="flex items-start gap-2 text-[13px] font-bold leading-relaxed text-amber-950">
                        <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
                        <span>
                          High-value order: {formatRupees(preview.pricing.total)} is above{" "}
                          {formatRupees(highValueThreshold)}.
                        </span>
                      </p>
                      <p className="mt-1 pl-7 text-xs leading-relaxed text-amber-900">
                        Orders strictly above {formatRupees(highValueThreshold)} need a second
                        explicit confirmation. Please tick the box below to confirm you want
                        to place this order.
                      </p>
                      <label className="mt-3 flex cursor-pointer items-start gap-2.5 rounded-xl border border-amber-200 bg-white px-3.5 py-3 text-[13px] font-semibold leading-snug text-amber-950">
                        <input
                          type="checkbox"
                          checked={highValueAck}
                          onChange={(event) => setHighValueAck(event.target.checked)}
                          disabled={placing || previewing || expired}
                          className="mt-0.5 h-5 w-5 shrink-0 accent-[#e23744] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                        />
                        <span>
                          I confirm I want to place this high-value order of{" "}
                          {formatRupees(preview.pricing.total)}.
                        </span>
                      </label>
                    </div>
                  ) : null}

                  {/* Actions */}
                  <div className="space-y-2.5">
                    {!expired ? (
                      <button
                        type="button"
                        onClick={() => void handlePlaceOrder()}
                        disabled={
                          placing ||
                          previewing ||
                          restaurantClosed ||
                          (requiresHighValue && !highValueAck)
                        }
                        className="cg-btn-primary w-full py-3.5 text-base"
                      >
                        {placing ? (
                          <>
                            <Spinner className="h-[18px] w-[18px]" />
                            Placing order…
                          </>
                        ) : (
                          <>
                            <CheckCircleIcon className="h-5 w-5" />
                            {requiresHighValue
                              ? "Confirm & place high-value order"
                              : "Place order"}
                          </>
                        )}
                      </button>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => void handlePreview()}
                      disabled={previewing || placing}
                      className="cg-btn-secondary w-full py-3 text-[15px]"
                    >
                      {previewing ? (
                        <>
                          <Spinner className="h-[18px] w-[18px]" />
                          Refreshing preview…
                        </>
                      ) : (
                        <>
                          <RefreshIcon className="h-[18px] w-[18px]" />
                          {expired ? "Generate fresh preview" : "Refresh preview"}
                        </>
                      )}
                    </button>
                  </div>

                  <p className="flex items-start gap-2 text-xs leading-relaxed text-[#918080]">
                    <InfoIcon className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>
                      {requiresHighValue
                        ? "Nothing is ordered until you tick the box and press the confirm button above. The confirmation is single-use."
                        : "Nothing is ordered until you press Place order. The confirmation is single-use and bound to this exact cart."}
                    </span>
                  </p>
                </div>
              )}
            </div>
          </section>

          <div className="rounded-2xl border border-[#f1e1e1] bg-white px-4 py-4 text-[13px] leading-relaxed text-[#7d6a6a]">
            <p className="flex items-center gap-2 text-[15px] font-bold text-[#1c1c1c]">
              <StoreIcon className="h-[18px] w-[18px] text-[#e23744]" />
              How ordering works
            </p>
            <ol className="mt-2 list-decimal space-y-1.5 pl-5 marker:font-semibold marker:text-[#c2232f]">
              <li>Preview checks your cart and locks in a 10-minute confirmation token.</li>
              <li>Place order sends that token once; cart edits clear it.</li>
              <li>Orders above ₹2,000 need the extra explicit confirmation.</li>
              <li>Track or cancel early orders from the Orders page.</li>
            </ol>
          </div>
        </aside>
      </div>
    </div>
  );
}
