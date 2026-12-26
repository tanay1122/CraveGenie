"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import {
  ApiError,
  fetchMenu,
  fetchPreferences,
  fetchRecommendedDishes,
  fetchRestaurants,
  getErrorMessage,
  isAbort,
  isUnauthorizedError,
  reorderUsual,
  updateMe,
} from "@/lib/api";
import { formatRupees, pluralize } from "@/lib/format";
import { cuisineImage, HERO_IMAGE } from "@/lib/images";
import { useRecentRestaurantIds } from "@/lib/recent";
import type {
  PreferencesView,
  RecommendedDishesData,
  RestaurantListData,
  RestaurantView,
} from "@/lib/types";
import { useApp } from "./AppProvider";
import DishCard from "./DishCard";
import FoodImage from "./FoodImage";
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  ClockIcon,
  MapPinIcon,
  RepeatIcon,
  SearchIcon,
  ShieldIcon,
  SparklesIcon,
  TagIcon,
  WalletIcon,
  XIcon,
} from "./Icons";
import RestaurantCard from "./RestaurantCard";
import { SectionHeader, Spinner } from "./ui";

type SortKey = "recommended" | "rating" | "eta" | "price_asc" | "price_desc" | "name";

function useDebouncedValue<T>(value: T, delay = 250): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

function FilterSelect({
  label,
  value,
  onChange,
  children,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: React.ReactNode;
}) {
  const active = value !== "";
  return (
    <label className="relative inline-flex items-center">
      <span className="sr-only">{label}</span>
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        aria-label={label}
        className={`h-10 appearance-none rounded-full border pl-4 pr-9 text-[13px] font-semibold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-1 sm:text-sm ${
          active
            ? "border-transparent bg-[#1c1c1c] text-white"
            : "border-[#eddada] bg-white text-[#5c4b4b] hover:border-[#e23744]/45"
        }`}
      >
        {children}
      </select>
      <ChevronDownIcon
        className={`pointer-events-none absolute right-3 h-4 w-4 ${
          active ? "text-white/80" : "text-[#918080]"
        }`}
      />
    </label>
  );
}

function RestaurantGridSkeleton({ count = 6 }: { count?: number }) {
  return (
    <div
      className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5"
      role="status"
      aria-label="Loading restaurants"
    >
      {Array.from({ length: count }).map((_, index) => (
        <div key={index} className="cg-card overflow-hidden">
          <div className="cg-skeleton aspect-[16/10] w-full rounded-none" />
          <div className="space-y-2.5 p-5">
            <div className="cg-skeleton h-5 w-2/3" />
            <div className="cg-skeleton h-3.5 w-1/3" />
            <div className="cg-skeleton h-3.5 w-full" />
            <div className="cg-skeleton h-3.5 w-4/5" />
          </div>
        </div>
      ))}
      <span className="sr-only">Loading restaurants…</span>
    </div>
  );
}

function DishGridSkeleton({ count = 4 }: { count?: number }) {
  return (
    <div
      className="mt-4 grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4"
      role="status"
      aria-label="Loading recommended dishes"
    >
      {Array.from({ length: count }).map((_, index) => (
        <div key={index} className="cg-card overflow-hidden">
          <div className="cg-skeleton aspect-[4/3] w-full rounded-none" />
          <div className="space-y-2 p-4">
            <div className="cg-skeleton h-3 w-1/2" />
            <div className="cg-skeleton h-4 w-4/5" />
            <div className="cg-skeleton h-3.5 w-2/3" />
            <div className="cg-skeleton h-8 w-full rounded-full" />
          </div>
        </div>
      ))}
      <span className="sr-only">Loading recommended dishes…</span>
    </div>
  );
}

