"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import {
  fetchOrder,
  getErrorMessage,
  isAbort,
  isUnauthorizedError,
  streamChat,
  streamOrder,
} from "@/lib/api";
import {
  formatAllergens,
  formatEta,
  formatRupees,
  getDishSafety,
  locationLabel,
  statusLabel,
} from "@/lib/format";
import type {
  CartView,
  DishView,
  MenuData,
  OrderView,
  PreviewView,
  RecommendedDishesData,
  RestaurantListData,
  ToolTraceEvent,
  UiEvent,
} from "@/lib/types";
import { useApp } from "./AppProvider";
import CancelOrderControl from "./CancelOrderControl";
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  CartIcon,
  CheckCircleIcon,
  CheckIcon,
  ChevronDownIcon,
  ClockIcon,
  InfoIcon,
  MapPinIcon,
  ReceiptIcon,
  SearchIcon,
  SendIcon,
  ShieldIcon,
  SparklesIcon,
  StoreIcon,
  UtensilsIcon,
  XIcon,
} from "./Icons";
import { OrderItems, OrderStatusBadge, OrderTimeline } from "./OrderParts";
import {
  BudgetMeter,
  GenieAvatar,
  RatingBadge,
  SpiceMeter,
  Spinner,
  VegBadge,
  VegMark,
} from "./ui";

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  events?: UiEvent[];
  tools?: ToolTraceEvent[];
  streaming?: boolean;
  failed?: boolean;
}

interface SendOptions {
  highValueTotal?: number;
  highValueThreshold?: number;
}

type SendMessage = (raw: string, options?: SendOptions) => Promise<boolean>;
type PreviewConfirm = (preview: PreviewView) => Promise<boolean>;

function activityLabel(event: UiEvent): { label: string; icon: ReactNode } {
  switch (event.type) {
    case "restaurant_list":
      return { label: "Restaurant search", icon: <SearchIcon className="h-3 w-3" /> };
    case "menu":
      return { label: "Menu lookup", icon: <UtensilsIcon className="h-3 w-3" /> };
    case "cart":
      return { label: "Cart", icon: <CartIcon className="h-3 w-3" /> };
    case "preview":
      return { label: "Order preview", icon: <ReceiptIcon className="h-3 w-3" /> };
    case "order":
      return { label: "Order", icon: <CheckCircleIcon className="h-3 w-3" /> };
    case "error":
      return { label: "Notice", icon: <AlertTriangleIcon className="h-3 w-3" /> };
    case "info":
      return { label: "Info", icon: <InfoIcon className="h-3 w-3" /> };
    case "recommended_dishes":
      return { label: "Recommended dishes", icon: <SparklesIcon className="h-3 w-3" /> };
    default:
      return { label: "Update", icon: <InfoIcon className="h-3 w-3" /> };
  }
}

/**
 * Floating Genie assistant. Uses the real `/api/chat` endpoint and renders only
 * events returned by the server; order placement is always confirmed by the user.
 */
