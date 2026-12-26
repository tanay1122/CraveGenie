"use client";

import Link from "next/link";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useState,
} from "react";
import {
  fetchOrder,
  fetchOrders,
  getErrorMessage,
  isAbort,
  isUnauthorizedError,
  streamOrder,
} from "@/lib/api";
import {
  formatDateTime,
  formatEta,
  formatRupees,
  isCancelledStatus,
  isDeliveredStatus,
  statusHint,
  statusLabel,
} from "@/lib/format";
import type { CancelOrderResponse, OrderView } from "@/lib/types";
import { useApp } from "./AppProvider";
import CancelOrderControl from "./CancelOrderControl";
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  ClockIcon,
  ReceiptIcon,
  RefreshIcon,
  SparklesIcon,
  StoreIcon,
} from "./Icons";
import { OrderItems, OrderStatusBadge, OrderTimeline } from "./OrderParts";
import { Spinner } from "./ui";

type OrderFilter = "all" | "active" | "delivered" | "cancelled";

const FILTERS: ReadonlyArray<{ value: OrderFilter; label: string }> = [
  { value: "all", label: "All" },
  { value: "active", label: "Active" },
  { value: "delivered", label: "Delivered" },
  { value: "cancelled", label: "Cancelled" },
];

function isActiveOrder(order: OrderView): boolean {
  return !isDeliveredStatus(order.status) && !isCancelledStatus(order.status);
}

function OrdersSkeleton() {
  return (
    <div className="space-y-4" role="status" aria-label="Loading orders">
      {Array.from({ length: 3 }).map((_, index) => (
        <div key={index} className="cg-card p-5">
          <div className="flex items-start justify-between gap-4">
            <div className="flex items-center gap-3">
              <div className="cg-skeleton h-11 w-11 rounded-2xl" />
              <div className="space-y-2">
                <div className="cg-skeleton h-4 w-40" />
                <div className="cg-skeleton h-3 w-28" />
              </div>
            </div>
            <div className="cg-skeleton h-6 w-24 rounded-full" />
          </div>
          <div className="mt-4 flex gap-3">
            <div className="cg-skeleton h-8 w-24 rounded-full" />
            <div className="cg-skeleton h-8 w-28 rounded-full" />
          </div>
        </div>
      ))}
      <span className="sr-only">Loading your orders…</span>
    </div>
  );
}