function ErrorCard({
  message,
  onRetry,
  compact = false,
}: {
  message: string;
  onRetry: () => void;
  compact?: boolean;
}) {
  return (
    <div
      role="alert"
      className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-4 text-[15px] text-rose-800 ${
        compact ? "" : "mt-4"
      }`}
    >
      <span className="flex min-w-0 items-start gap-2">
        <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
        <span className="min-w-0 break-words">{message}</span>
      </span>
      <button
        type="button"
        onClick={onRetry}
        className="shrink-0 rounded-full border border-rose-200 bg-white px-4 py-2 text-[13px] font-semibold text-rose-700 transition-colors hover:bg-rose-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
      >
        Try again
      </button>
    </div>
  );
}

function UnsupportedCityCard({
  city,
  supportedCities,
  onPick,
}: {
  city: string;
  supportedCities: string[];
  onPick: (city: string) => void;
}) {
  return (
    <div className="mt-4 rounded-3xl border border-amber-200 bg-amber-50/70 p-5 sm:p-6">
      <div className="flex items-start gap-3">
        <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-white text-amber-700 ring-1 ring-inset ring-amber-200">
          <MapPinIcon className="h-6 w-6" />
        </span>
        <div className="min-w-0">
          <h3 className="font-display text-xl font-extrabold tracking-tight text-[#1c1c1c]">
            We&apos;re not in {city || "that city"} yet
          </h3>
          <p className="mt-1.5 text-[15px] leading-relaxed text-amber-900">
            Menus are only available in the cities covered by the dataset. We won&apos;t invent
            restaurants to fill the gap.
          </p>
          {supportedCities.length > 0 ? (
            <div className="mt-4">
              <p className="text-xs font-bold uppercase tracking-[0.12em] text-amber-800">
                Switch to a supported city
              </p>
              <div className="mt-2.5 flex flex-wrap gap-2">
                {supportedCities.map((supported) => (
                  <button
                    key={supported}
                    type="button"
                    onClick={() => onPick(supported)}
                    className="min-h-10 rounded-full border border-amber-300 bg-white px-4 py-2 text-[15px] font-semibold text-[#2d2424] transition-colors hover:border-[#e23744] hover:bg-[#fff4f4] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                  >
                    {supported}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

export default function HomePage() {
  const {
    profile,
    meta,
    metaError,
    selectedCity,
    setSelectedCity,
    homeQuery,
    setHomeQuery,
    openGenie,
    handleUnauthorized,
    ordersVersion,
    setServerCart,
    openCart,
    pushToast,
    updateProfileState,
  } = useApp();

  const activeCity = (selectedCity || profile?.city || "").trim();
  const debouncedQuery = useDebouncedValue(homeQuery);

  const [citySwitchPending, setCitySwitchPending] = useState(false);

  // The "Switch to a supported city" chips are an explicit city change. When the profile
  // city is outside the dataset and no coordinates are saved, persist the chosen city so
  // the server can resolve the city-centre ETA fallback instead of rejecting the search.
  async function switchToSupportedCity(nextCity: string) {
    if (!nextCity || citySwitchPending) return;
    const knownCities = meta?.cities ?? [];
    const profileCity = (profile?.city ?? "").trim();
    const profileCitySupported = knownCities.some(
      (city) => city.toLowerCase() === profileCity.toLowerCase(),
    );
    const hasCoordinates = profile?.lat !== null && profile?.lat !== undefined && profile?.lng !== null && profile?.lng !== undefined;
    setCitySwitchPending(true);
    try {
      if (profile && !profileCitySupported && !hasCoordinates) {
        const updated = await updateMe({ city: nextCity });
        updateProfileState(updated);
      }
      setSelectedCity(nextCity);
    } catch (err) {
      if (isUnauthorizedError(err)) {
        handleUnauthorized();
        return;
      }
      pushToast(getErrorMessage(err), "error");
    } finally {
      setCitySwitchPending(false);
    }
  }

  const [cuisine, setCuisine] = useState("");
  const [sortBy, setSortBy] = useState<SortKey>("recommended");
  const [openOnly, setOpenOnly] = useState(false);
  const [compatibleOnly, setCompatibleOnly] = useState(false);
  const [minRating, setMinRating] = useState<number | null>(null);
  const [priceBand, setPriceBand] = useState<number | null>(null);
  const [maxEta, setMaxEta] = useState<number | null>(null);

  const [restaurantsReload, setRestaurantsReload] = useState(0);
  const restaurantsKey = JSON.stringify([
    activeCity,
    debouncedQuery,
    cuisine,
    openOnly,
    compatibleOnly,
    maxEta,
    minRating,
    priceBand,
    restaurantsReload,
  ]);
  const [restaurantsResult, setRestaurantsResult] = useState<{
    key: string;
    data: RestaurantListData | null;
    error: string | null;
  } | null>(null);
  const restaurantsReady = restaurantsResult?.key === restaurantsKey;
  const restaurantsData = restaurantsReady ? restaurantsResult.data : null;
  const restaurantsError = restaurantsReady ? restaurantsResult.error : null;
  const restaurantsLoading = !restaurantsReady;

  const [popularReload, setPopularReload] = useState(0);
  const popularKey = JSON.stringify([activeCity, popularReload]);
  const [popularResult, setPopularResult] = useState<{
    key: string;
    list: RestaurantView[];
    supported: boolean;
    error: string | null;
  } | null>(null);
  const popularReady = popularResult?.key === popularKey;
  const popular = popularReady ? popularResult.list : [];
  const popularSupported = popularReady ? popularResult.supported : true;
  const popularError = popularReady ? popularResult.error : null;
  const popularLoading = !popularReady;

  const [recommendedReload, setRecommendedReload] = useState(0);
  const recommendedKey = JSON.stringify([activeCity, recommendedReload]);
  const [recommendedResult, setRecommendedResult] = useState<{
    key: string;
    data: RecommendedDishesData | null;
    error: string | null;
  } | null>(null);
  const recommendedReady = recommendedResult?.key === recommendedKey;
  const recommended = recommendedReady ? recommendedResult.data : null;
  const recommendedError = recommendedReady ? recommendedResult.error : null;
  const recommendedLoading = !recommendedReady;

  const [recentIds] = useRecentRestaurantIds();
  const recentKey = recentIds.join(",");
  const hasRecent = recentKey.length > 0;
  const [recentResult, setRecentResult] = useState<{
    key: string;
    list: RestaurantView[];
  } | null>(null);
  const recentReady = recentResult?.key === recentKey;
  const recentRestaurants = hasRecent && recentReady ? recentResult.list : [];
  const recentLoading = hasRecent && !recentReady;

  // ---- Preference memory + reorder (G2) -------------------------------------
  const [prefs, setPrefs] = useState<PreferencesView | null>(null);
  const [reorderBusy, setReorderBusy] = useState(false);
  const [reorderError, setReorderError] = useState<string | null>(null);
  const [replacePrompt, setReplacePrompt] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchPreferences(controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setPrefs(data);
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) handleUnauthorized();
      });
    return () => controller.abort();
  }, [handleUnauthorized, ordersVersion, profile?.id]);

  async function runReorder(replaceCart: boolean) {
    if (reorderBusy) return;
    setReorderBusy(true);
    setReorderError(null);
    try {
      const nextCart = await reorderUsual(replaceCart ? { replace_cart: true } : {});
      setServerCart(nextCart);
      setReplacePrompt(null);
      pushToast(
        `Your usual from ${nextCart.restaurant?.name ?? "your last order"} is in the cart`,
        "success",
      );
      openCart();
    } catch (err) {
      if (isUnauthorizedError(err)) {
        handleUnauthorized();
        return;
      }
      if (
        err instanceof ApiError &&
        err.code === "CART_RESTAURANT_CONFLICT" &&
        !replaceCart
      ) {
        setReplacePrompt(getErrorMessage(err));
        return;
      }
      const message = getErrorMessage(err);
      setReplacePrompt(null);
      setReorderError(message);
      pushToast(message, "error");
    } finally {
      setReorderBusy(false);
    }
  }

  // ---- Main restaurant discovery fetch --------------------------------------
  useEffect(() => {
    const controller = new AbortController();
    fetchRestaurants(
      {
        query: debouncedQuery.trim() || undefined,
        city: activeCity || undefined,
        cuisine: cuisine || undefined,
        open_only: openOnly || undefined,
        compatible_only: compatibleOnly || undefined,
        max_eta_minutes: maxEta ?? undefined,
        min_rating: minRating ?? undefined,
        price_band: priceBand ?? undefined,
        limit: 25,
      },
      controller.signal,
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        setRestaurantsResult({ key: restaurantsKey, data, error: null });
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return;
        }
        setRestaurantsResult({
          key: restaurantsKey,
          data: null,
          error: getErrorMessage(err),
        });
      });
    return () => controller.abort();
  }, [
    activeCity,
    compatibleOnly,
    cuisine,
    debouncedQuery,
    handleUnauthorized,
    maxEta,
    minRating,
    openOnly,
    priceBand,
    restaurantsKey,
  ]);

  // ---- Popular open restaurants (top rated in the city) --------------------
  useEffect(() => {
    const controller = new AbortController();
    fetchRestaurants(
      {
        city: activeCity || undefined,
        open_only: true,
        min_rating: 4.2,
        limit: 25,
      },
      controller.signal,
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        const top = [...data.results]
          .sort((a, b) => {
            const diff = (b.rating ?? -1) - (a.rating ?? -1);
            return diff !== 0 ? diff : a.name.localeCompare(b.name);
          })
          .slice(0, 4);
        setPopularResult({
          key: popularKey,
          list: top,
          supported: data.city_supported !== false,
          error: null,
        });
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return;
        }
        setPopularResult({
          key: popularKey,
          list: [],
          supported: true,
          error: getErrorMessage(err),
        });
      });
    return () => controller.abort();
  }, [activeCity, handleUnauthorized, popularKey]);

  // ---- Recommended dishes for the active city -------------------------------
  useEffect(() => {
    const controller = new AbortController();
    fetchRecommendedDishes(
      { city: activeCity || undefined, limit: 8 },
      controller.signal,
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        setRecommendedResult({ key: recommendedKey, data, error: null });
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return;
        }
        setRecommendedResult({
          key: recommendedKey,
          data: null,
          error: getErrorMessage(err),
        });
      });
    return () => controller.abort();
  }, [activeCity, handleUnauthorized, recommendedKey]);

  // ---- Recently explored restaurants (stored as IDs, resolved live) --------
  useEffect(() => {
    const ids = recentKey ? recentKey.split(",").filter(Boolean) : [];
    if (ids.length === 0) return;
    const controller = new AbortController();
    Promise.allSettled(ids.map((id) => fetchMenu(id, {}, controller.signal))).then(
      (results) => {
        if (controller.signal.aborted) return;
        const list: RestaurantView[] = [];
        for (const result of results) {
          if (result.status === "fulfilled") {
            if (result.value.restaurant) list.push(result.value.restaurant);
          } else if (isUnauthorizedError(result.reason)) {
            handleUnauthorized();
            return;
          }
        }
        setRecentResult({ key: recentKey, list });
      },
    );
    return () => controller.abort();
  }, [recentKey, handleUnauthorized]);

  const cuisines = meta?.cuisines ?? [];
  const sortedRestaurants = useMemo(() => {
    const list = [...(restaurantsData?.results ?? [])];
    switch (sortBy) {
      case "rating":
        return list.sort(
          (a, b) =>
            (b.rating ?? -1) - (a.rating ?? -1) || a.name.localeCompare(b.name),
        );
      case "eta":
        return list.sort(
          (a, b) =>
            (a.min_safe_eta_minutes ?? Number.POSITIVE_INFINITY) -
              (b.min_safe_eta_minutes ?? Number.POSITIVE_INFINITY) ||
            a.name.localeCompare(b.name),
        );
      case "price_asc":
        return list.sort(
          (a, b) =>
            (a.price_band ?? Number.POSITIVE_INFINITY) -
              (b.price_band ?? Number.POSITIVE_INFINITY) || a.name.localeCompare(b.name),
        );
      case "price_desc":
        return list.sort(
          (a, b) => (b.price_band ?? -1) - (a.price_band ?? -1) || a.name.localeCompare(b.name),
        );
      case "name":
        return list.sort((a, b) => a.name.localeCompare(b.name));
      default:
        return list;
    }
  }, [restaurantsData, sortBy]);

  const activeFilterCount = [
    cuisine !== "",
    openOnly,
    compatibleOnly,
    minRating !== null,
    priceBand !== null,
    maxEta !== null,
  ].filter(Boolean).length;
  const hasQueryOrFilters = activeFilterCount > 0 || homeQuery.trim() !== "";

  function clearFilters() {
    setCuisine("");
    setOpenOnly(false);
    setCompatibleOnly(false);
    setMinRating(null);
    setPriceBand(null);
    setMaxEta(null);
  }

  function clearEverything() {
    clearFilters();
    setHomeQuery("");
    setSortBy("recommended");
  }

  function scrollToDiscover() {
    document.getElementById("discover")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function selectCuisine(next: string) {
    setCuisine((current) => (current === next ? "" : next));
    window.setTimeout(scrollToDiscover, 30);
  }

  const citySupported = restaurantsData?.city_supported !== false;
  const results = sortedRestaurants;
  const total = restaurantsData?.total;

  return (
    <div className="cg-container space-y-10 py-4 sm:space-y-14 sm:py-7">
      {/* Hero */}
      <section className="cg-hero-grid relative overflow-hidden rounded-[26px] border border-[#f7dede] bg-[#fff1ee] sm:rounded-[32px]">
        <div className="grid lg:grid-cols-[1.04fr_0.96fr]">
          <div className="relative z-10 flex flex-col justify-center px-5 py-7 sm:px-9 sm:py-10 lg:px-12 lg:py-12">
            <p className="cg-eyebrow flex items-center gap-2">
              <span aria-hidden="true" className="h-[3px] w-5 rounded-full bg-[#e23744]" />
              Your cravings. One intelligent Genie.
            </p>
            <h1 className="mt-3 font-display text-[38px] font-extrabold leading-[1.03] tracking-tight text-[#1c1c1c] sm:text-[52px] lg:text-[62px]">
              Good Food. Good Mood.
            </h1>
            <p className="mt-3.5 font-display text-[17px] font-bold text-[#2d2424] sm:text-xl">
              Real food from real kitchens, with a Genie that knows your plate.
            </p>
            <p className="mt-2.5 max-w-xl text-[15px] leading-relaxed text-[#6e5b5b] sm:text-base">
              Search honest menus, filter by what fits your diet and budget, or tell the Genie
              what you crave. Every check runs server-side, and nothing is ordered until you
              confirm.
            </p>

            <form
              onSubmit={(event) => {
                event.preventDefault();
                scrollToDiscover();
              }}
              className="mt-7 flex max-w-xl items-center gap-1.5 rounded-full border border-[#eddada] bg-white p-1.5 pl-3 shadow-[0_20px_45px_-30px_rgba(128,24,36,0.6)] transition-colors focus-within:border-[#e23744] focus-within:ring-4 focus-within:ring-[#e23744]/10"
            >
              <label htmlFor="hero-search" className="sr-only">
                Search dish, cuisine or restaurant
              </label>
              <SearchIcon className="h-5 w-5 shrink-0 text-[#a39292]" />
              <input
                id="hero-search"
                type="search"
                enterKeyHint="search"
                value={homeQuery}
                onChange={(event) => setHomeQuery(event.target.value)}
                placeholder="Search dishes, cuisines…"
                className="h-11 min-w-0 flex-1 bg-transparent px-2 text-base text-[#1c1c1c] placeholder:text-[#b3a2a2] focus:outline-none"
              />
              <button
                type="submit"
                className="cg-btn-primary min-h-11 shrink-0 px-5 text-[15px]"
              >
                Find food
              </button>
            </form>

            <div className="mt-6 flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() => openGenie()}
                className="cg-btn-primary min-h-12 px-6 py-3 text-base"
              >
                <SparklesIcon className="h-5 w-5" />
                Ask the Genie
              </button>
              <a href="#discover" className="cg-btn-secondary min-h-12 px-6 py-3 text-base">
                Browse restaurants
              </a>
            </div>

            <dl className="mt-8 grid max-w-lg grid-cols-3 gap-3">
              <div className="rounded-2xl border border-white/80 bg-white/80 px-3.5 py-3 backdrop-blur-sm">
                <dt className="font-display text-2xl font-extrabold leading-none text-[#1c1c1c] sm:text-3xl">
                  {meta ? meta.cities.length : "—"}
                </dt>
                <dd className="mt-1.5 text-xs font-medium leading-tight text-[#7d6a6a] sm:text-[13px]">
                  cities served
                </dd>
              </div>
              <div className="rounded-2xl border border-white/80 bg-white/80 px-3.5 py-3 backdrop-blur-sm">
                <dt className="font-display text-2xl font-extrabold leading-none text-[#1c1c1c] sm:text-3xl">
                  {meta ? meta.cuisines.length : "—"}
                </dt>
                <dd className="mt-1.5 text-xs font-medium leading-tight text-[#7d6a6a] sm:text-[13px]">
                  cuisines on the menu
                </dd>
              </div>
              <div className="rounded-2xl border border-white/80 bg-white/80 px-3.5 py-3 backdrop-blur-sm">
                <dt className="font-display text-2xl font-extrabold leading-none text-[#1c1c1c] sm:text-3xl">
                  ₹0
                </dt>
                <dd className="mt-1.5 text-xs font-medium leading-tight text-[#7d6a6a] sm:text-[13px]">
                  hidden fees or taxes
                </dd>
              </div>
            </dl>
          </div>

          <div className="relative min-h-[250px] overflow-hidden sm:min-h-[320px] lg:min-h-[460px]">
            <FoodImage
              src={HERO_IMAGE}
              alt="Representative photo of an Indian spread with naan, curries and rice"
              sizes="(max-width: 1024px) 100vw, 660px"
              priority
              className="object-cover"
            />
            <span className="absolute left-4 top-4 rounded-full bg-white/95 px-3.5 py-1.5 text-xs font-bold text-[#2d2424] shadow-sm">
              Representative photo
            </span>
            <div className="absolute inset-x-4 bottom-4 rounded-2xl border border-white/70 bg-white/95 p-4 shadow-[0_18px_35px_-22px_rgba(110,22,32,0.55)] sm:inset-x-auto sm:bottom-5 sm:left-5 sm:right-5">
              <p className="flex items-start gap-2 text-[13px] font-bold leading-snug text-[#1c1c1c] sm:text-sm">
                <ShieldIcon className="mt-0.5 h-[18px] w-[18px] shrink-0 text-emerald-600" />
                Diet, allergen and budget checks run server-side
              </p>
              <p className="mt-1.5 text-xs leading-relaxed text-[#7d6a6a]">
                Dataset prices only. No invented fees, no fake discounts — confirm before you
                order.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Cuisine tiles */}
      <section aria-labelledby="cuisine-heading">
        <SectionHeader
          eyebrow="Cravings by cuisine"
          title="What's on your mind?"
          subtitle="Pick a cuisine to jump straight to matching restaurants in your city."
          action={
            meta ? (
              <span className="hidden items-center gap-2 rounded-full border border-[#f1e1e1] bg-white px-4 py-2.5 text-[13px] font-semibold text-[#7d6a6a] sm:inline-flex">
                <span aria-hidden="true" className="h-2 w-2 rounded-full bg-[#e23744]" />
                {cuisines.length} cuisines in the dataset
              </span>
            ) : undefined
          }
        />
        <h2 id="cuisine-heading" className="sr-only">
          Browse by cuisine
        </h2>
        {meta ? (
          <div className="no-scrollbar -mx-4 mt-5 flex snap-x gap-3 overflow-x-auto px-4 pb-2 sm:mx-0 sm:grid sm:grid-cols-4 sm:gap-4 sm:overflow-visible sm:px-0 lg:grid-cols-8">
            {cuisines.map((item) => {
              const active = cuisine === item;
              return (
                <button
                  key={item}
                  type="button"
                  onClick={() => selectCuisine(item)}
                  aria-pressed={active}
                  aria-label={item}
                  className={`group flex min-w-[86px] shrink-0 snap-start flex-col items-center gap-2.5 rounded-2xl px-1 py-2 text-center transition-all duration-200 hover:-translate-y-0.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2 sm:min-w-0 sm:py-2.5 ${
                    active ? "text-[#c2232f]" : "text-[#2d2424] hover:text-[#c2232f]"
                  }`}
                >
                  <span
                    className={`relative block h-[78px] w-[78px] rounded-full border-2 bg-white p-[3px] transition-all duration-200 sm:h-[94px] sm:w-[94px] lg:h-[102px] lg:w-[102px] ${
                      active
                        ? "border-[#e23744] shadow-[0_18px_32px_-18px_rgba(226,55,68,0.9)]"
                        : "border-[#f7e7e7] group-hover:border-[#e23744]/45 group-hover:shadow-[0_18px_32px_-20px_rgba(128,24,36,0.55)]"
                    }`}
                  >
                    <span className="relative block h-full w-full overflow-hidden rounded-full bg-[#fff1f1]">
                      <FoodImage
                        src={cuisineImage(item)}
                        alt=""
                        sizes="104px"
                        className={`object-cover transition-transform duration-300 group-hover:scale-105 ${
                          active ? "scale-105" : ""
                        }`}
                      />
                    </span>
                  </span>
                  <span className="line-clamp-2 break-words text-[13px] font-bold leading-tight sm:text-[15px]">
                    {item}
                  </span>
                </button>
              );
            })}
          </div>
        ) : metaError ? (
          <p className="mt-4 rounded-2xl border border-[#f1e1e1] bg-white px-4 py-3 text-sm text-[#7d6a6a]">
            Cuisine shortcuts couldn&apos;t load right now. You can still search and filter
            restaurants below.
          </p>
        ) : (
          <div
            className="no-scrollbar -mx-4 mt-4 flex gap-3 overflow-hidden px-4 sm:mx-0 sm:grid sm:grid-cols-4 sm:gap-4 sm:px-0 lg:grid-cols-8"
            role="status"
            aria-label="Loading cuisines"
          >
            {Array.from({ length: 8 }).map((_, index) => (
              <div key={index} className="flex min-w-[80px] shrink-0 flex-col items-center gap-2.5 p-2 sm:min-w-0">
                <div className="cg-skeleton h-[74px] w-[74px] rounded-full sm:h-[92px] sm:w-[92px] lg:h-[102px] lg:w-[102px]" />
                <div className="cg-skeleton h-3 w-14" />
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Your usuals — preference memory / reorder */}
      {prefs && prefs.total_orders > 0 ? (
        <section aria-labelledby="usuals-heading" className="cg-card overflow-hidden">
          <div className="flex flex-col gap-4 p-4 sm:p-6 lg:flex-row lg:items-center lg:justify-between lg:gap-6">
            <div className="flex min-w-0 items-start gap-4">
              <span className="hidden h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744] sm:flex">
                <SparklesIcon className="h-6 w-6" />
              </span>
              <div className="min-w-0">
                <p className="cg-eyebrow flex items-center gap-1.5">
                  <SparklesIcon className="h-4 w-4 sm:hidden" />
                  Preference memory
                </p>
                <h2
                  id="usuals-heading"
                  className="mt-1.5 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c] sm:text-[28px]"
                >
                  Your usuals
                </h2>
                <p className="mt-1.5 text-[15px] leading-relaxed text-[#7d6a6a]">
                  Built from {prefs.total_orders} past{" "}
                  {prefs.total_orders === 1 ? "order" : "orders"}.
                  {prefs.favorite_restaurant ? (
                    <>
                      {" "}
                      Favorite kitchen:{" "}
                      <Link
                        href={`/restaurant/${prefs.favorite_restaurant.id}`}
                        className="font-semibold text-[#c2232f] underline underline-offset-2"
                      >
                        {prefs.favorite_restaurant.name}
                      </Link>{" "}
                      ({prefs.favorite_restaurant.order_count}×)
                    </>
                  ) : null}
                  {prefs.favorite_dish ? (
                    <>
                      {" "}
                      · Top dish: {prefs.favorite_dish.name} (
                      {prefs.favorite_dish.times_ordered}×)
                    </>
                  ) : null}
                </p>
                {prefs.usual_items.length > 0 ? (
                  <ul className="mt-3.5 flex flex-wrap gap-2">
                    {prefs.usual_items.map((item) => (
                      <li
                        key={`${item.dish_id}-${item.restaurant_id}`}
                        className="inline-flex items-center gap-1.5 rounded-full border border-[#f1e1e1] bg-[#fff8f8] px-3 py-1.5 text-[13px] font-semibold text-[#453535]"
                      >
                        <span>
                          {item.quantity} × {item.name}
                        </span>
                        {item.unit_price !== null ? (
                          <span className="tabular-nums text-[#918080]">
                            {formatRupees(item.unit_price)}
                          </span>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {prefs.favorite_restaurant && !prefs.favorite_restaurant.is_open ? (
                  <p className="mt-2 flex items-start gap-1.5 text-xs leading-relaxed text-amber-800">
                    <AlertTriangleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    {prefs.favorite_restaurant.name} is currently closed — reordering is
                    blocked until it reopens.
                  </p>
                ) : null}
                {reorderError ? (
                  <p role="alert" className="mt-2 text-xs font-medium text-rose-700">
                    {reorderError}
                  </p>
                ) : null}
                {replacePrompt ? (
                  <div
                    role="group"
                    aria-label="Replace cart confirmation"
                    className="mt-3 rounded-2xl border border-amber-200 bg-amber-50 px-3.5 py-3 text-xs leading-relaxed text-amber-950"
                  >
                    <p className="font-semibold">{replacePrompt}</p>
                    <div className="mt-2.5 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={reorderBusy}
                        onClick={() => void runReorder(true)}
                        className="cg-btn-primary px-3.5 py-1.5 text-xs"
                      >
                        Replace cart &amp; reorder
                      </button>
                      <button
                        type="button"
                        disabled={reorderBusy}
                        onClick={() => setReplacePrompt(null)}
                        className="cg-btn-secondary px-3.5 py-1.5 text-xs"
                      >
                        Keep current cart
                      </button>
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2.5">
              <button
                type="button"
                disabled={reorderBusy || prefs.usual_items.length === 0}
                onClick={() => void runReorder(false)}
                className="cg-btn-primary"
              >
                {reorderBusy ? (
                  <Spinner className="h-4 w-4" />
                ) : (
                  <RepeatIcon className="h-[18px] w-[18px]" />
                )}
                {reorderBusy ? "Reordering…" : "Reorder usual"}
              </button>
              <button
                type="button"
                disabled={reorderBusy}
                onClick={() => openGenie("Reorder my usual")}
                className="cg-btn-secondary"
              >
                <SparklesIcon className="h-[18px] w-[18px] text-[#e23744]" />
                Reorder with Genie
              </button>
            </div>
          </div>
        </section>
      ) : null}

      {/* Discovery */}
      <section id="discover" aria-labelledby="discover-heading" className="scroll-mt-36 lg:scroll-mt-[168px] xl:scroll-mt-24">
        <SectionHeader
          eyebrow="Discover"
          title="Find your next meal"
          subtitle={`Search real restaurants${
            activeCity ? ` in ${activeCity}` : ""
          }, then filter by cuisine, rating, price band and ETA.`}
        />
        <h2 id="discover-heading" className="sr-only">
          Restaurant discovery
        </h2>

        <div className="mt-6 rounded-[24px] border border-[#f2e2e2] bg-white p-4 shadow-[0_22px_48px_-38px_rgba(128,24,36,0.55)] sm:p-5">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
            <div className="relative min-w-0 flex-1">
              <label htmlFor="home-search" className="sr-only">
                Search restaurants, cuisines or dishes
              </label>
              <SearchIcon className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-[#a39292]" />
              <input
                id="home-search"
                type="search"
                enterKeyHint="search"
                value={homeQuery}
                onChange={(event) => setHomeQuery(event.target.value)}
                placeholder="Search dishes, cuisines…"
                className="h-14 w-full rounded-2xl border border-[#eddada] bg-[#fffafa] pl-12 pr-12 text-base text-[#1c1c1c] placeholder:text-[#b3a2a2] transition-colors hover:border-[#e2caca] focus:border-[#e23744] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#e23744]/10"
              />
              {homeQuery ? (
                <button
                  type="button"
                  onClick={() => setHomeQuery("")}
                  aria-label="Clear search"
                  className="absolute right-1.5 top-1/2 inline-flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full text-[#918080] transition-colors hover:bg-[#fff1f1] hover:text-[#1c1c1c] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                >
                  <XIcon className="h-[18px] w-[18px]" />
                </button>
              ) : null}
            </div>
            <div className="flex items-center gap-2.5">
              <label
                htmlFor="home-sort"
                className="shrink-0 text-sm font-bold text-[#7d6a6a]"
              >
                Sort by
              </label>
              <div className="relative min-w-0 flex-1 sm:w-56 sm:flex-none">
                <select
                  id="home-sort"
                  value={sortBy}
                  onChange={(event) => setSortBy(event.target.value as SortKey)}
                  className="h-14 w-full appearance-none rounded-2xl border border-[#eddada] bg-white pl-4 pr-10 text-[15px] font-semibold text-[#2d2424] transition-colors hover:border-[#e2caca] focus:border-[#e23744] focus:outline-none focus:ring-4 focus:ring-[#e23744]/10"
                >
                  <option value="recommended">Recommended</option>
                  <option value="rating">Top rated</option>
                  <option value="eta">Fastest ETA</option>
                  <option value="price_asc">Price band: low to high</option>
                  <option value="price_desc">Price band: high to low</option>
                  <option value="name">Name A–Z</option>
                </select>
                <ChevronDownIcon className="pointer-events-none absolute right-3.5 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-[#918080]" />
              </div>
            </div>
          </div>

          <div className="mt-4 space-y-3 border-t border-[#f8eded] pt-4">
            <div
              className="no-scrollbar -mx-0.5 flex gap-2 overflow-x-auto px-0.5 py-0.5"
              role="group"
              aria-label="Filter by cuisine"
            >
              <button
                type="button"
                aria-pressed={cuisine === ""}
                onClick={() => setCuisine("")}
                className={`cg-chip shrink-0 ${cuisine === "" ? "cg-chip-active" : ""}`}
              >
                All cuisines
              </button>
              {cuisines.map((item) => (
                <button
                  key={item}
                  type="button"
                  aria-pressed={cuisine === item}
                  onClick={() => setCuisine((current) => (current === item ? "" : item))}
                  className={`cg-chip shrink-0 ${cuisine === item ? "cg-chip-active" : ""}`}
                >
                  {item}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                aria-pressed={openOnly}
                onClick={() => setOpenOnly((value) => !value)}
                className={`cg-chip ${openOnly ? "cg-chip-active" : ""}`}
              >
                <ClockIcon className="h-4 w-4" />
                Open now
              </button>
              <button
                type="button"
                aria-pressed={compatibleOnly}
                onClick={() => setCompatibleOnly((value) => !value)}
                className={`cg-chip ${compatibleOnly ? "cg-chip-active" : ""}`}
              >
                <ShieldIcon className="h-4 w-4" />
                Fits my profile
              </button>
              <FilterSelect
                label="Minimum rating"
                value={minRating === null ? "" : String(minRating)}
                onChange={(value) => setMinRating(value === "" ? null : Number(value))}
              >
                <option value="">Any rating</option>
                <option value="4">4.0+</option>
                <option value="4.3">4.3+</option>
                <option value="4.5">4.5+</option>
              </FilterSelect>
              <FilterSelect
                label="Price band"
                value={priceBand === null ? "" : String(priceBand)}
                onChange={(value) => setPriceBand(value === "" ? null : Number(value))}
              >
                <option value="">Any price</option>
                <option value="1">₹ (budget)</option>
                <option value="2">₹₹ (mid)</option>
                <option value="3">₹₹₹ (premium)</option>
              </FilterSelect>
              <FilterSelect
                label="Maximum ETA"
                value={maxEta === null ? "" : String(maxEta)}
                onChange={(value) => setMaxEta(value === "" ? null : Number(value))}
              >
                <option value="">Any ETA</option>
                <option value="30">Up to 30 min</option>
                <option value="45">Up to 45 min</option>
                <option value="60">Up to 60 min</option>
              </FilterSelect>
              {activeFilterCount > 0 ? (
                <button
                  type="button"
                  onClick={clearFilters}
                  className="min-h-10 rounded-full px-3 py-2.5 text-[13px] font-bold text-[#c2232f] underline-offset-2 transition-colors hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
                >
                  Clear filters ({activeFilterCount})
                </button>
              ) : null}
            </div>
          </div>
        </div>

        {restaurantsError ? (
          <ErrorCard
            message={restaurantsError}
            onRetry={() => setRestaurantsReload((value) => value + 1)}
          />
        ) : restaurantsLoading && !restaurantsData ? (
          <RestaurantGridSkeleton />
        ) : !citySupported ? (
          <UnsupportedCityCard
            city={activeCity}
            supportedCities={restaurantsData?.supported_cities ?? meta?.cities ?? []}
            onPick={(nextCity) => void switchToSupportedCity(nextCity)}
          />
        ) : (
          <>
            <div className="mt-6 flex flex-wrap items-center justify-between gap-2">
              <p className="text-[15px] font-semibold text-[#5c4b4b]" role="status">
                {restaurantsLoading
                  ? "Updating results…"
                  : total !== null && total !== undefined && total > results.length
                    ? `Showing ${results.length} of ${pluralize(total, "restaurant")}${
                        activeCity ? ` in ${activeCity}` : ""
                      }`
                    : `${pluralize(results.length, "restaurant")}${
                        activeCity ? ` in ${activeCity}` : ""
                      }`}
              </p>
              {restaurantsData?.note ? (
                <p className="text-[13px] text-[#a39292]">{restaurantsData.note}</p>
              ) : null}
            </div>

            {results.length === 0 ? (
              <div className="mt-5 flex flex-col items-center rounded-[24px] border border-dashed border-[#e6d2d2] bg-white px-5 py-12 text-center">
                <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
                  <SearchIcon className="h-7 w-7" />
                </span>
                <h3 className="mt-4 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c]">
                  No restaurants matched
                </h3>
                <p className="mt-2 max-w-md text-[15px] leading-relaxed text-[#7d6a6a]">
                  Some cuisines or combinations simply aren&apos;t available in every city in
                  the dataset. Try removing a filter or searching for something else.
                </p>
                <div className="mt-6 flex flex-wrap justify-center gap-2.5">
                  {hasQueryOrFilters ? (
                    <button
                      type="button"
                      onClick={clearEverything}
                      className="cg-btn-secondary"
                    >
                      Clear search &amp; filters
                    </button>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => openGenie(`Show restaurants in ${activeCity || "Pune"}`)}
                    className="cg-btn-primary"
                  >
                    <SparklesIcon className="h-[18px] w-[18px]" />
                    Ask the Genie
                  </button>
                </div>
              </div>
            ) : (
              <div
                className={`mt-5 grid gap-4 transition-opacity sm:grid-cols-2 sm:gap-5 lg:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5 ${
                  restaurantsLoading ? "opacity-60" : "opacity-100"
                }`}
                aria-busy={restaurantsLoading}
              >
                {results.map((restaurant) => (
                  <RestaurantCard key={restaurant.id || restaurant.name} restaurant={restaurant} />
                ))}
              </div>
            )}

            {total !== null &&
            total !== undefined &&
            total > results.length &&
            results.length > 0 ? (
              <p className="mt-4 text-[13px] leading-relaxed text-[#918080]">
                Showing the first {results.length} of {total} matches. Add a filter to narrow
                things down.
              </p>
            ) : null}
          </>
        )}
      </section>

      {/* Popular restaurants */}
      {popularSupported && restaurantsData?.city_supported !== false ? (
        <section aria-labelledby="popular-heading">
          <SectionHeader
            eyebrow="Top rated"
            title={`Popular in ${activeCity || "your city"}`}
            subtitle="Open restaurants with the highest ratings in the dataset."
            action={
              <button
                type="button"
                onClick={() => {
                  clearEverything();
                  window.setTimeout(scrollToDiscover, 30);
                }}
                className="cg-btn-ghost"
              >
                Browse all
                <ArrowRightIcon className="h-[18px] w-[18px]" />
              </button>
            }
          />
          <h2 id="popular-heading" className="sr-only">
            Popular restaurants
          </h2>
          {popularError ? (
            <ErrorCard
              message={popularError}
              compact
              onRetry={() => setPopularReload((value) => value + 1)}
            />
          ) : popularLoading ? (
            <div
              className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4"
              role="status"
              aria-label="Loading popular restaurants"
            >
              {Array.from({ length: 4 }).map((_, index) => (
                <div key={index} className="cg-card overflow-hidden">
                  <div className="cg-skeleton aspect-[16/10] w-full rounded-none" />
                  <div className="space-y-2.5 p-4">
                    <div className="cg-skeleton h-5 w-3/4" />
                    <div className="cg-skeleton h-3.5 w-1/2" />
                    <div className="cg-skeleton h-3.5 w-full" />
                  </div>
                </div>
              ))}
            </div>
          ) : popular.length === 0 ? (
            <p className="mt-4 rounded-2xl border border-[#f1e1e1] bg-white px-5 py-4 text-[15px] text-[#7d6a6a]">
              No open restaurants to feature in {activeCity || "this city"} right now. Try
              removing filters in Discover or switching cities.
            </p>
          ) : (
            <div className="mt-5 grid gap-4 sm:grid-cols-2 sm:gap-5 lg:grid-cols-4">
              {popular.map((restaurant) => (
                <RestaurantCard
                  key={restaurant.id || restaurant.name}
                  restaurant={restaurant}
                />
              ))}
            </div>
          )}
        </section>
      ) : null}

      {/* Recommended dishes */}
      {recommended?.city_supported !== false ? (
        <section aria-labelledby="recommended-heading">
          <SectionHeader
            eyebrow="Picked for your profile"
            title={`Dishes that fit you${activeCity ? ` in ${activeCity}` : ""}`}
            subtitle="Checked against your saved diet and allergens by the server. Photos are representative."
            action={
              <Link href="/offers" className="cg-btn-ghost">
                Value picks
                <ArrowRightIcon className="h-[18px] w-[18px]" />
              </Link>
            }
          />
          <h2 id="recommended-heading" className="sr-only">
            Recommended dishes
          </h2>
          {recommendedError ? (
            <ErrorCard
              message={recommendedError}
              compact
              onRetry={() => setRecommendedReload((value) => value + 1)}
            />
          ) : recommendedLoading && !recommended ? (
            <DishGridSkeleton />
          ) : recommended && recommended.results.length > 0 ? (
            <div className="mt-5 grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-4">
              {recommended.results.map((dish) => (
                <DishCard key={dish.id} dish={dish} />
              ))}
            </div>
          ) : (
            <p className="mt-4 rounded-2xl border border-[#f1e1e1] bg-white px-5 py-4 text-[15px] leading-relaxed text-[#7d6a6a]">
              No recommended dishes matched your profile in {activeCity || "this city"} right
              now. You can still browse menus directly, or review your diet and allergen
              settings in{" "}
              <Link
                href="/profile"
                className="font-semibold text-[#c2232f] underline underline-offset-2"
              >
                Profile
              </Link>
              .
            </p>
          )}
        </section>
      ) : null}

      {/* Honest offers / value */}
      <section
        aria-labelledby="value-heading"
        className="cg-hero-grid relative overflow-hidden rounded-[26px] border border-[#f7dede] bg-[#fff5f2] sm:rounded-[32px]"
      >
        <div className="grid gap-6 p-5 sm:p-8 lg:grid-cols-[1.02fr_1fr] lg:items-center lg:gap-10 lg:p-10">
          <div>
            <p className="cg-eyebrow flex items-center gap-2">
              <span aria-hidden="true" className="h-[3px] w-5 rounded-full bg-[#e23744]" />
              Honest value
            </p>
            <h2
              id="value-heading"
              className="mt-2.5 font-display text-[28px] font-extrabold leading-tight tracking-tight text-[#1c1c1c] sm:text-[38px]"
            >
              Real prices. No invented discounts.
            </h2>
            <p className="mt-3 max-w-xl text-[15px] leading-relaxed text-[#6e5b5b] sm:text-base">
              CraveGenie doesn&apos;t run promo codes or make up percentage-off banners. What
              you see is the dataset price, and the total is simply the sum of your items.
            </p>
            <Link href="/offers" className="cg-btn-primary mt-6 min-h-12 px-6 text-base">
              <TagIcon className="h-[18px] w-[18px]" />
              Explore offers &amp; value picks
            </Link>
          </div>
          <ul className="grid gap-3.5 sm:grid-cols-3">
            <li className="rounded-2xl border border-[#f1e1e1] bg-white p-5 shadow-[0_16px_34px_-28px_rgba(128,24,36,0.5)]">
              <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 ring-1 ring-inset ring-emerald-100">
                <CheckCircleIcon className="h-[22px] w-[22px]" />
              </span>
              <p className="mt-3.5 text-base font-bold text-[#1c1c1c]">Total = subtotal</p>
              <p className="mt-1.5 text-[13px] leading-relaxed text-[#7d6a6a]">
                No hidden delivery fee, packaging charge or tax is added by the app.
              </p>
            </li>
            <li className="rounded-2xl border border-[#f1e1e1] bg-white p-5 shadow-[0_16px_34px_-28px_rgba(128,24,36,0.5)]">
              <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744] ring-1 ring-inset ring-[#f7d5d8]">
                <WalletIcon className="h-[22px] w-[22px]" />
              </span>
              <p className="mt-3.5 text-base font-bold text-[#1c1c1c]">Budget guard</p>
              <p className="mt-1.5 text-[13px] leading-relaxed text-[#7d6a6a]">
                Your budget cap is enforced on cart changes, previews and orders.
              </p>
            </li>
            <li className="rounded-2xl border border-[#f1e1e1] bg-white p-5 shadow-[0_16px_34px_-28px_rgba(128,24,36,0.5)]">
              <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744] ring-1 ring-inset ring-[#f7d5d8]">
                <ShieldIcon className="h-[22px] w-[22px]" />
              </span>
              <p className="mt-3.5 text-base font-bold text-[#1c1c1c]">Double-checked</p>
              <p className="mt-1.5 text-[13px] leading-relaxed text-[#7d6a6a]">
                Orders above ₹2,000 need a second explicit confirmation.
              </p>
            </li>
          </ul>
        </div>
      </section>

      {/* Recently explored */}
      {(recentLoading || recentRestaurants.length > 0) && (
        <section aria-labelledby="recent-heading">
          <SectionHeader
            eyebrow="Pick up where you left off"
            title="Recently explored"
            subtitle="Restaurants you opened on this device. Only restaurant IDs are stored locally."
          />
          <h2 id="recent-heading" className="sr-only">
            Recently explored restaurants
          </h2>
          {recentLoading && recentRestaurants.length === 0 ? (
            <div
              className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4"
              role="status"
              aria-label="Loading recently explored restaurants"
            >
              {Array.from({ length: 4 }).map((_, index) => (
                <div key={index} className="cg-card overflow-hidden">
                  <div className="cg-skeleton aspect-[16/10] w-full rounded-none" />
                  <div className="space-y-2.5 p-4">
                    <div className="cg-skeleton h-5 w-3/4" />
                    <div className="cg-skeleton h-3.5 w-1/2" />
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="mt-5 grid gap-4 sm:grid-cols-2 sm:gap-5 lg:grid-cols-4">
              {recentRestaurants.slice(0, 4).map((restaurant) => (
                <RestaurantCard key={restaurant.id} restaurant={restaurant} />
              ))}
            </div>
          )}
        </section>
      )}

      {/* Tiny honest footnote */}
      <p className="flex items-start gap-3 rounded-2xl border border-[#f1e1e1] bg-white px-5 py-4 text-[13px] leading-relaxed text-[#7d6a6a]">
        <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0 text-amber-600" />
        <span>
          Allergen data is dataset-declared only. Dishes with no declared allergens are{" "}
          <span className="font-semibold text-[#1c1c1c]">unknown, not allergen-free</span>.
          Ratings, ETA and price band come straight from the dataset; food photos are
          representative.
        </span>
      </p>
    </div>
  );
}