export default function GeniePanel() {
  const {
    profile,
    selectedCity,
    cart,
    genieOpen,
    genieSeed,
    openGenie,
    closeGenie,
    openCart,
    refreshCart,
    bumpOrdersVersion,
    handleUnauthorized,
  } = useApp();
  const pathname = usePathname();
  const inputId = useId();
  const firstName = profile?.name.trim().split(/\s+/)[0] || "there";
  const cityForSearch = (selectedCity || profile?.city || "Pune").trim() || "Pune";

  const [messages, setMessages] = useState<ChatMessage[]>(() => [
    {
      id: "welcome",
      role: "assistant",
      text: `Hi ${firstName}! I'm your CraveGenie. Tell me what you're craving — a dish, cuisine, budget, or city — and I'll search real menus against your diet, allergens and budget. Ordering happens only after you explicitly confirm.`,
    },
  ]);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const [highValueSecond, setHighValueSecond] = useState<{
    total: number;
    threshold: number;
  } | null>(null);

  const messageIdRef = useRef(0);
  const sessionIdRef = useRef<string | null>(null);
  const pendingRef = useRef(false);
  const handledSeedRef = useRef<number | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const chatAbortRef = useRef<AbortController | null>(null);
  const orderStreamsRef = useRef<Map<string, AbortController>>(new Map());
  const [liveOrders, setLiveOrders] = useState<Record<string, OrderView>>({});

  const nextMessageId = useCallback(() => {
    messageIdRef.current += 1;
    return `genie-msg-${messageIdRef.current}`;
  }, []);

  // Subscribe to the order SSE stream so the chat order card updates live (G3).
  const trackOrderInChat = useCallback((initial: OrderView) => {
    const orderId = initial.order_id;
    if (!orderId) return;
    setLiveOrders((prev) => ({
      ...prev,
      [orderId]: { ...prev[orderId], ...initial },
    }));
    const status = initial.status.trim().toUpperCase();
    if (status === "DELIVERED" || status === "CANCELLED") return;
    if (orderStreamsRef.current.has(orderId)) return;

    const controller = new AbortController();
    orderStreamsRef.current.set(orderId, controller);
    const release = () => {
      if (orderStreamsRef.current.get(orderId) === controller) {
        orderStreamsRef.current.delete(orderId);
      }
    };
    void streamOrder(
      orderId,
      {
        onOrder: (next) => {
          setLiveOrders((prev) => ({ ...prev, [orderId]: next }));
        },
        onDone: release,
        onTimeout: release,
        onError: () => {
          release();
          void fetchOrder(orderId)
            .then((snapshot) => {
              if (!controller.signal.aborted) {
                setLiveOrders((prev) => ({ ...prev, [orderId]: snapshot }));
              }
            })
            .catch(() => undefined);
        },
      },
      controller.signal,
    )
      .catch(() => undefined)
      .finally(release);
  }, []);

  // Abort live streams when the panel unmounts.
  useEffect(() => {
    const streams = orderStreamsRef.current;
    return () => {
      chatAbortRef.current?.abort();
      for (const controller of streams.values()) controller.abort();
      streams.clear();
    };
  }, []);

  const sendMessage = useCallback<SendMessage>(
    async (raw, options) => {
      const text = raw.trim();
      if (!text) return false;
      if (pendingRef.current) return false;
      pendingRef.current = true;
      setPending(true);
      setInput("");
      setHighValueSecond(null);

      const userId = nextMessageId();
      const assistantId = nextMessageId();
      const tools: ToolTraceEvent[] = [];
      let streamedText = "";
      setMessages((prev) => [
        ...prev,
        { id: userId, role: "user", text },
        {
          id: assistantId,
          role: "assistant",
          text: "",
          events: [],
          tools: [],
          streaming: true,
        },
      ]);

      const patchAssistant = (updater: (message: ChatMessage) => ChatMessage) => {
        setMessages((prev) =>
          prev.map((message) => (message.id === assistantId ? updater(message) : message)),
        );
      };

      const controller = new AbortController();
      chatAbortRef.current = controller;
      let ok = false;
      try {
        const response = await streamChat(
          text,
          sessionIdRef.current,
          {
            onSession: (id) => {
              sessionIdRef.current = id;
            },
            onTool: (trace) => {
              tools.push(trace);
              patchAssistant((message) => ({ ...message, tools: [...tools] }));
            },
            onUiEvent: (event) => {
              patchAssistant((message) => ({
                ...message,
                events: [...(message.events ?? []), event],
              }));
            },
            onDelta: (chunk) => {
              streamedText += chunk;
              patchAssistant((message) => ({ ...message, text: message.text + chunk }));
            },
            onDone: () => {
              patchAssistant((message) => ({ ...message, streaming: false }));
            },
          },
          controller.signal,
        );
        if (response.session_id) sessionIdRef.current = response.session_id;
        const events = response.events;
        const finalText = response.reply || streamedText || (events.length > 0 ? "Done." : "");
        patchAssistant((message) => ({
          ...message,
          text: finalText,
          events,
          tools: tools.length > 0 ? [...tools] : message.tools,
          streaming: false,
        }));

        const hasOrder = events.some((event) => event.type === "order");
        const hasError = events.some((event) => event.type === "error");
        if (events.some((event) => event.type === "cart" || event.type === "order")) {
          void refreshCart();
        }
        if (hasOrder) {
          bumpOrdersVersion();
          for (const event of events) {
            if (event.type === "order") trackOrderInChat(event.data);
          }
        }
        if (options?.highValueTotal !== undefined && !hasOrder && !hasError) {
          setHighValueSecond({
            total: options.highValueTotal,
            threshold: options.highValueThreshold ?? 2000,
          });
        }
        ok = true;
      } catch (err) {
        if (isAbort(err) || controller.signal.aborted) {
          patchAssistant((message) => ({
            ...message,
            streaming: false,
            text: message.text || "Stopped.",
          }));
        } else if (isUnauthorizedError(err)) {
          setMessages((prev) => prev.filter((message) => message.id !== assistantId));
          handleUnauthorized();
        } else if (streamedText) {
          const interruption = "\n\n(Connection interrupted — the reply may be incomplete.)";
          patchAssistant((message) => ({
            ...message,
            streaming: false,
            text: `${message.text}${interruption}`,
          }));
        } else {
          patchAssistant((message) => ({
            ...message,
            streaming: false,
            text: getErrorMessage(err),
            failed: true,
          }));
        }
      } finally {
        if (chatAbortRef.current === controller) chatAbortRef.current = null;
        pendingRef.current = false;
        setPending(false);
      }
      return ok;
    },
    [
      bumpOrdersVersion,
      handleUnauthorized,
      nextMessageId,
      refreshCart,
      trackOrderInChat,
    ],
  );

  // Prompt requested from elsewhere (e.g. footer or home page).
  useEffect(() => {
    if (!genieSeed || handledSeedRef.current === genieSeed.id) return;
    handledSeedRef.current = genieSeed.id;
    if (genieOpen) void sendMessage(genieSeed.prompt);
  }, [genieSeed, genieOpen, sendMessage]);

  // Lock background scroll + close on Escape while the panel is open.
  useEffect(() => {
    if (!genieOpen) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") closeGenie();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [genieOpen, closeGenie]);

  useEffect(() => {
    if (!genieOpen) return;
    const node = scrollRef.current;
    if (!node) return;
    node.scrollTop = node.scrollHeight;
  }, [messages, pending, highValueSecond, genieOpen]);

  const sendPrompt = useCallback(
    (text: string) => {
      void sendMessage(text);
    },
    [sendMessage],
  );

  const handlePreviewConfirm = useCallback<PreviewConfirm>(
    async (preview) => {
      if (preview.requires_high_value_confirmation) {
        return sendMessage("yes", {
          highValueTotal: preview.pricing.total ?? 0,
          highValueThreshold: preview.high_value_threshold,
        });
      }
      return sendMessage("yes");
    },
    [sendMessage],
  );

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendMessage(input);
  }

  function focusComposer() {
    inputRef.current?.focus();
  }

  if (!profile) return null;

  const quickPrompts = [
    `Show restaurants in ${cityForSearch}`,
    "Spicy dinner under ₹400",
    "View my cart",
    "Track my order",
    "Reorder my usual",
  ];
  const activeTracked = Object.values(liveOrders)
    .filter((order) => {
      const status = order.status.trim().toUpperCase();
      return status !== "DELIVERED" && status !== "CANCELLED";
    })
    .sort((a, b) => {
      const left = a.placed_at ?? "";
      const right = b.placed_at ?? "";
      return left < right ? -1 : left > right ? 1 : 0;
    });
  const latestTracked = activeTracked.length > 0 ? activeTracked[activeTracked.length - 1] : null;
  const hasCartBar = (cart?.item_count ?? 0) > 0 && pathname !== "/checkout";
  const fabBottom = hasCartBar
    ? "bottom-[calc(152px+env(safe-area-inset-bottom))] lg:bottom-6"
    : "bottom-[calc(88px+env(safe-area-inset-bottom))] lg:bottom-6";

  if (!genieOpen) {
    return (
      <button
        type="button"
        onClick={() => openGenie()}
        aria-label="Ask the Genie"
        aria-haspopup="dialog"
        aria-expanded={false}
        className={`cg-genie-fab fixed right-4 z-40 inline-flex items-center gap-3 rounded-full border border-white/25 bg-[#e23744] py-2 pl-2 pr-5 text-white shadow-[0_22px_42px_-16px_rgba(226,55,68,0.85)] transition-all hover:-translate-y-0.5 hover:bg-[#c2232f] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#1c1c1c] focus-visible:ring-offset-2 sm:right-6 ${fabBottom}`}
      >
        <span className="flex h-11 w-11 items-center justify-center rounded-full bg-white/20">
          <SparklesIcon className="h-[22px] w-[22px]" />
        </span>
        <span className="whitespace-nowrap text-base font-extrabold tracking-tight">
          Ask the Genie
        </span>
      </button>
    );
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="CraveGenie assistant"
      className="animate-cg-slide-up fixed inset-0 z-[60] flex flex-col overflow-hidden bg-[#fff8f8] lg:inset-auto lg:bottom-6 lg:right-6 lg:h-[min(720px,calc(100vh-3rem))] lg:w-[430px] lg:max-w-[calc(100vw-3rem)] lg:rounded-[2rem] lg:border lg:border-[#f1e1e1] lg:shadow-[0_40px_90px_-35px_rgba(110,22,32,0.7)]"
    >
      <header className="flex items-center justify-between gap-3 border-b border-[#f1e1e1] bg-white px-4 py-4 lg:px-5">
        <div className="flex min-w-0 items-center gap-3">
          <GenieAvatar className="h-11 w-11" />
          <div className="min-w-0">
            <h2 className="flex items-center gap-2 font-display text-[17px] font-extrabold leading-tight tracking-tight text-[#1c1c1c]">
              CraveGenie Assistant
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                  pending
                    ? "bg-amber-50 text-amber-800"
                    : "bg-emerald-50 text-emerald-800"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`h-2 w-2 rounded-full ${
                    pending ? "animate-pulse bg-amber-500" : "bg-emerald-500"
                  }`}
                />
                {pending ? "Thinking" : "Ready"}
              </span>
            </h2>
            <p className="truncate text-[13px] text-[#7d6a6a]">
              Real menus · {cityForSearch}
              {profile.budget !== null ? ` · ${formatRupees(profile.budget)} cap` : ""}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={closeGenie}
          aria-label="Close Genie"
          className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-[#eddada] bg-white text-[#5c4b4b] transition-colors hover:bg-[#fff1f1] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
        >
          <XIcon className="h-[22px] w-[22px]" />
        </button>
      </header>

      <div
        ref={scrollRef}
        role="log"
        aria-label="Conversation with the Genie"
        aria-live="polite"
        className="cg-scroll flex-1 space-y-4 overflow-y-auto px-4 py-4 lg:px-5"
      >
        {messages.map((message) => (
          <MessageItem
            key={message.id}
            message={message}
            busy={pending}
            onSend={sendPrompt}
            onShowCart={openCart}
            onClose={closeGenie}
            onPreviewConfirm={handlePreviewConfirm}
            onEdit={focusComposer}
            onOrdersChanged={bumpOrdersVersion}
            onUnauthorized={handleUnauthorized}
            liveOrders={liveOrders}
          />
        ))}

        {messages.length === 1 && !pending ? (
          <div className="pl-11">
            <p className="text-xs font-bold uppercase tracking-[0.14em] text-[#a39292]">
              Try asking
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              {quickPrompts.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => sendPrompt(prompt)}
                  disabled={pending}
                  className="cg-chip px-3.5 py-2 text-[13px]"
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : null}
      </div>

      {latestTracked ? (
        <div
          aria-live="polite"
          className="flex items-center gap-2 border-t border-[#f1e1e1] bg-[#fff4f4] px-4 py-2.5 text-xs lg:px-5"
        >
          <span className="relative flex h-2 w-2 shrink-0" aria-hidden="true">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#e23744] opacity-60" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-[#e23744]" />
          </span>
          <span className="min-w-0 flex-1 truncate font-semibold text-[#2d2424]">
            Live · {latestTracked.order_id} · {statusLabel(latestTracked.status)}
            {latestTracked.remaining_eta_minutes !== null
              ? ` · ${formatEta(latestTracked.remaining_eta_minutes)}`
              : ""}
          </span>
          <span className="shrink-0 font-medium text-[#918080]">pushed to chat</span>
        </div>
      ) : null}

      {highValueSecond ? (
        <div
          role="group"
          aria-label="Second confirmation for high-value order"
          className="border-t border-amber-300 bg-amber-50 px-4 py-3.5 lg:px-5"
        >
          <p className="flex items-start gap-2 text-[13px] font-semibold leading-relaxed text-amber-950">
            <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
            <span>
              This order is {formatRupees(highValueSecond.total)}, above{" "}
              {formatRupees(highValueSecond.threshold)}. The server needs one more explicit
              confirmation before placing it.
            </span>
          </p>
          <div className="mt-3 flex flex-wrap gap-2.5">
            <button
              type="button"
              disabled={pending}
              onClick={() => {
                setHighValueSecond(null);
                void sendMessage("yes, confirm high value order");
              }}
              className="cg-btn-primary px-4 py-2.5 text-[13px]"
            >
              Yes, confirm high-value order
            </button>
            <button
              type="button"
              disabled={pending}
              onClick={() => {
                setHighValueSecond(null);
                void sendMessage("no");
              }}
              className="cg-btn-secondary px-4 py-2.5 text-[13px]"
            >
              No, cancel
            </button>
          </div>
        </div>
      ) : null}

      <form onSubmit={handleSubmit} className="border-t border-[#f1e1e1] bg-white p-3.5 lg:px-4">
        <div className="flex items-center gap-2.5">
          <label htmlFor={inputId} className="sr-only">
            Message the Genie
          </label>
          <input
            ref={inputRef}
            id={inputId}
            type="text"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder="Ask for a dish, cuisine or budget…"
            autoComplete="off"
            maxLength={1000}
            disabled={pending}
            className="min-w-0 flex-1 rounded-full border border-[#eddada] bg-white px-4 py-3 text-base text-[#1c1c1c] placeholder:text-[#b3a2a2] transition-colors focus:border-[#e23744] focus:outline-none focus:ring-4 focus:ring-[#e23744]/10 disabled:cursor-not-allowed disabled:bg-[#fff4f4]"
          />
          <button
            type="submit"
            disabled={pending || !input.trim()}
            aria-label={pending ? "Sending message" : "Send message"}
            className="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-[#e23744] text-white shadow-[0_10px_20px_-10px_rgba(226,55,68,0.9)] transition-colors hover:bg-[#c2232f] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {pending ? (
              <Spinner className="h-[18px] w-[18px]" />
            ) : (
              <SendIcon className="h-[18px] w-[18px]" />
            )}
          </button>
        </div>
        <p className="mt-2 flex items-start gap-1.5 text-xs leading-relaxed text-[#918080]">
          <ShieldIcon className="mt-px h-4 w-4 shrink-0 text-emerald-600" />
          <span>
            Diet, allergen and budget checks run server-side. Orders are placed only after
            your explicit confirmation — above ₹2,000 asks again.
          </span>
        </p>
      </form>
    </div>
  );
}