function TrackPanel({
  orderId,
  refreshNonce,
  onUnauthorized,
  onStatusUpdate,
}: {
  orderId: string;
  refreshNonce: number;
  onUnauthorized: () => void;
  onStatusUpdate: (order: OrderView) => void;
}) {
  const [order, setOrder] = useState<OrderView | null>(null);
  const [requestMeta, setRequestMeta] = useState<{
    key: string;
    error: string | null;
  } | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [streamInfo, setStreamInfo] = useState<{
    key: string;
    state: "live" | "ended";
  } | null>(null);
  const requestKey = `${orderId}|${refreshNonce}|${reloadKey}`;
  const loading = requestMeta === null || requestMeta.key !== requestKey;
  const error =
    requestMeta !== null && requestMeta.key === requestKey ? requestMeta.error : null;

  useEffect(() => {
    const controller = new AbortController();
    fetchOrder(orderId, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setOrder(next);
        setRequestMeta({ key: requestKey, error: null });
        onStatusUpdate(next);
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) {
          onUnauthorized();
          return;
        }
        setRequestMeta({ key: requestKey, error: getErrorMessage(err) });
      });
    return () => controller.abort();
  }, [orderId, requestKey, onStatusUpdate, onUnauthorized]);

  const trackedActive = order ? isActiveOrder(order) : false;
  const streamState: "idle" | "connecting" | "live" | "ended" = !trackedActive
    ? "idle"
    : streamInfo && streamInfo.key === requestKey
      ? streamInfo.state
      : "connecting";

  // Live status pushed over SSE while the order is still in progress.
  useEffect(() => {
    if (!trackedActive) return;
    const controller = new AbortController();
    const mark = (state: "live" | "ended") => {
      if (!controller.signal.aborted) setStreamInfo({ key: requestKey, state });
    };
    streamOrder(
      orderId,
      {
        onOrder: (next) => {
          if (controller.signal.aborted) return;
          setOrder(next);
          setRequestMeta({ key: requestKey, error: null });
          setStreamInfo({
            key: requestKey,
            state: isActiveOrder(next) ? "live" : "ended",
          });
          onStatusUpdate(next);
        },
        onDone: () => mark("ended"),
        onTimeout: () => mark("ended"),
        onError: () => mark("ended"),
      },
      controller.signal,
    ).catch((err: unknown) => {
      if (isAbort(err) || controller.signal.aborted) return;
      if (isUnauthorizedError(err)) {
        onUnauthorized();
        return;
      }
      mark("ended");
    });
    return () => controller.abort();
  }, [orderId, trackedActive, requestKey, onStatusUpdate, onUnauthorized]);

  const remainingEta =
    order && order.remaining_eta_minutes !== null
      ? formatEta(order.remaining_eta_minutes)
      : null;
  const terminal = order
    ? isDeliveredStatus(order.status) || isCancelledStatus(order.status)
    : false;

  return (
    <div aria-live="polite">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <p className="flex items-center gap-2 text-[13px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
          <ClockIcon className="h-[18px] w-[18px] text-[#e23744]" />
          Live order tracking
          {trackedActive && streamState === "live" ? (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-bold normal-case tracking-normal text-emerald-800">
              <span className="h-2 w-2 animate-pulse rounded-full bg-emerald-500" />
              Live
            </span>
          ) : trackedActive && streamState === "connecting" ? (
            <span className="text-[11px] font-semibold normal-case tracking-normal text-[#918080]">
              connecting…
            </span>
          ) : null}
        </p>
        <button
          type="button"
          onClick={() => setReloadKey((key) => key + 1)}
          disabled={loading}
          className="inline-flex min-h-10 items-center gap-1.5 rounded-full border border-[#eddada] bg-white px-4 py-2 text-xs font-semibold text-[#5c4b4b] transition-colors hover:border-[#e23744]/45 hover:bg-[#fff7f7] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] disabled:cursor-wait disabled:opacity-60"
        >
          <RefreshIcon className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          {loading ? "Refreshing…" : "Refresh status"}
        </button>
      </div>

      {loading && !order ? (
        <p
          role="status"
          className="mt-3 flex items-center gap-2 text-[13px] font-medium text-[#7d6a6a]"
        >
          <Spinner className="h-[18px] w-[18px] text-[#e23744]" />
          Fetching live status from the kitchen…
        </p>
      ) : null}

      {error ? (
        <div
          role="alert"
          className="mt-3 flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-[13px] text-rose-800"
        >
          <span className="flex min-w-0 items-start gap-2">
            <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <span className="min-w-0 break-words">{error}</span>
          </span>
          <button
            type="button"
            onClick={() => setReloadKey((key) => key + 1)}
            className="inline-flex min-h-9 shrink-0 items-center rounded-full border border-rose-200 bg-white px-3.5 py-1.5 text-xs font-semibold text-rose-700 transition-colors hover:bg-rose-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
          >
            Retry
          </button>
        </div>
      ) : null}

      {order ? (
        <div className={`mt-4 space-y-4 ${loading ? "opacity-70" : "opacity-100"}`}>
          <p className="text-[13px] font-medium text-[#5c4b4b]">
            {statusHint(order.status) || statusLabel(order.status)}
            {loading ? (
              <span className="ml-2 text-xs font-normal text-[#a39292]">
                Updating…
              </span>
            ) : null}
          </p>
          {trackedActive && streamState === "ended" ? (
            <p className="text-xs leading-relaxed text-[#918080]">
              Live updates paused. Use Refresh status to reconnect for the latest
              snapshot.
            </p>
          ) : null}

          <div className="rounded-2xl border border-[#f1e1e1] bg-white px-4 py-4">
            <OrderTimeline order={order} />
          </div>

          <dl className="grid grid-cols-2 gap-3 text-[13px] sm:grid-cols-4">
            <div className="rounded-xl border border-[#f1e1e1] bg-white px-3.5 py-3">
              <dt className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                Total
              </dt>
              <dd className="mt-1 font-display text-lg font-extrabold tabular-nums text-[#1c1c1c]">
                {formatRupees(order.pricing.total)}
              </dd>
            </div>
            <div className="rounded-xl border border-[#f1e1e1] bg-white px-3.5 py-3">
              <dt className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                Remaining ETA
              </dt>
              <dd className="mt-1 font-semibold text-[#2d2424]">
                {remainingEta ?? (terminal ? "—" : "Not available")}
              </dd>
            </div>
            <div className="rounded-xl border border-[#f1e1e1] bg-white px-3.5 py-3">
              <dt className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                Placed
              </dt>
              <dd className="mt-1 font-semibold text-[#2d2424]">
                {formatDateTime(order.placed_at)}
              </dd>
            </div>
            <div className="rounded-xl border border-[#f1e1e1] bg-white px-3.5 py-3">
              <dt className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                Estimated delivery
              </dt>
              <dd className="mt-1 font-semibold text-[#2d2424]">
                {formatDateTime(order.estimated_delivery_at)}
              </dd>
            </div>
          </dl>

          <section aria-label="Items in this order">
            <p className="mb-2 text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
              Items
            </p>
            <div className="rounded-2xl border border-[#f1e1e1] bg-white px-4 py-3.5">
              <OrderItems items={order.items} />
            </div>
          </section>

          {order.history.length > 0 ? (
            <section aria-label="Order status history">
              <p className="mb-2 text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                Status history
              </p>
              <ol className="space-y-2 rounded-2xl border border-[#f1e1e1] bg-white px-4 py-3.5 text-[13px]">
                {order.history.map((entry, index) => (
                  <li
                    key={`${entry.status}-${index}`}
                    className="flex items-center justify-between gap-3 text-[#5c4b4b]"
                  >
                    <span className="flex items-center gap-2 font-semibold">
                      <span
                        aria-hidden="true"
                        className={`h-2 w-2 rounded-full ${
                          entry.status.trim().toUpperCase() === "CANCELLED"
                            ? "bg-rose-500"
                            : "bg-emerald-500"
                        }`}
                      />
                      {statusLabel(entry.status)}
                    </span>
                    <span className="shrink-0 tabular-nums text-[#918080]">
                      {formatDateTime(entry.at)}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          ) : null}

          {order.can_cancel ? (
            <p className="text-xs leading-relaxed text-[#7d6a6a]">
              This order can still be cancelled — use the Cancel order button above. Once it
              goes out for delivery, cancellation is no longer possible.
            </p>
          ) : !terminal ? (
            <p className="text-xs leading-relaxed text-[#7d6a6a]">
              This order is already out for delivery, so it can no longer be cancelled.
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export default function OrdersPage() {
  const {
    ordersVersion,
    bumpOrdersVersion,
    handleUnauthorized,
    refreshCart,
    openGenie,
  } = useApp();
  const idPrefix = useId();

  const [orders, setOrders] = useState<OrderView[]>([]);
  const [requestMeta, setRequestMeta] = useState<{
    key: string;
    error: string | null;
  } | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [filter, setFilter] = useState<OrderFilter>("all");
  const [trackedId, setTrackedId] = useState<string | null>(null);
  const [trackRefreshKey, setTrackRefreshKey] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);

  const requestKey = `${ordersVersion}|${reloadKey}`;
  const loading = requestMeta === null || requestMeta.key !== requestKey;
  const error =
    requestMeta !== null && requestMeta.key === requestKey ? requestMeta.error : null;

  useEffect(() => {
    const controller = new AbortController();
    fetchOrders(controller.signal)
      .then((list) => {
        if (controller.signal.aborted) return;
        setOrders(list);
        setRequestMeta({ key: requestKey, error: null });
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return;
        }
        setRequestMeta({ key: requestKey, error: getErrorMessage(err) });
      });
    return () => controller.abort();
  }, [requestKey, handleUnauthorized]);

  const hasActive = useMemo(() => orders.some(isActiveOrder), [orders]);

  // Background poll while any order is still in progress.
  useEffect(() => {
    if (!hasActive) return;
    const timer = window.setInterval(() => {
      fetchOrders()
        .then((list) => setOrders(list))
        .catch((err: unknown) => {
          if (isUnauthorizedError(err)) handleUnauthorized();
        });
    }, 15000);
    return () => window.clearInterval(timer);
  }, [hasActive, handleUnauthorized]);

  const handleTrackedUpdate = useCallback((next: OrderView) => {
    setOrders((prev) =>
      prev.map((order) => (order.order_id === next.order_id ? next : order)),
    );
  }, []);

  const counts = useMemo(() => {
    const result: Record<OrderFilter, number> = {
      all: orders.length,
      active: 0,
      delivered: 0,
      cancelled: 0,
    };
    for (const order of orders) {
      if (isCancelledStatus(order.status)) result.cancelled += 1;
      else if (isDeliveredStatus(order.status)) result.delivered += 1;
      else result.active += 1;
    }
    return result;
  }, [orders]);

  const filteredOrders = useMemo(() => {
    return orders.filter((order) => {
      switch (filter) {
        case "active":
          return isActiveOrder(order);
        case "delivered":
          return isDeliveredStatus(order.status);
        case "cancelled":
          return isCancelledStatus(order.status);
        default:
          return true;
      }
    });
  }, [orders, filter]);

  function handleRefresh() {
    setNotice(null);
    setReloadKey((key) => key + 1);
    setTrackRefreshKey((key) => key + 1);
  }

  function toggleTrack(orderId: string) {
    setNotice(null);
    setTrackedId((current) => (current === orderId ? null : orderId));
  }

  function handleCancelled(orderId: string, result: CancelOrderResponse) {
    setOrders((prev) =>
      prev.map((order) =>
        order.order_id === orderId
          ? {
              ...order,
              status: result.status,
              can_cancel: false,
              cancelled_at: result.cancelled_at ?? order.cancelled_at,
              cancellation_reason: result.reason ?? order.cancellation_reason,
            }
          : order,
      ),
    );
    setNotice(
      result.status.trim().toUpperCase() === "CANCELLED"
        ? `Order ${orderId} was cancelled.`
        : `Order ${orderId} is now ${statusLabel(result.status)}.`,
    );
    setTrackRefreshKey((key) => key + 1);
    bumpOrdersVersion();
    void refreshCart();
  }

  return (
    <div className="cg-container py-4 sm:py-7">
      <section className="cg-hero-grid relative overflow-hidden rounded-[26px] border border-[#f7dede] bg-[#fff1ee] px-5 py-6 sm:rounded-[32px] sm:px-8 sm:py-8">
        <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-4">
          <div>
            <p className="cg-eyebrow flex items-center gap-2">
              <span aria-hidden="true" className="h-[3px] w-5 rounded-full bg-[#e23744]" />
              Orders
            </p>
            <h1 className="mt-2 font-display text-[34px] font-extrabold leading-[1.08] tracking-tight text-[#1c1c1c] sm:text-[44px]">
              Your orders
            </h1>
            <p className="mt-2.5 max-w-2xl text-[15px] leading-relaxed text-[#6e5b5b] sm:text-base">
              Follow each order from the kitchen to your door. Open an order&apos;s tracker
              for live status updates pushed as the kitchen progresses, or cancel while
              it&apos;s still early.
            </p>
          </div>
          <button
            type="button"
            onClick={handleRefresh}
            disabled={loading}
            className="cg-btn-secondary min-h-12 shrink-0 px-6 text-base"
          >
            <RefreshIcon className={`h-[18px] w-[18px] ${loading ? "animate-spin" : ""}`} />
            {loading && orders.length > 0 ? "Refreshing…" : "Refresh orders"}
          </button>
        </div>
      </section>

      {notice ? (
        <div
          role="status"
          className="mt-5 flex items-start gap-2.5 rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3.5 text-[15px] font-medium text-emerald-800"
        >
          <CheckCircleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
          <span className="min-w-0 break-words">{notice}</span>
        </div>
      ) : null}

      <div className="mt-6 rounded-2xl border border-[#f1e1e1] bg-white p-2.5 shadow-[0_18px_40px_-34px_rgba(128,24,36,0.5)]">
        <div
          className="no-scrollbar flex gap-2 overflow-x-auto pb-0.5"
          role="group"
          aria-label="Filter orders by status"
        >
          {FILTERS.map((item) => {
            const active = filter === item.value;
            return (
              <button
                key={item.value}
                type="button"
                aria-pressed={active}
                onClick={() => setFilter(item.value)}
                className={`cg-chip shrink-0 ${
                  active ? "cg-chip-active" : ""
                }`}
              >
                {item.label}
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-bold tabular-nums ${
                    active ? "bg-white/15 text-white" : "bg-[#fbf0f0] text-[#7d6a6a]"
                  }`}
                >
                  {counts[item.value]}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="mt-6">
        {error ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-4 text-[15px] text-rose-800"
          >
            <span className="flex min-w-0 items-start gap-2">
              <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
              <span className="min-w-0 break-words">{error}</span>
            </span>
            <button
              type="button"
              onClick={() => setReloadKey((key) => key + 1)}
              className="inline-flex min-h-9 shrink-0 items-center rounded-full border border-rose-200 bg-white px-4 py-2 text-[13px] font-semibold text-rose-700 transition-colors hover:bg-rose-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
            >
              Try again
            </button>
          </div>
        ) : null}

        {loading && orders.length === 0 ? (
          <OrdersSkeleton />
        ) : orders.length === 0 ? (
          <div className="cg-card flex flex-col items-center px-5 py-12 text-center">
            <span className="flex h-[72px] w-[72px] items-center justify-center rounded-3xl bg-[#fff0f1] text-[#e23744]">
              <ReceiptIcon className="h-9 w-9" />
            </span>
            <h2 className="mt-4 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c] sm:text-[28px]">
              No orders yet
            </h2>
            <p className="mt-2 max-w-md text-[15px] leading-relaxed text-[#7d6a6a]">
              When you place an order from checkout or confirm a Genie preview, it will show
              up here so you can track it and cancel if plans change.
            </p>
            <div className="mt-6 flex flex-wrap justify-center gap-3">
              <Link href="/" className="cg-btn-primary min-h-12 px-6 text-base">
                Browse restaurants
              </Link>
              <button
                type="button"
                onClick={() => openGenie("Find me something good to order that fits my profile")}
                className="cg-btn-secondary min-h-12 px-6 text-base"
              >
                <SparklesIcon className="h-5 w-5 text-[#e23744]" />
                Ask the Genie
              </button>
            </div>
          </div>
        ) : filteredOrders.length === 0 ? (
          <div className="flex flex-col items-center rounded-3xl border border-dashed border-[#e6d2d2] bg-white px-5 py-12 text-center">
            <h2 className="font-display text-2xl font-extrabold text-[#1c1c1c]">
              No {filter === "active" ? "active" : filter} orders
            </h2>
            <p className="mt-2 max-w-sm text-[15px] leading-relaxed text-[#7d6a6a]">
              Nothing matches this filter right now. Switch back to all orders to see your
              full history.
            </p>
            <button
              type="button"
              onClick={() => setFilter("all")}
              className="cg-btn-secondary mt-5"
            >
              Show all orders
            </button>
          </div>
        ) : (
          <ul className="space-y-4">
            {filteredOrders.map((order, index) => {
              const active = isActiveOrder(order);
              const isTracked = trackedId === order.order_id;
              const panelId = `${idPrefix}-track-${index}`;
              const remainingEta =
                order.remaining_eta_minutes !== null
                  ? formatEta(order.remaining_eta_minutes)
                  : null;
              const itemCount = order.items.reduce((sum, item) => sum + item.quantity, 0);
              return (
                <li key={order.order_id}>
                  <article className="cg-card overflow-hidden transition-shadow duration-300 hover:shadow-[0_26px_52px_-34px_rgba(128,24,36,0.55)]">
                    <div className="p-4 sm:p-6">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="flex min-w-0 items-start gap-3.5">
                          <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
                            <StoreIcon className="h-6 w-6" />
                          </span>
                          <div className="min-w-0">
                            <h3 className="break-words font-display text-lg font-extrabold leading-snug tracking-tight text-[#1c1c1c] sm:text-xl">
                              {order.restaurant?.name ?? "Restaurant"}
                            </h3>
                            {order.restaurant ? (
                              <p className="text-[13px] text-[#7d6a6a]">
                                {[order.restaurant.cuisine, order.restaurant.city]
                                  .filter(Boolean)
                                  .join(" · ")}
                              </p>
                            ) : null}
                            <p className="mt-1 break-all font-mono text-xs text-[#a39292]">
                              Order {order.order_id}
                            </p>
                          </div>
                        </div>
                        <OrderStatusBadge status={order.status} />
                      </div>

                      <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-[13px] text-[#6e5b5b]">
                        <span className="font-display text-xl font-extrabold tabular-nums text-[#1c1c1c]">
                          {formatRupees(order.pricing.total)}
                        </span>
                        <span>
                          {itemCount} {itemCount === 1 ? "item" : "items"}
                        </span>
                        {order.placed_at ? (
                          <span>Placed {formatDateTime(order.placed_at)}</span>
                        ) : null}
                      </div>

                      {active && (remainingEta || order.estimated_delivery_at) ? (
                        <p className="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[13px] text-[#6e5b5b]">
                          <ClockIcon className="h-4 w-4 text-[#e23744]" />
                          {remainingEta ? (
                            <span className="font-semibold text-[#2d2424]">
                              {remainingEta} remaining
                            </span>
                          ) : (
                            <span>Arrival estimate unavailable</span>
                          )}
                          {order.estimated_delivery_at ? (
                            <span className="text-[#918080]">
                              · by {formatDateTime(order.estimated_delivery_at)}
                            </span>
                          ) : null}
                        </p>
                      ) : null}

                      {isCancelledStatus(order.status) && order.cancellation_reason ? (
                        <p className="mt-2 break-words text-[13px] text-rose-700">
                          Reason: {order.cancellation_reason}
                        </p>
                      ) : null}

                      <div className="mt-4 flex flex-wrap items-start gap-2.5">
                        <button
                          type="button"
                          onClick={() => toggleTrack(order.order_id)}
                          aria-expanded={isTracked}
                          aria-controls={panelId}
                          className={`inline-flex min-h-10 items-center gap-1.5 rounded-full border px-4 py-2.5 text-[13px] font-semibold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 ${
                            isTracked
                              ? "border-[#1c1c1c] bg-[#1c1c1c] text-white"
                              : "border-[#e6d2d2] bg-white text-[#2d2424] hover:border-[#e23744]/45 hover:bg-[#fff7f7]"
                          }`}
                        >
                          {isTracked ? "Hide tracking" : "Track order"}
                          <ChevronDownIcon
                            className={`h-4 w-4 transition-transform ${
                              isTracked ? "rotate-180" : ""
                            }`}
                          />
                        </button>
                        {order.can_cancel ? (
                          <CancelOrderControl
                            orderId={order.order_id}
                            onCancelled={(result) =>
                              handleCancelled(order.order_id, result)
                            }
                            onUnauthorized={handleUnauthorized}
                          />
                        ) : null}
                        {order.restaurant ? (
                          <Link
                            href={`/restaurant/${order.restaurant.id}`}
                            className="cg-btn-ghost"
                          >
                            View menu
                            <ArrowRightIcon className="h-4 w-4" />
                          </Link>
                        ) : null}
                      </div>
                    </div>

                    {isTracked ? (
                      <div
                        id={panelId}
                        className="border-t border-[#f1e1e1] bg-[#fff8f8] px-4 py-5 sm:px-6"
                      >
                        <TrackPanel
                          orderId={order.order_id}
                          refreshNonce={trackRefreshKey}
                          onUnauthorized={handleUnauthorized}
                          onStatusUpdate={handleTrackedUpdate}
                        />
                      </div>
                    ) : null}
                  </article>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <p className="mt-6 flex items-start gap-2.5 rounded-2xl border border-[#f1e1e1] bg-white px-5 py-4 text-[13px] leading-relaxed text-[#7d6a6a]">
        <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0 text-amber-600" />
        <span>
          Order progress is simulated from real lifecycle timestamps at the configured
          milestones. Allergen info is dataset-declared only — dishes with none are unknown,
          not allergen-free; confirm with the restaurant.
        </span>
      </p>
    </div>
  );
}
