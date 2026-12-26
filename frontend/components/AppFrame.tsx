"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";
import { formatRupees, initialsFor } from "@/lib/format";
import { useApp } from "./AppProvider";
import AuthScreen from "./AuthScreen";
import CartDrawer from "./CartDrawer";
import GeniePanel from "./GeniePanel";
import {
  AlertTriangleIcon,
  CartIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  HomeIcon,
  InfoIcon,
  LogoutIcon,
  MapPinIcon,
  SearchIcon,
  SparklesIcon,
  StoreIcon,
  TagIcon,
  UserIcon,
  XIcon,
} from "./Icons";
import ReplaceCartDialog from "./ReplaceCartDialog";
import { BrandMark, Spinner } from "./ui";

const NAV_ITEMS = [
  { href: "/", label: "Home" },
  { href: "/offers", label: "Offers" },
  { href: "/orders", label: "Orders" },
  { href: "/profile", label: "Profile" },
] as const;

function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

function CitySelector() {
  const { meta, selectedCity, setSelectedCity } = useApp();
  const pathname = usePathname();
  const router = useRouter();
  const cities = meta?.cities ?? [];
  const options =
    selectedCity && !cities.some((city) => city.toLowerCase() === selectedCity.toLowerCase())
      ? [selectedCity, ...cities]
      : cities.length > 0
        ? cities
        : selectedCity
          ? [selectedCity]
          : ["Select city"];

  return (
    <label className="relative inline-flex min-w-0 items-center">
      <span className="sr-only">Delivery city</span>
      <span className="pointer-events-none absolute left-0.5 inline-flex h-8 w-8 items-center justify-center rounded-full bg-[#fff0f1] sm:left-1.5 sm:h-9 sm:w-9">
        <MapPinIcon className="h-4 w-4 text-[#e23744]" />
      </span>
      <select
        value={selectedCity}
        onChange={(event) => {
          setSelectedCity(event.target.value);
          if (pathname !== "/") router.push("/");
        }}
        className="h-11 w-full max-w-[150px] appearance-none truncate rounded-full border border-[#eddada] bg-white pl-9 pr-6 text-[13px] font-bold text-[#2d2424] shadow-[0_8px_18px_-16px_rgba(128,24,36,0.55)] transition-colors hover:border-[#e23744]/45 focus:border-[#e23744] focus:outline-none focus:ring-4 focus:ring-[#e23744]/10 sm:max-w-[176px] sm:pl-11 sm:pr-8 sm:text-[15px]"
        aria-label="Delivery city"
      >
        {cities.length === 0 && !selectedCity ? <option value="">City</option> : null}
        {options.map((city) => (
          <option key={city} value={city}>
            {city}
          </option>
        ))}
      </select>
      <ChevronDownIcon className="pointer-events-none absolute right-1.5 h-4 w-4 text-[#918080] sm:right-2.5" />
    </label>
  );
}