function MessageItem({
  message,
  busy,
  onSend,
  onShowCart,
  onClose,
  onPreviewConfirm,
  onEdit,
  onOrdersChanged,
  onUnauthorized,
  liveOrders,
}: {
  message: ChatMessage;
  busy: boolean;
  onSend: (text: string) => void;
  onShowCart: () => void;
  onClose: () => void;
  onPreviewConfirm: PreviewConfirm;
  onEdit: () => void;
  onOrdersChanged: () => void;
  onUnauthorized: () => void;
  liveOrders: Record<string, OrderView>;
}) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[86%] rounded-2xl rounded-br-md bg-[#1c1c1c] px-4 py-3 text-[15px] leading-relaxed text-white shadow-sm">
          <p className="whitespace-pre-line break-words">{message.text}</p>
        </div>
      </div>
    );
  }

  const streaming = Boolean(message.streaming);
  const hasText = message.text.trim().length > 0;
  const activity =
    message.events && message.events.length > 0
      ? Array.from(
          new Map(
            message.events.map((event) => {
              const info = activityLabel(event);
              return [info.label, info] as const;
            }),
          ).values(),
        )
      : [];

  return (
    <div className="flex items-start gap-2.5">
      <GenieAvatar className="mt-0.5 h-9 w-9" />
      <div className="min-w-0 flex-1">
        <div
          className={`max-w-[94%] rounded-2xl rounded-tl-md border px-4 py-3 text-[15px] leading-relaxed shadow-sm ${
            message.failed
              ? "border-rose-200 bg-rose-50 text-rose-800"
              : "border-[#f1e1e1] bg-white text-[#2d2424]"
          }`}
          aria-busy={streaming || undefined}
        >
          {message.failed ? (
            <span className="mb-1 flex items-center gap-1.5 text-[13px] font-bold text-rose-700">
              <AlertTriangleIcon className="h-4 w-4" />
              Request failed
            </span>
          ) : null}
          {hasText ? (
            <p className="whitespace-pre-line break-words">
              {message.text}
              {streaming ? (
                <span
                  aria-hidden="true"
                  className="ml-0.5 inline-block h-4 w-1.5 translate-y-0.5 animate-pulse rounded-full bg-[#e23744]"
                />
              ) : null}
            </p>
          ) : streaming ? (
            <p
              role="status"
              className="flex items-center gap-2 text-[13px] font-medium text-[#7d6a6a]"
            >
              <span className="flex items-center gap-1" aria-hidden="true">
                <span className="cg-dot h-1.5 w-1.5 rounded-full bg-[#e23744]" />
                <span className="cg-dot h-1.5 w-1.5 rounded-full bg-[#e23744]" />
                <span className="cg-dot h-1.5 w-1.5 rounded-full bg-[#e23744]" />
              </span>
              Checking real menus…
            </p>
          ) : null}
        </div>

        {message.tools && message.tools.length > 0 ? (
          <ToolTraceList tools={message.tools} live={streaming} />
        ) : null}

        {message.events && message.events.length > 0 ? (
          <div className="mt-2.5 space-y-2.5">
            {activity.length > 0 ? (
              <div
                className="flex flex-wrap items-center gap-1.5"
                aria-label="Tool activity from this reply"
              >
                <span className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                  Activity
                </span>
                {activity.map((item) => (
                  <span
                    key={item.label}
                    className="inline-flex items-center gap-1 rounded-full border border-[#f1e1e1] bg-white px-2.5 py-1 text-[11px] font-semibold text-[#5c4b4b]"
                  >
                    {item.icon}
                    {item.label}
                  </span>
                ))}
              </div>
            ) : null}
            {message.events.map((event, index) => (
              <EventCard
                key={`${message.id}-event-${index}`}
                event={event}
                busy={busy}
                onSend={onSend}
                onShowCart={onShowCart}
                onClose={onClose}
                onPreviewConfirm={onPreviewConfirm}
                onEdit={onEdit}
                onOrdersChanged={onOrdersChanged}
                onUnauthorized={onUnauthorized}
                liveOrders={liveOrders}
              />
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function ToolTraceList({ tools, live }: { tools: ToolTraceEvent[]; live: boolean }) {
  const [override, setOverride] = useState<boolean | null>(null);
  const open = override ?? live;
  const failed = tools.filter((tool) => !tool.ok).length;

  return (
    <div className="mt-2 max-w-[94%] rounded-xl border border-[#f1e1e1] bg-[#fff8f8]">
      <button
        type="button"
        onClick={() => setOverride(!open)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 rounded-xl px-3 py-2 text-left transition-colors hover:bg-[#fff1f1] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
      >
        <span className="flex min-w-0 flex-wrap items-center gap-1.5 text-xs font-semibold text-[#5c4b4b]">
          <SparklesIcon className="h-4 w-4 shrink-0 text-[#e23744]" />
          <span>
            {tools.length} tool {tools.length === 1 ? "call" : "calls"}
          </span>
          {live ? (
            <span className="text-[11px] font-bold uppercase tracking-wide text-[#c2232f]">
              running…
            </span>
          ) : null}
          {failed > 0 ? (
            <span className="text-[11px] font-semibold text-rose-700">
              {failed} failed
            </span>
          ) : null}
        </span>
        <ChevronDownIcon
          className={`h-4 w-4 shrink-0 text-[#918080] transition-transform ${
            open ? "rotate-180" : ""
          }`}
        />
      </button>
      {open ? (
        <ol className="space-y-1.5 border-t border-[#f1e1e1] px-3 py-2.5">
          {tools.map((tool, index) => (
            <li
              key={`${tool.tool}-${index}`}
              className="rounded-lg border border-[#f1e1e1] bg-white px-3 py-2 text-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-1">
                <span className="flex items-center gap-1.5 font-mono text-[11.5px] font-semibold text-[#2d2424]">
                  <span
                    aria-hidden="true"
                    className={`inline-block h-1.5 w-1.5 rounded-full ${
                      tool.ok ? "bg-emerald-500" : "bg-rose-500"
                    }`}
                  />
                  {tool.tool}
                </span>
                <span className="text-[11px] tabular-nums text-[#918080]">
                  {tool.duration_ms} ms
                </span>
              </div>
              {Object.keys(tool.arguments).length > 0 ? (
                <p className="mt-0.5 break-all font-mono text-[11px] text-[#7d6a6a]">
                  {JSON.stringify(tool.arguments)}
                </p>
              ) : null}
              {tool.ok ? (
                tool.summary ? (
                  <p className="mt-0.5 break-words text-xs text-[#453535]">
                    {tool.summary}
                  </p>
                ) : null
              ) : (
                <p className="mt-0.5 break-words text-xs font-semibold text-rose-700">
                  {tool.error?.code ?? "ERROR"}:{" "}
                  {tool.error?.message ?? tool.summary ?? "Tool call failed"}
                </p>
              )}
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}

function EventCard({
  event,
  busy,
  onSend,
  onShowCart,
  onClose,
  onPreviewConfirm,
  onEdit,
  onOrdersChanged,
  onUnauthorized,
  liveOrders,
}: {
  event: UiEvent;
  busy: boolean;
  onSend: (text: string) => void;
  onShowCart: () => void;
  onClose: () => void;
  onPreviewConfirm: PreviewConfirm;
  onEdit: () => void;
  onOrdersChanged: () => void;
  onUnauthorized: () => void;
  liveOrders: Record<string, OrderView>;
}) {
  switch (event.type) {
    case "restaurant_list":
      return (
        <RestaurantListEventCard
          data={event.data}
          busy={busy}
          onSend={onSend}
          onClose={onClose}
        />
      );
    case "menu":
      return (
        <MenuEventCard
          data={event.data}
          busy={busy}
          onSend={onSend}
          onClose={onClose}
        />
      );
    case "cart":
      return (
        <CartEventCard cart={event.data} onShowCart={onShowCart} onClose={onClose} />
      );
    case "preview":
      return (
        <PreviewEventCard
          preview={event.data}
          busy={busy}
          onConfirm={onPreviewConfirm}
          onEdit={onEdit}
        />
      );
    case "order":
      return (
        <OrderEventCard
          order={event.data}
          liveOrder={liveOrders[event.data.order_id]}
          onOrdersChanged={onOrdersChanged}
          onUnauthorized={onUnauthorized}
        />
      );
    case "error":
      return (
        <EventShell
          icon={<AlertTriangleIcon className="h-3.5 w-3.5" />}
          label="Notice"
          tone="danger"
        >
          <p className="break-words text-[13px] font-semibold leading-relaxed text-rose-900">
            {event.data.message}
          </p>
          <p className="mt-0.5 break-all font-mono text-[11px] text-rose-700/80">
            {event.data.code}
          </p>
        </EventShell>
      );
    case "info":
      return (
        <EventShell
          icon={<InfoIcon className="h-3.5 w-3.5" />}
          label={event.data.title || "Update"}
        >
          <p className="break-words text-[13px] leading-relaxed text-[#453535]">
            {event.data.message}
          </p>
        </EventShell>
      );
    case "recommended_dishes":
      return (
        <RecommendedDishesEventCard
          data={event.data}
          busy={busy}
          onSend={onSend}
        />
      );
    default:
      return null;
  }
}

function EventShell({
  icon,
  label,
  tone = "default",
  children,
}: {
  icon: ReactNode;
  label: string;
  tone?: "default" | "danger" | "amber" | "emerald";
  children: ReactNode;
}) {
  const shellStyles = {
    default: "border-[#f1e1e1] bg-white",
    danger: "border-rose-200 bg-rose-50/80",
    amber: "border-amber-200 bg-amber-50/70",
    emerald: "border-emerald-200 bg-emerald-50/70",
  }[tone];
  const iconStyles = {
    default: "bg-[#fff0f1] text-[#c2232f]",
    danger: "bg-rose-100 text-rose-700",
    amber: "bg-amber-100 text-amber-800",
    emerald: "bg-emerald-100 text-emerald-700",
  }[tone];

  return (
    <section className={`rounded-2xl border p-3.5 shadow-[0_10px_24px_-22px_rgba(110,22,32,0.5)] ${shellStyles}`}>
      <div className="mb-2.5 flex items-center gap-2">
        <span
          className={`flex h-6 w-6 items-center justify-center rounded-md ${iconStyles}`}
        >
          {icon}
        </span>
        <h4 className="text-xs font-bold uppercase tracking-[0.12em] text-[#7d6a6a]">
          {label}
        </h4>
      </div>
      {children}
    </section>
  );
}

function RecommendedDishesEventCard({
  data,
  busy,
  onSend,
}: {
  data: RecommendedDishesData;
  busy: boolean;
  onSend: (text: string) => void;
}) {
  const label = data.title || "Recommended dishes";
  if (data.city_supported === false) {
    return (
      <EventShell
        icon={<MapPinIcon className="h-3.5 w-3.5" />}
        label={label}
        tone="amber"
      >
        <p className="text-[13px] font-semibold text-amber-900">
          That city isn&apos;t covered by the dataset yet, so no dishes were invented.
        </p>
        {data.supported_cities.length > 0 ? (
          <p className="mt-1 text-[13px] leading-relaxed text-amber-800">
            Supported cities: {data.supported_cities.join(", ")}
          </p>
        ) : null}
      </EventShell>
    );
  }

  if (data.results.length === 0) {
    return (
      <EventShell
        icon={<UtensilsIcon className="h-3.5 w-3.5" />}
        label={label}
        tone="amber"
      >
        <p className="text-[13px] font-semibold text-amber-900">
          {data.note || "No profile-safe dishes matched this request."}
        </p>
        <p className="mt-1 text-xs leading-relaxed text-amber-800">
          Nothing was added to your cart. Try another cuisine, budget, or city.
        </p>
      </EventShell>
    );
  }

  const total = data.total ?? data.results.length;
  const refinements = ["Something cheaper", "Show all options", "Any other restaurants?"];

  return (
    <EventShell
      icon={<SparklesIcon className="h-3.5 w-3.5" />}
      label={label}
      tone="emerald"
    >
      {data.note ? (
        <p className="mb-2 break-words text-xs leading-relaxed text-[#7d6a6a]">
          {data.note}
        </p>
      ) : null}
      <ul className="space-y-2.5">
        {data.results.map((dish) => {
          const safety = getDishSafety(dish);
          const infoUnknown =
            dish.allergen_unknown ||
            dish.allergens.length === 0 ||
            dish.allergen_info_status === "unknown";
          const eta = formatEta(dish.eta_minutes);
          const blocked = dish.safe_for_user === false || !dish.name;
          return (
            <li
              key={dish.id || `${dish.name}-${dish.restaurant_name}`}
              className="rounded-xl border border-[#f1e1e1] bg-white p-3"
            >
              <div className="flex items-start justify-between gap-2.5">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
                    <VegMark vegType={dish.veg_type} className="h-4 w-4" />
                    <p className="min-w-0 break-words text-[13px] font-bold text-[#1c1c1c]">
                      {dish.name}
                    </p>
                    {dish.jain_friendly ? (
                      <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                        Jain
                      </span>
                    ) : null}
                  </div>
                  <p className="mt-0.5 break-words text-xs text-[#7d6a6a]">
                    {dish.restaurant_name}
                    {dish.restaurant_cuisine ? ` · ${dish.restaurant_cuisine}` : ""}
                  </p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[#6e5b5b]">
                    <span className="font-bold tabular-nums text-[#1c1c1c]">
                      {formatRupees(dish.price)}
                    </span>
                    <SpiceMeter level={dish.spice_level} compact />
                    {eta ? (
                      <span className="inline-flex items-center gap-1 text-[#7d6a6a]">
                        <ClockIcon className="h-3.5 w-3.5" />
                        {eta}
                      </span>
                    ) : null}
                  </div>
                  {infoUnknown ? (
                    <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-snug text-amber-800">
                      <AlertTriangleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>No declared allergens — UNKNOWN, not allergen-free.</span>
                    </p>
                  ) : (
                    <p className="mt-1.5 text-xs leading-snug text-[#7d6a6a]">
                      Declared allergens: {formatAllergens(dish.allergens)}
                    </p>
                  )}
                  {safety.tone === "danger" ? (
                    <p className="mt-1 break-words text-xs font-semibold leading-snug text-rose-700">
                      {safety.label}: {safety.detail}
                    </p>
                  ) : null}
                </div>
                <button
                  type="button"
                  onClick={() => onSend(`add ${dish.name} to my cart`)}
                  disabled={busy || blocked}
                  title={
                    blocked
                      ? "This dish doesn't fit your profile"
                      : `Ask Genie to add ${dish.name} — you'll preview before anything is placed`
                  }
                  className="shrink-0 rounded-full bg-[#1c1c1c] px-3.5 py-2 text-xs font-bold text-white transition-colors hover:bg-[#332828] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[#f7ebeb] disabled:text-[#a39292]"
                >
                  Add
                </button>
              </div>
            </li>
          );
        })}
      </ul>
      {total > data.results.length ? (
        <p className="mt-2 text-xs leading-relaxed text-[#7d6a6a]">
          Showing {data.results.length} of {total} matching options.
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap gap-1.5">
        {refinements.map((refinement) => (
          <button
            key={refinement}
            type="button"
            onClick={() => onSend(refinement)}
            disabled={busy}
            className="rounded-full border border-[#eddada] bg-white px-2.5 py-1 text-[11px] font-semibold text-[#453535] transition-colors hover:border-[#e23744]/50 hover:bg-[#fff7f7] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] disabled:cursor-wait disabled:opacity-60"
          >
            {refinement}
          </button>
        ))}
      </div>
    </EventShell>
  );
}

function RestaurantListEventCard({
  data,
  busy,
  onSend,
  onClose,
}: {
  data: RestaurantListData;
  busy: boolean;
  onSend: (text: string) => void;
  onClose: () => void;
}) {
  if (data.city_supported === false) {
    return (
      <EventShell
        icon={<MapPinIcon className="h-3.5 w-3.5" />}
        label="Restaurant results"
        tone="amber"
      >
        <p className="text-[13px] font-semibold text-amber-900">
          That city isn&apos;t covered by the dataset yet.
        </p>
        {data.supported_cities.length > 0 ? (
          <p className="mt-1 text-[13px] leading-relaxed text-amber-800">
            Supported cities: {data.supported_cities.join(", ")}.
          </p>
        ) : null}
        <p className="mt-1 text-[13px] leading-relaxed text-amber-800">
          No restaurants were invented to fill the gap.
        </p>
      </EventShell>
    );
  }

  if (data.results.length === 0) {
    return (
      <EventShell
        icon={<StoreIcon className="h-3.5 w-3.5" />}
        label="Restaurant results"
        tone="amber"
      >
        <p className="text-[13px] leading-relaxed text-amber-900">
          No restaurants matched this search. Try another cuisine or dish, or ask the Genie
          for a safe recommendation.
        </p>
      </EventShell>
    );
  }

  const shown = data.results.slice(0, 3);
  const total = data.total ?? data.results.length;

  return (
    <EventShell
      icon={<StoreIcon className="h-3.5 w-3.5" />}
      label={`Restaurant results · ${total} matched`}
    >
      <ul className="space-y-2.5">
        {shown.map((restaurant) => {
          const eta = formatEta(restaurant.min_safe_eta_minutes);
          return (
            <li
              key={restaurant.id}
              className="rounded-xl border border-[#f1e1e1] bg-white px-3 py-2.5"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                    <p className="break-words text-[13px] font-bold text-[#1c1c1c]">
                      {restaurant.name}
                    </p>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[11px] font-bold ${
                        restaurant.is_open
                          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                          : "border-rose-200 bg-rose-50 text-rose-800"
                      }`}
                    >
                      {restaurant.is_open ? "Open" : "Closed"}
                    </span>
                  </div>
                  <p className="mt-0.5 text-xs text-[#7d6a6a]">
                    {restaurant.cuisine} · {restaurant.city}
                  </p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
                    <RatingBadge value={restaurant.rating} />
                    {restaurant.safe_dish_count !== null ? (
                      <span className="text-xs font-semibold text-emerald-700">
                        {restaurant.safe_dish_count} fit your profile
                      </span>
                    ) : null}
                    {eta ? (
                      <span className="text-xs text-[#7d6a6a]">ETA from {eta}</span>
                    ) : null}
                  </div>
                </div>
                <Link
                  href={`/restaurant/${restaurant.id}`}
                  onClick={onClose}
                  className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[#e23744]/30 bg-[#fff4f4] px-3 py-1.5 text-xs font-bold text-[#c2232f] transition-colors hover:bg-[#ffe3e5] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                >
                  Menu
                  <ArrowRightIcon className="h-3.5 w-3.5" />
                </Link>
              </div>
              <button
                type="button"
                onClick={() => onSend(`Show menu for ${restaurant.id}`)}
                disabled={busy}
                className="mt-2 inline-flex min-h-8 items-center text-xs font-bold text-[#c2232f] underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] disabled:cursor-wait disabled:opacity-60"
              >
                Ask Genie for this menu
              </button>
            </li>
          );
        })}
      </ul>
      {data.results.length > shown.length ? (
        <p className="mt-2 text-xs leading-relaxed text-[#7d6a6a]">
          Showing top {shown.length} of {data.results.length} returned results here — browse the
          full list on the Home page.
        </p>
      ) : null}
      {data.note ? (
        <p className="mt-1.5 break-words text-xs leading-relaxed text-[#7d6a6a]">
          {data.note}
        </p>
      ) : null}
    </EventShell>
  );
}

function MenuEventCard({
  data,
  busy,
  onSend,
  onClose,
}: {
  data: MenuData;
  busy: boolean;
  onSend: (text: string) => void;
  onClose: () => void;
}) {
  const restaurant = data.restaurant;
  if (!restaurant && data.dishes.length === 0) {
    return (
      <EventShell icon={<UtensilsIcon className="h-3.5 w-3.5" />} label="Menu">
        <p className="text-[13px] text-[#7d6a6a]">Menu details aren&apos;t available.</p>
      </EventShell>
    );
  }

  const closed = restaurant ? !restaurant.is_open : false;
  const addableDish = data.dishes.find((dish) => dish.safe_for_user !== false && dish.id);

  return (
    <EventShell icon={<UtensilsIcon className="h-3.5 w-3.5" />} label="Menu">
      {restaurant ? (
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="break-words text-[15px] font-bold text-[#1c1c1c]">
              {restaurant.name}
            </p>
            <p className="text-xs text-[#7d6a6a]">
              {restaurant.cuisine} · {restaurant.city} · {restaurant.id}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={`rounded-full border px-2 py-0.5 text-[11px] font-bold ${
                restaurant.is_open
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                  : "border-rose-200 bg-rose-50 text-rose-800"
              }`}
            >
              {restaurant.is_open ? "Open" : "Closed"}
            </span>
            <RatingBadge value={restaurant.rating} />
          </div>
        </div>
      ) : null}

      <p className="mt-1 text-xs leading-relaxed text-[#7d6a6a]">
        {data.count ?? data.dishes.length} dishes · {data.safe_count ?? "—"} fit your diet and
        allergen profile. Actual dataset prices — no invented fees or taxes.
      </p>

      {restaurant && !restaurant.is_open ? (
        <p className="mt-2 flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs leading-relaxed text-rose-800">
          <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            This restaurant is marked closed in the dataset, so dishes cannot be added to a
            cart.
          </span>
        </p>
      ) : null}

      {data.dishes.length === 0 ? (
        <p className="mt-2 text-[13px] text-[#7d6a6a]">No dishes matched the menu filters.</p>
      ) : (
        <ul className="cg-scroll mt-2.5 max-h-80 space-y-2.5 overflow-y-auto pr-1">
          {data.dishes.map((dish) => (
            <GenieMenuDishRow
              key={dish.id || dish.name}
              dish={dish}
              closed={closed}
              busy={busy}
            />
          ))}
        </ul>
      )}

      {restaurant ? (
        <div className="mt-3 flex flex-wrap items-center gap-2.5">
          <Link
            href={`/restaurant/${restaurant.id}`}
            onClick={onClose}
            className="inline-flex items-center gap-1 rounded-full border border-[#e23744]/30 bg-[#fff4f4] px-3.5 py-2 text-xs font-bold text-[#c2232f] transition-colors hover:bg-[#ffe3e5] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
          >
            Open full menu
            <ArrowRightIcon className="h-3.5 w-3.5" />
          </Link>
          <button
            type="button"
            onClick={() => {
              if (addableDish) onSend(`add ${addableDish.id} to cart`);
            }}
            disabled={busy || closed || !addableDish}
            className="cg-btn-ghost px-3.5 py-2 text-[13px] underline-offset-2 hover:underline"
          >
            Ask Genie to add by chat
          </button>
        </div>
      ) : null}
    </EventShell>
  );
}

function GenieMenuDishRow({
  dish,
  closed,
  busy,
}: {
  dish: DishView;
  closed: boolean;
  busy: boolean;
}) {
  const { addDishToCart } = useApp();
  const [adding, setAdding] = useState(false);
  const [added, setAdded] = useState(false);
  const safety = getDishSafety(dish);
  const infoUnknown =
    dish.allergen_unknown ||
    dish.allergens.length === 0 ||
    dish.allergen_info_status === "unknown";
  const notEligible = dish.safe_for_user === false;
  const blocked = closed || notEligible || !dish.id;
  const eta = formatEta(dish.eta_minutes);

  async function handleAdd() {
    if (adding || blocked) return;
    setAdding(true);
    try {
      const ok = await addDishToCart({ id: dish.id, name: dish.name });
      if (ok) {
        setAdded(true);
        window.setTimeout(() => setAdded(false), 1600);
      }
    } finally {
      setAdding(false);
    }
  }

  return (
    <li className="rounded-xl border border-[#f1e1e1] bg-white p-3">
      <div className="flex items-start justify-between gap-2.5">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
            <VegMark vegType={dish.veg_type} className="h-4 w-4" />
            <p className="min-w-0 break-words text-[13px] font-bold text-[#1c1c1c]">
              {dish.name}
            </p>
            {dish.jain_friendly ? (
              <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                Jain
              </span>
            ) : null}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[#6e5b5b]">
            <span className="font-mono text-[11px] text-[#a39292]">{dish.id}</span>
            <span className="font-bold tabular-nums text-[#1c1c1c]">
              {formatRupees(dish.price)}
            </span>
            <SpiceMeter level={dish.spice_level} compact />
            {eta ? (
              <span className="inline-flex items-center gap-1 text-[#7d6a6a]">
                <ClockIcon className="h-3.5 w-3.5" />
                {eta}
              </span>
            ) : null}
          </div>
          {infoUnknown ? (
            <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-snug text-amber-800">
              <AlertTriangleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>No declared allergens — UNKNOWN, not allergen-free.</span>
            </p>
          ) : (
            <p className="mt-1.5 text-xs leading-snug text-[#7d6a6a]">
              Declared allergens: {formatAllergens(dish.allergens)}
            </p>
          )}
          {safety.tone === "danger" ? (
            <p className="mt-1 break-words text-xs font-semibold leading-snug text-rose-700">
              {safety.label}: {safety.detail}
            </p>
          ) : null}
        </div>
        <button
          type="button"
          onClick={() => void handleAdd()}
          disabled={busy || adding || blocked}
          title={
            closed
              ? "Restaurant is marked closed"
              : notEligible
                ? safety.detail
                : `Add ${dish.name} to your cart`
          }
          className={`shrink-0 rounded-full px-3.5 py-2 text-xs font-bold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[#f7ebeb] disabled:text-[#a39292] ${
            added
              ? "bg-emerald-600 text-white"
              : "bg-[#1c1c1c] text-white hover:bg-[#332828]"
          }`}
        >
          {closed
            ? "Closed"
            : notEligible
              ? "Blocked"
              : adding
                ? "Adding…"
                : added
                  ? "Added"
                  : "Add"}
        </button>
      </div>
    </li>
  );
}

function CartEventCard({
  cart,
  onShowCart,
  onClose,
}: {
  cart: CartView;
  onShowCart: () => void;
  onClose: () => void;
}) {
  return (
    <EventShell icon={<CartIcon className="h-3.5 w-3.5" />} label="Cart">
      {cart.items.length === 0 ? (
        <p className="text-[13px] text-[#7d6a6a]">Your cart is empty.</p>
      ) : (
        <>
          {cart.restaurant ? (
            <p className="break-words text-[13px] font-bold text-[#1c1c1c]">
              {cart.restaurant.name}
              <span className="font-normal text-[#7d6a6a]">
                {" "}
                · {cart.restaurant.cuisine}, {cart.restaurant.city}
              </span>
            </p>
          ) : null}
          <ul className="mt-2 space-y-2">
            {cart.items.map((item, index) => {
              const infoUnknown =
                item.allergens.length === 0 || item.allergen_info_status === "unknown";
              return (
                <li
                  key={`${item.dish_id || item.name}-${index}`}
                  className="flex items-start justify-between gap-2 text-[13px]"
                >
                  <span className="min-w-0">
                    <span className="break-words font-semibold text-[#2d2424]">
                      {item.quantity} × {item.name}
                    </span>
                    {item.safe_for_user === false ? (
                      <span className="ml-1 font-semibold text-rose-700">
                        (doesn&apos;t fit profile)
                      </span>
                    ) : null}
                    {infoUnknown ? (
                      <span className="block text-[11px] leading-snug text-amber-800">
                        Allergen info unknown — not allergen-free
                      </span>
                    ) : null}
                  </span>
                  <span className="shrink-0 font-semibold tabular-nums text-[#2d2424]">
                    {formatRupees(item.line_total)}
                  </span>
                </li>
              );
            })}
          </ul>
          {cart.warnings.length > 0 ? (
            <div className="mt-2 space-y-1.5">
              {cart.warnings.map((warning, index) => (
                <p
                  key={`${index}-${warning}`}
                  className="flex items-start gap-1.5 text-xs leading-snug text-amber-800"
                >
                  <AlertTriangleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span className="break-words">{warning}</span>
                </p>
              ))}
            </div>
          ) : null}
          <div className="mt-2.5 flex items-center justify-between gap-2 border-t border-[#f1e1e1] pt-2.5 text-[13px]">
            <span className="text-[#7d6a6a]">
              Total · {cart.item_count} {cart.item_count === 1 ? "item" : "items"}
            </span>
            <span className="font-display text-lg font-extrabold tabular-nums text-[#1c1c1c]">
              {formatRupees(cart.pricing.total)}
            </span>
          </div>
          <div className="mt-2.5">
            <BudgetMeter budget={cart.budget} total={cart.pricing.total} compact />
          </div>
        </>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2.5">
        <button
          type="button"
          onClick={onShowCart}
          className="inline-flex items-center gap-1.5 rounded-full border border-[#eddada] bg-white px-3.5 py-2 text-xs font-bold text-[#2d2424] transition-colors hover:border-[#e23744]/50 hover:bg-[#fff7f7] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
        >
          Open cart
        </button>
        <Link
          href="/checkout"
          onClick={onClose}
          className="inline-flex items-center gap-1.5 rounded-full bg-[#e23744] px-3.5 py-2 text-xs font-bold text-white transition-colors hover:bg-[#c2232f] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2"
        >
          Checkout
          <ArrowRightIcon className="h-3.5 w-3.5" />
        </Link>
      </div>
    </EventShell>
  );
}

function PreviewEventCard({
  preview,
  busy,
  onConfirm,
  onEdit,
}: {
  preview: PreviewView;
  busy: boolean;
  onConfirm: PreviewConfirm;
  onEdit: () => void;
}) {
  const [sent, setSent] = useState(false);
  const total = preview.pricing.total;
  const eta = preview.eta?.total_minutes ?? null;
  const expiresMinutes =
    preview.expires_in_seconds !== null
      ? Math.max(1, Math.ceil(preview.expires_in_seconds / 60))
      : null;

  async function handleConfirm() {
    if (sent || busy) return;
    setSent(true);
    const ok = await onConfirm(preview);
    if (!ok) setSent(false);
  }

  return (
    <EventShell
      icon={<ReceiptIcon className="h-3.5 w-3.5" />}
      label="Order preview"
      tone="amber"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[15px] font-bold text-[#1c1c1c]">Review &amp; confirm</p>
          {preview.restaurant ? (
            <p className="text-xs text-[#7d6a6a]">
              {preview.restaurant.name} · {preview.restaurant.cuisine},{" "}
              {preview.restaurant.city}
            </p>
          ) : null}
        </div>
        <span className="rounded-full border border-amber-300 bg-white px-2.5 py-1 text-[11px] font-bold text-amber-900">
          Awaiting your confirmation
        </span>
      </div>

      <ul className="mt-2.5 space-y-2 border-t border-amber-200/70 pt-2.5">
        {preview.items.map((item, index) => {
          const infoUnknown =
            item.allergens.length === 0 || item.allergen_info_status === "unknown";
          return (
            <li
              key={`${item.dish_id || item.name}-${index}`}
              className="flex items-start justify-between gap-2 text-[13px]"
            >
              <span className="min-w-0">
                <span className="inline-flex flex-wrap items-center gap-1.5">
                  <VegBadge vegType={item.veg_type} />
                  <span className="break-words font-semibold text-[#2d2424]">
                    {item.name}
                  </span>
                </span>
                <span className="mt-0.5 block text-xs text-[#7d6a6a]">
                  {item.quantity} × {formatRupees(item.unit_price)}
                </span>
                {infoUnknown ? (
                  <span className="block text-[11px] leading-snug text-amber-800">
                    Allergen info unknown — not allergen-free
                  </span>
                ) : null}
              </span>
              <span className="shrink-0 font-semibold tabular-nums text-[#2d2424]">
                {formatRupees(item.line_total)}
              </span>
            </li>
          );
        })}
      </ul>

      <dl className="mt-2.5 space-y-1.5 border-t border-amber-200/70 pt-2.5 text-[13px]">
        <div className="flex justify-between gap-2">
          <dt className="text-[#7d6a6a]">Subtotal</dt>
          <dd className="tabular-nums text-[#5c4b4b]">
            {formatRupees(preview.pricing.subtotal)}
          </dd>
        </div>
        <div className="flex items-baseline justify-between gap-2">
          <dt className="font-bold text-[#1c1c1c]">
            Total <span className="font-normal text-[#7d6a6a]">(sum of item prices)</span>
          </dt>
          <dd className="font-display text-lg font-extrabold tabular-nums text-[#1c1c1c]">
            {formatRupees(total)}
          </dd>
        </div>
        {eta !== null ? (
          <div className="flex items-center justify-between gap-2 text-xs text-[#6e5b5b]">
            <dt className="flex items-center gap-1.5">
              <ClockIcon className="h-3.5 w-3.5 text-[#e23744]" />
              Estimated arrival
            </dt>
            <dd className="text-right">
              {formatEta(eta)}
              {preview.eta?.user_location
                ? ` · via ${locationLabel(preview.eta.user_location)}`
                : ""}
            </dd>
          </div>
        ) : null}
        {expiresMinutes !== null ? (
          <div className="flex items-center justify-between gap-2 text-xs text-[#7d6a6a]">
            <dt>Preview valid for</dt>
            <dd>about {expiresMinutes} min</dd>
          </div>
        ) : null}
      </dl>

      <div className="mt-2.5">
        <BudgetMeter budget={preview.budget} total={total} compact />
      </div>

      {preview.requires_high_value_confirmation ? (
        <div className="mt-2.5 flex items-start gap-2 rounded-xl border border-amber-300 bg-amber-100/70 px-3 py-2.5 text-xs leading-relaxed text-amber-900">
          <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            This total is above {formatRupees(preview.high_value_threshold)}. Placing it needs
            two explicit confirmations — we&apos;ll ask once more after your first confirm.
          </span>
        </div>
      ) : null}

      <div className="mt-3.5 flex flex-wrap items-center gap-2.5">
        <button
          type="button"
          onClick={() => void handleConfirm()}
          disabled={sent || busy}
          className="cg-btn-primary px-4 py-2.5 text-[13px]"
        >
          {sent ? (
            "Confirmation sent"
          ) : (
            <>
              <CheckIcon className="h-4 w-4" />
              {preview.requires_high_value_confirmation
                ? "Confirm order (step 1 of 2)"
                : "Confirm order"}
            </>
          )}
        </button>
        <button
          type="button"
          onClick={onEdit}
          disabled={busy}
          className="cg-btn-secondary px-4 py-2.5 text-[13px]"
        >
          Edit in chat
        </button>
      </div>
      <p className="mt-2 text-xs leading-relaxed text-[#7d6a6a]">
        Nothing is ordered until you confirm. Type what to change in the chat box if you&apos;d
        like something different — or use Checkout for the full review page.
      </p>
    </EventShell>
  );
}

function OrderEventCard({
  order,
  liveOrder,
  onOrdersChanged,
  onUnauthorized,
}: {
  order: OrderView;
  liveOrder?: OrderView;
  onOrdersChanged: () => void;
  onUnauthorized: () => void;
}) {
  const { refreshCart } = useApp();
  // A cancellation done from the chat card overrides the order shown until the
  // live stream or a newer order snapshot reflects it.
  const [cancelOverride, setCancelOverride] = useState<{
    status: string;
    cancelled_at: string | null;
    cancellation_reason: string | null;
  } | null>(null);
  const live = liveOrder ?? order;
  const liveActive = !["DELIVERED", "CANCELLED"].includes(live.status.trim().toUpperCase());
  const current: OrderView =
    cancelOverride && live.can_cancel
      ? {
          ...live,
          status: cancelOverride.status,
          can_cancel: false,
          cancelled_at: cancelOverride.cancelled_at ?? live.cancelled_at,
          cancellation_reason:
            cancelOverride.cancellation_reason ?? live.cancellation_reason,
        }
      : live;

  const remainingEta =
    current.remaining_eta_minutes !== null
      ? formatEta(current.remaining_eta_minutes)
      : null;

  return (
    <EventShell
      icon={<ReceiptIcon className="h-3.5 w-3.5" />}
      label="Order update"
      tone="emerald"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-1.5 break-all font-mono text-[13px] font-bold text-[#2d2424]">
            {current.order_id}
            {liveActive ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-[#fff0f1] px-2 py-0.5 font-sans text-[10px] font-bold uppercase tracking-wide text-[#c2232f]">
                <span className="relative flex h-1.5 w-1.5" aria-hidden="true">
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#e23744] opacity-60" />
                  <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-[#e23744]" />
                </span>
                Live
              </span>
            ) : null}
          </p>
          {current.restaurant ? (
            <p className="text-xs text-[#7d6a6a]">
              {current.restaurant.name}
              {current.restaurant.city ? ` · ${current.restaurant.city}` : ""}
            </p>
          ) : null}
        </div>
        <OrderStatusBadge status={current.status} />
      </div>

      <div className="mt-3">
        <OrderTimeline order={current} />
      </div>

      <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 rounded-xl bg-white/80 px-3 py-2.5 text-xs ring-1 ring-inset ring-[#eedede]">
        <div>
          <p className="font-semibold uppercase tracking-wide text-[#a39292]">Total</p>
          <p className="text-[13px] font-bold tabular-nums text-[#2d2424]">
            {formatRupees(current.pricing.total)}
          </p>
        </div>
        <div>
          <p className="font-semibold uppercase tracking-wide text-[#a39292]">
            Remaining ETA
          </p>
          <p className="text-[13px] text-[#5c4b4b]">{remainingEta ?? "Not available"}</p>
        </div>
      </div>

      {current.items.length > 0 ? (
        <div className="mt-3 border-t border-emerald-200/70 pt-3">
          <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-[#a39292]">
            Items
          </p>
          <OrderItems items={current.items} />
        </div>
      ) : null}

      {current.can_cancel ? (
        <div className="mt-3 border-t border-emerald-200/70 pt-3">
          <CancelOrderControl
            orderId={current.order_id}
            onCancelled={(result) => {
              setCancelOverride({
                status: result.status,
                cancelled_at: result.cancelled_at,
                cancellation_reason: result.reason,
              });
              onOrdersChanged();
              void refreshCart();
            }}
            onUnauthorized={onUnauthorized}
          />
        </div>
      ) : null}
    </EventShell>
  );
}