function Header() {
  const {
    profile,
    selectedCity,
    homeQuery,
    setHomeQuery,
    meta,
    cart,
    openCart,
    openGenie,
    logoutUser,
    loggingOut,
  } = useApp();
  const pathname = usePathname();
  const router = useRouter();
  const [focused, setFocused] = useState(false);
  const itemCount = cart?.item_count ?? 0;
  const activeCity = (selectedCity || profile?.city || "").trim();

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pathname !== "/") {
      router.push("/");
      return;
    }
    const target = document.getElementById("discover");
    target?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  const searchPlaceholder = activeCity
    ? `Search in ${activeCity} — dish or cuisine`
    : "Search restaurants, cuisines or dishes";

  return (
    <header
      className={`sticky top-0 z-40 border-b bg-white/95 backdrop-blur-md transition-colors ${
        focused
          ? "border-[#e23744]/25 shadow-[0_18px_40px_-34px_rgba(128,24,36,0.6)]"
          : "border-[#f1e1e1]"
      }`}
    >
      <div className="cg-container flex h-[68px] items-center gap-2 sm:h-[74px] sm:gap-3 lg:h-[84px] lg:gap-4">
        <Link
          href="/"
          className="flex shrink-0 items-center gap-2 rounded-2xl focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 sm:gap-2.5"
          aria-label="CraveGenie home"
        >
          <BrandMark className="h-9 w-9 sm:h-11 sm:w-11 lg:h-12 lg:w-12" />
          <span className="block">
            <span className="block font-display text-[17px] font-extrabold leading-none tracking-tight text-[#1c1c1c] sm:text-[22px] lg:text-[24px]">
              CraveGenie
            </span>
            <span className="mt-1 hidden text-[10px] font-bold uppercase tracking-[0.14em] text-[#e23744] sm:block lg:hidden 2xl:block">
              Your cravings. One intelligent Genie.
            </span>
          </span>
        </Link>

        <form
          onSubmit={submitSearch}
          role="search"
          className="hidden min-w-0 flex-1 xl:block"
        >
          <label className="relative block">
            <span className="sr-only">Search restaurants, cuisines or dishes</span>
            <SearchIcon className="pointer-events-none absolute left-4 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-[#a39292]" />
            <input
              type="search"
              enterKeyHint="search"
              value={homeQuery}
              onChange={(event) => setHomeQuery(event.target.value)}
              onFocus={() => setFocused(true)}
              onBlur={() => setFocused(false)}
              placeholder={searchPlaceholder}
              className="h-12 w-full rounded-full border border-[#eddada] bg-[#fffafa] pl-12 pr-12 text-[15px] text-[#1c1c1c] shadow-[inset_0_1px_2px_rgba(128,24,36,0.04)] placeholder:text-[#b3a2a2] transition-all hover:border-[#e2caca] focus:border-[#e23744] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#e23744]/10"
            />
            {homeQuery ? (
              <button
                type="button"
                onClick={() => setHomeQuery("")}
                aria-label="Clear search"
                className="absolute right-1 top-1/2 inline-flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full text-[#918080] transition-colors hover:bg-[#fff1f1] hover:text-[#1c1c1c] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
              >
                <XIcon className="h-[18px] w-[18px]" />
              </button>
            ) : null}
          </label>
        </form>

        <div className="ml-auto flex shrink-0 items-center gap-1.5 sm:gap-2 xl:gap-1.5 2xl:gap-2">
          <CitySelector />

          <nav aria-label="Primary" className="hidden items-center gap-0.5 lg:flex">
            {NAV_ITEMS.map((item) => {
              const active = isActive(pathname, item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={`relative inline-flex min-h-11 items-center rounded-full px-3 text-[15px] font-bold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 ${
                    active
                      ? "text-[#e23744]"
                      : "text-[#5c4b4b] hover:bg-[#fff5f5] hover:text-[#1c1c1c]"
                  }`}
                >
                  {item.label}
                  {active ? (
                    <span
                      aria-hidden="true"
                      className="absolute inset-x-3 bottom-1 h-[2.5px] rounded-full bg-[#e23744]"
                    />
                  ) : null}
                </Link>
              );
            })}
          </nav>

          <button
            type="button"
            onClick={() => openGenie()}
            className="cg-btn-primary hidden min-h-11 px-4 py-2.5 text-sm xl:inline-flex"
          >
            <SparklesIcon className="h-4 w-4" />
            Ask the Genie
          </button>

          <button
            type="button"
            onClick={openCart}
            aria-label={
              itemCount > 0
                ? `Open cart, ${itemCount} ${itemCount === 1 ? "item" : "items"}`
                : "Open cart"
            }
            className="relative inline-flex h-12 w-12 items-center justify-center gap-2 rounded-full bg-[#1c1c1c] px-0 text-[15px] font-bold text-white shadow-[0_14px_26px_-16px_rgba(28,28,28,0.85)] transition-all hover:-translate-y-0.5 hover:bg-[#332828] active:scale-[0.97] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 2xl:w-auto 2xl:px-5"
          >
            <CartIcon className="h-[22px] w-[22px]" />
            <span className="hidden 2xl:inline">Cart</span>
            {itemCount > 0 ? (
              <span className="absolute -right-1 -top-1 inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-[#e23744] px-1 text-[11px] font-bold leading-none text-white ring-2 ring-white">
                {itemCount > 99 ? "99+" : itemCount}
              </span>
            ) : null}
          </button>

          {profile ? (
            <div className="hidden items-center gap-1.5 md:flex">
              <Link
                href="/profile"
                aria-label={`Profile: ${profile.name}`}
                title={profile.name}
                className="inline-flex h-11 w-11 items-center justify-center rounded-full bg-[#1c1c1c] text-[13px] font-bold text-white ring-2 ring-white shadow-sm transition-colors hover:bg-[#332828] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2"
              >
                {initialsFor(profile.name)}
              </Link>
              <button
                type="button"
                onClick={() => void logoutUser()}
                disabled={loggingOut}
                aria-label="Log out"
                title="Log out"
                className="inline-flex h-11 w-11 items-center justify-center rounded-full border border-[#eddada] bg-white text-[#5c4b4b] transition-colors hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 disabled:opacity-50"
              >
                {loggingOut ? (
                  <Spinner className="h-[18px] w-[18px]" />
                ) : (
                  <LogoutIcon className="h-[18px] w-[18px]" />
                )}
              </button>
            </div>
          ) : null}
        </div>
      </div>

      {/* Secondary search row (below xl, where the inline header search would be squeezed) */}
      <form onSubmit={submitSearch} role="search" className="cg-container pb-3.5 xl:hidden">
        <label className="relative block">
          <span className="sr-only">Search restaurants, cuisines or dishes</span>
          <SearchIcon className="pointer-events-none absolute left-4 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-[#a39292]" />
          <input
            type="search"
            enterKeyHint="search"
            value={homeQuery}
            onChange={(event) => setHomeQuery(event.target.value)}
            placeholder={activeCity ? `Search in ${activeCity}…` : "Search restaurants, cuisines or dishes"}
            className="h-12 w-full rounded-full border border-[#eddada] bg-[#fffafa] pl-11 pr-12 text-[15px] text-[#1c1c1c] shadow-[inset_0_1px_2px_rgba(128,24,36,0.04)] placeholder:text-[#b3a2a2] transition-colors focus:border-[#e23744] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#e23744]/10"
          />
          {homeQuery ? (
            <button
              type="button"
              onClick={() => setHomeQuery("")}
              aria-label="Clear search"
              className="absolute right-1 top-1/2 inline-flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full text-[#918080] transition-colors hover:bg-[#fff1f1] hover:text-[#1c1c1c] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
            >
              <XIcon className="h-[18px] w-[18px]" />
            </button>
          ) : null}
        </label>
      </form>
    </header>
  );
}

function MobileNav() {
  const pathname = usePathname();
  const items: Array<{ href: string; label: string; icon: ReactNode }> = [
    { href: "/", label: "Home", icon: <HomeIcon className="h-6 w-6" /> },
    { href: "/offers", label: "Offers", icon: <TagIcon className="h-6 w-6" /> },
    { href: "/orders", label: "Orders", icon: <StoreIcon className="h-6 w-6" /> },
    { href: "/profile", label: "Profile", icon: <UserIcon className="h-6 w-6" /> },
  ];

  return (
    <div className="fixed inset-x-0 bottom-0 z-40 border-t border-[#f1e1e1] bg-white/95 pb-[env(safe-area-inset-bottom)] shadow-[0_-14px_34px_-26px_rgba(128,24,36,0.55)] backdrop-blur-md lg:hidden">
      <nav
        aria-label="Mobile navigation"
        className="mx-auto grid max-w-md grid-cols-4 gap-1 px-2 py-1.5"
      >
        {items.map((item) => {
          const active = isActive(pathname, item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              aria-current={active ? "page" : undefined}
              className={`flex min-h-[56px] flex-col items-center justify-center gap-1 rounded-2xl px-2 py-1.5 text-xs font-bold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] ${
                active
                  ? "bg-[#fff0f1] text-[#c2232f]"
                  : "text-[#7d6a6a] hover:bg-[#fff5f5] hover:text-[#1c1c1c]"
              }`}
            >
              {item.icon}
              {item.label}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}

function StickyCartBar() {
  const { cart, openCart } = useApp();
  const pathname = usePathname();
  const itemCount = cart?.item_count ?? 0;
  if (!cart || itemCount === 0 || pathname === "/checkout") return null;

  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-[calc(78px+env(safe-area-inset-bottom))] z-30 flex justify-center px-3 lg:bottom-6">
      <button
        type="button"
        onClick={openCart}
        aria-label={`View cart: ${itemCount} ${
          itemCount === 1 ? "item" : "items"
        }, total ${formatRupees(cart.pricing.total)}`}
        className="animate-cg-slide-up pointer-events-auto flex w-full max-w-md items-center justify-between gap-3 rounded-full bg-[#1c1c1c] py-2.5 pl-3.5 pr-2.5 text-left text-white shadow-[0_24px_45px_-20px_rgba(28,28,28,0.8)] ring-1 ring-white/10 transition-transform hover:-translate-y-0.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 sm:pl-4"
      >
        <span className="flex min-w-0 items-center gap-3">
          <span className="relative flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-white/10">
            <CartIcon className="h-[18px] w-[18px]" />
            <span className="absolute -right-1 -top-1 inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-[#e23744] px-1 text-[10px] font-bold leading-none">
              {itemCount > 99 ? "99+" : itemCount}
            </span>
          </span>
          <span className="min-w-0">
            <span className="block truncate text-xs font-medium text-[#d9c8c8]">
              {cart.restaurant?.name ?? "Your cart"} · {itemCount}{" "}
              {itemCount === 1 ? "item" : "items"}
            </span>
            <span className="block text-base font-bold tabular-nums">
              {formatRupees(cart.pricing.total)}
            </span>
          </span>
        </span>
        <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[#e23744] px-4 py-2.5 text-[15px] font-bold text-white">
          View cart
        </span>
      </button>
    </div>
  );
}

function ToastViewport() {
  const { toasts, dismissToast } = useApp();
  if (toasts.length === 0) return null;

  return (
    <div
      role="region"
      aria-label="Notifications"
      className="pointer-events-none fixed inset-x-0 top-[136px] z-[100] flex flex-col items-center gap-2 px-3 sm:inset-x-auto sm:right-5 sm:top-[150px] sm:items-end sm:px-0 lg:top-[160px] xl:top-[96px]"
    >
      {toasts.map((toast) => {
        const tone =
          toast.tone === "success"
            ? "border-emerald-200 bg-white text-emerald-900"
            : toast.tone === "error"
              ? "border-rose-200 bg-white text-rose-900"
              : "border-[#f1e1e1] bg-white text-[#2d2424]";
        return (
          <div
            key={toast.id}
            role={toast.tone === "error" ? "alert" : "status"}
            className={`animate-cg-slide-up pointer-events-auto flex w-full max-w-sm items-start gap-2.5 rounded-2xl border px-4 py-3 text-[15px] shadow-[0_20px_45px_-25px_rgba(110,22,32,0.55)] ${tone}`}
          >
            <span className="mt-0.5 shrink-0">
              {toast.tone === "success" ? (
                <CheckCircleIcon className="h-[18px] w-[18px] text-emerald-600" />
              ) : toast.tone === "error" ? (
                <AlertTriangleIcon className="h-[18px] w-[18px] text-rose-600" />
              ) : (
                <InfoIcon className="h-[18px] w-[18px] text-[#e23744]" />
              )}
            </span>
            <span className="min-w-0 flex-1 break-words leading-snug">{toast.message}</span>
            <button
              type="button"
              onClick={() => dismissToast(toast.id)}
              aria-label="Dismiss notification"
              className="-mr-1 -mt-1 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-current opacity-60 transition-opacity hover:bg-black/5 hover:opacity-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
            >
              <XIcon className="h-[18px] w-[18px]" />
            </button>
          </div>
        );
      })}
    </div>
  );
}

function SiteFooter() {
  const { openGenie } = useApp();
  return (
    <footer className="mt-16 border-t border-[#f1e1e1] bg-white pb-24 lg:pb-0">
      <div className="cg-container grid gap-8 py-10 md:grid-cols-2 lg:grid-cols-[1.25fr_0.65fr_0.9fr_1.15fr] lg:gap-10 lg:py-12">
        <div>
          <div className="flex items-center gap-3">
            <BrandMark className="h-11 w-11" />
            <div>
              <p className="font-display text-2xl font-extrabold leading-none tracking-tight text-[#1c1c1c]">
                CraveGenie
              </p>
              <p className="mt-1 text-[10px] font-bold uppercase tracking-[0.15em] text-[#e23744]">
                Your cravings. One intelligent Genie.
              </p>
            </div>
          </div>
          <p className="mt-4 max-w-sm text-[15px] leading-relaxed text-[#7d6a6a]">
            Real restaurants, real menus and real prices from the dataset — with a Genie that
            respects your diet, allergens and budget.
          </p>
          <button
            type="button"
            onClick={() => openGenie()}
            className="cg-btn-primary mt-5"
          >
            <SparklesIcon className="h-[18px] w-[18px]" />
            Ask the Genie
          </button>
        </div>

        <nav aria-label="Footer" className="text-[15px]">
          <p className="cg-eyebrow">Explore</p>
          <ul className="mt-4 space-y-1.5 text-[#5c4b4b]">
            {NAV_ITEMS.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  className="inline-flex min-h-8 items-center rounded font-semibold transition-colors hover:text-[#e23744] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                >
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>

        <div className="text-[15px]">
          <p className="cg-eyebrow">How it works</p>
          <ul className="mt-4 space-y-3 text-[13px] leading-relaxed text-[#6e5b5b]">
            <li className="flex gap-2.5">
              <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200">
                <CheckCircleIcon className="h-3.5 w-3.5" />
              </span>
              <span>Total equals subtotal — no invented fees, taxes or hidden charges.</span>
            </li>
            <li className="flex gap-2.5">
              <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[#fff0f1] text-[#e23744] ring-1 ring-inset ring-[#f7c9cd]">
                <SparklesIcon className="h-3.5 w-3.5" />
              </span>
              <span>Preview first, confirm explicitly — nothing is ordered until you say so.</span>
            </li>
            <li className="flex gap-2.5">
              <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[#fff0f1] text-[#e23744] ring-1 ring-inset ring-[#f7c9cd]">
                <InfoIcon className="h-3.5 w-3.5" />
              </span>
              <span>Diet, allergen and budget guards run server-side on every order.</span>
            </li>
          </ul>
        </div>

        <div className="rounded-3xl border border-[#f1e1e1] bg-[#fff8f8] p-5 sm:p-6">
          <p className="flex items-center gap-2 text-[15px] font-bold text-[#1c1c1c]">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-200">
              <AlertTriangleIcon className="h-4 w-4" />
            </span>
            Allergen note
          </p>
          <p className="mt-3 text-[13px] leading-relaxed text-[#6e5b5b]">
            Allergen information is dataset-declared only. Dishes with no declared allergens are{" "}
            <span className="font-semibold text-[#1c1c1c]">UNKNOWN, not allergen-free</span>.
            Cross-contamination cannot be guaranteed — always confirm with the restaurant.
          </p>
          <p className="mt-2.5 text-xs leading-relaxed text-[#a39292]">
            Photos are representative stock images; the dataset contains no dish photos.
          </p>
        </div>
      </div>
      <div className="border-t border-[#f7e9e9]">
        <div className="cg-container flex flex-col items-center justify-between gap-1.5 py-4 text-center text-[13px] text-[#918080] sm:flex-row sm:text-left">
          <p>
            Total equals subtotal — no invented fees, taxes or discounts. Orders are placed only
            after your explicit confirmation.
          </p>
          <p className="shrink-0 font-semibold text-[#b3a2a2]">
            Real dataset · Real prices
          </p>
        </div>
      </div>
    </footer>
  );
}

function LoadingSplash() {
  return (
    <div className="cg-hero-grid flex min-h-screen flex-col items-center justify-center gap-4 px-4 text-center">
      <BrandMark className="h-16 w-16" />
      <div>
        <p className="font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c]">
          CraveGenie
        </p>
        <p className="mt-1 text-sm text-[#7d6a6a]">Warming up your Genie…</p>
      </div>
      <Spinner className="h-5 w-5 text-[#e23744]" />
      <span className="sr-only" role="status">
        Loading your session
      </span>
    </div>
  );
}

function SessionError({
  message,
  onRetry,
}: {
  message: string | null;
  onRetry: () => void;
}) {
  return (
    <div className="cg-hero-grid flex min-h-screen items-center justify-center px-4 py-12">
      <div className="cg-card w-full max-w-md p-6 text-center sm:p-8">
        <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-200">
          <AlertTriangleIcon className="h-7 w-7" />
        </span>
        <h1 className="mt-4 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c]">
          We couldn&apos;t load your session
        </h1>
        <p className="mt-2 break-words text-sm leading-relaxed text-[#7d6a6a]">
          {message ?? "The server didn't respond. Check your connection and try again."}
        </p>
        <button type="button" onClick={onRetry} className="cg-btn-primary mt-6">
          Try again
        </button>
      </div>
    </div>
  );
}

export default function AppFrame({ children }: { children: ReactNode }) {
  const { phase, authError, profile, reloadSession } = useApp();

  if (phase === "loading") return <LoadingSplash />;
  if (phase === "error") {
    return <SessionError message={authError} onRetry={reloadSession} />;
  }
  if (!profile) {
    return (
      <div className="flex min-h-screen flex-col">
        <AuthScreen />
        <SiteFooter />
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[110] focus:rounded-full focus:bg-[#1c1c1c] focus:px-5 focus:py-2.5 focus:text-[15px] focus:font-semibold focus:text-white"
      >
        Skip to main content
      </a>
      <Header />
      <main id="main-content" className="flex-1 pb-4">
        {children}
      </main>
      <SiteFooter />
      <MobileNav />
      <StickyCartBar />
      <CartDrawer />
      <ReplaceCartDialog />
      <GeniePanel />
      <ToastViewport />
    </div>
  );
}
