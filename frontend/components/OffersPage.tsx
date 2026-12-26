"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import {
  fetchRecommendedDishes,
  fetchRestaurants,
  getErrorMessage,
  isAbort,
  isUnauthorizedError,
  updateMe,
} from "@/lib/api";
import { formatRupees } from "@/lib/format";
import type {
  RecommendedDishesData,
  RestaurantListData,
} from "@/lib/types";
import { useApp } from "./AppProvider";
import DishCard from "./DishCard";
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  MapPinIcon,
  ReceiptIcon,
  ShieldIcon,
  SparklesIcon,
  StoreIcon,
  TagIcon,
  UtensilsIcon,
  WalletIcon,
} from "./Icons";
import RestaurantCard from "./RestaurantCard";
import { SectionHeader } from "./ui";

function CardGridSkeleton({ count = 4 }: { count?: number }) {
  return (
    <div
      className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4"
      role="status"
      aria-label="Loading value picks"
    >
      {Array.from({ length: count }).map((_, index) => (
        <div key={index} className="cg-card overflow-hidden">
          <div className="cg-skeleton aspect-[16/10] w-full rounded-none" />
          <div className="space-y-2.5 p-4">
            <div className="cg-skeleton h-5 w-3/4" />
            <div className="cg-skeleton h-3.5 w-1/2" />
            <div className="cg-skeleton h-3.5 w-full" />
          </div>
        </div>
      ))}
      <span className="sr-only">Loading value picks…</span>
    </div>
  );
}

function ErrorNotice({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  return (
    <div
      role="alert"
      className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-4 text-[15px] text-rose-800"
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

function UnsupportedCityNotice({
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
            We don&apos;t have value picks for {city || "that city"} yet
          </h3>
          <p className="mt-1.5 text-[15px] leading-relaxed text-amber-900">
            Menus are only available in the cities covered by the dataset. We won&apos;t
            invent restaurants or discounts to fill the gap.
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

export default function OffersPage() {
  const {
    selectedCity,
    profile,
    meta,
    setSelectedCity,
    openGenie,
    handleUnauthorized,
    updateProfileState,
    pushToast,
  } = useApp();
  const activeCity = (selectedCity || profile?.city || "").trim();

  const [citySwitchPending, setCitySwitchPending] = useState(false);

  // Picking a supported city in the notice is an explicit city change. If the profile
  // city is outside the dataset and no coordinates are saved, save the chosen city so
  // the server can resolve a city-centre ETA fallback instead of returning 422.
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

  const [restaurantsReload, setRestaurantsReload] = useState(0);
  const restaurantsKey = JSON.stringify([activeCity, restaurantsReload]);
  const [restaurantsResult, setRestaurantsResult] = useState<{
    key: string;
    data: RestaurantListData | null;
    error: string | null;
  } | null>(null);
  const restaurantsReady = restaurantsResult?.key === restaurantsKey;
  const restaurantsData = restaurantsReady ? restaurantsResult.data : null;
  const restaurantsError = restaurantsReady ? restaurantsResult.error : null;
  const restaurantsLoading = !restaurantsReady;

  const [dishesReload, setDishesReload] = useState(0);
  const dishesKey = JSON.stringify([activeCity, dishesReload]);
  const [dishesResult, setDishesResult] = useState<{
    key: string;
    data: RecommendedDishesData | null;
    error: string | null;
  } | null>(null);
  const dishesReady = dishesResult?.key === dishesKey;
  const dishesData = dishesReady ? dishesResult.data : null;
  const dishesError = dishesReady ? dishesResult.error : null;
  const dishesLoading = !dishesReady;

  useEffect(() => {
    const controller = new AbortController();
    fetchRestaurants(
      {
        city: activeCity || undefined,
        price_band: 1,
        open_only: true,
        limit: 8,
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
  }, [activeCity, restaurantsKey, handleUnauthorized]);

  useEffect(() => {
    const controller = new AbortController();
    fetchRecommendedDishes(
      { city: activeCity || undefined, max_price: 200, limit: 8 },
      controller.signal,
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        setDishesResult({ key: dishesKey, data, error: null });
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return;
        }
        setDishesResult({
          key: dishesKey,
          data: null,
          error: getErrorMessage(err),
        });
      });
    return () => controller.abort();
  }, [activeCity, dishesKey, handleUnauthorized]);

  const valueRestaurants = useMemo(() => {
    const list = [...(restaurantsData?.results ?? [])];
    return list.sort((a, b) => {
      const diff = (b.rating ?? -1) - (a.rating ?? -1);
      return diff !== 0 ? diff : a.name.localeCompare(b.name);
    });
  }, [restaurantsData]);

  const valueDishes = useMemo(() => {
    const list = [...(dishesData?.results ?? [])];
    return list.sort((a, b) => {
      const diff = (a.price ?? Number.POSITIVE_INFINITY) - (b.price ?? Number.POSITIVE_INFINITY);
      return diff !== 0 ? diff : a.name.localeCompare(b.name);
    });
  }, [dishesData]);

  const cityUnsupported =
    restaurantsData?.city_supported === false || dishesData?.city_supported === false;
  const supportedCities =
    restaurantsData?.supported_cities?.length
      ? restaurantsData.supported_cities
      : dishesData?.supported_cities?.length
        ? dishesData.supported_cities
        : (meta?.cities ?? []);

  const pillars = [
    {
      icon: <ReceiptIcon className="h-5 w-5" />,
      title: "Total = subtotal",
      body: "The dataset defines no delivery fee, packaging charge or tax, so CraveGenie adds none. Your total is simply the sum of item prices.",
    },
    {
      icon: <TagIcon className="h-5 w-5" />,
      title: "No invented promo codes",
      body: "We don't publish fake discount codes or crossed-out prices. What you see is the real dataset price for every dish.",
    },
    {
      icon: <WalletIcon className="h-5 w-5" />,
      title: "A budget cap that's enforced",
      body: "Set an order budget in Profile and the server blocks cart changes, previews and orders that exceed it.",
    },
    {
      icon: <ShieldIcon className="h-5 w-5" />,
      title: "High-value double check",
      body: `Orders strictly above ${formatRupees(2000)} need a second explicit confirmation before they are placed.`,
    },
  ];

  return (
    <div className="cg-container space-y-10 py-4 sm:space-y-14 sm:py-7">
      {/* Header */}
      <section className="cg-hero-grid relative overflow-hidden rounded-[26px] border border-[#f7dede] bg-[#fff1ee] sm:rounded-[32px]">
        <div className="grid gap-6 p-5 sm:p-8 lg:grid-cols-[1.1fr_0.9fr] lg:items-center lg:gap-10 lg:p-10">
          <div>
            <p className="cg-eyebrow flex items-center gap-2">
              <span aria-hidden="true" className="h-[3px] w-5 rounded-full bg-[#e23744]" />
              Offers &amp; value
            </p>
            <h1 className="mt-3 font-display text-[36px] font-extrabold leading-[1.05] tracking-tight text-[#1c1c1c] sm:text-[48px] lg:text-[54px]">
              Honest value. No invented discounts.
            </h1>
            <p className="mt-4 max-w-xl text-[15px] leading-relaxed text-[#6e5b5b] sm:text-base">
              CraveGenie doesn&apos;t run promo codes or make up percentage-off banners.
              Instead, we show you real budget-friendly restaurants and dishes from the
              dataset, with every price taken exactly as listed.
            </p>
            <div className="mt-7 flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() =>
                  openGenie(
                    "Find me a value pick under my budget that fits my diet and allergens",
                  )
                }
                className="cg-btn-primary min-h-12 px-6 py-3 text-base"
              >
                <SparklesIcon className="h-5 w-5" />
                Ask the Genie for a value pick
              </button>
              <Link href="/" className="cg-btn-secondary min-h-12 px-6 py-3 text-base">
                Browse all restaurants
                <ArrowRightIcon className="h-[18px] w-[18px]" />
              </Link>
            </div>
          </div>

          <ul className="grid gap-3.5 sm:grid-cols-2">
            {pillars.map((pillar) => (
              <li
                key={pillar.title}
                className="rounded-2xl border border-[#f1e1e1] bg-white p-5 shadow-[0_16px_34px_-28px_rgba(128,24,36,0.5)]"
              >
                <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744] ring-1 ring-inset ring-[#f7d5d8]">
                  {pillar.icon}
                </span>
                <p className="mt-3 text-base font-bold text-[#1c1c1c]">{pillar.title}</p>
                <p className="mt-1.5 text-[13px] leading-relaxed text-[#7d6a6a]">{pillar.body}</p>
              </li>
            ))}
          </ul>
        </div>
      </section>

      {cityUnsupported && !restaurantsLoading && !dishesLoading ? (
        <section aria-label="Unsupported city">
          <UnsupportedCityNotice
            city={activeCity}
            supportedCities={supportedCities}
            onPick={(nextCity) => void switchToSupportedCity(nextCity)}
          />
          <p className="mt-4 flex items-start gap-2.5 rounded-2xl border border-[#f1e1e1] bg-white px-4 py-3.5 text-[13px] leading-relaxed text-[#7d6a6a]">
            <SparklesIcon className="mt-0.5 h-[18px] w-[18px] shrink-0 text-[#e23744]" />
            <span>
              You can still ask the Genie about supported cities or browse cuisines on the
              home page. Nothing is fabricated for cities outside the dataset.
            </span>
          </p>
        </section>
      ) : (
        <>
          {/* Budget-friendly restaurants */}
          <section aria-labelledby="value-restaurants-heading">
            <SectionHeader
              eyebrow="Price band ₹ · budget-friendly"
              title={`Value restaurants${activeCity ? ` in ${activeCity}` : ""}`}
              subtitle="Open restaurants in the dataset marked with price band 1. The dataset has no rupee thresholds for bands, so we show it only as ₹."
            />
            <h2 id="value-restaurants-heading" className="sr-only">
              Budget-friendly restaurants
            </h2>

            {restaurantsError ? (
              <ErrorNotice
                message={restaurantsError}
                onRetry={() => setRestaurantsReload((value) => value + 1)}
              />
            ) : restaurantsLoading ? (
              <CardGridSkeleton />
            ) : restaurantsData?.city_supported === false ? (
              <UnsupportedCityNotice
                city={activeCity}
                supportedCities={supportedCities}
                onPick={(nextCity) => void switchToSupportedCity(nextCity)}
              />
            ) : valueRestaurants.length === 0 ? (
              <div className="mt-4 flex flex-col items-center rounded-3xl border border-dashed border-[#e6d2d2] bg-white px-5 py-12 text-center">
                <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
                  <StoreIcon className="h-7 w-7" />
                </span>
                <h3 className="mt-4 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c]">
                  No price-band-1 restaurants here right now
                </h3>
                <p className="mt-2 max-w-md text-[15px] leading-relaxed text-[#7d6a6a]">
                  None of the open restaurants in {activeCity || "this city"} are marked with
                  price band 1 in the dataset. You can still browse every open restaurant
                  and sort by price band on the home page.
                </p>
                <Link href="/" className="cg-btn-primary mt-6">
                  Browse restaurants
                </Link>
              </div>
            ) : (
              <div className="mt-4 grid gap-4 sm:grid-cols-2 sm:gap-5 lg:grid-cols-4">
                {valueRestaurants.map((restaurant) => (
                  <RestaurantCard
                    key={restaurant.id || restaurant.name}
                    restaurant={restaurant}
                  />
                ))}
              </div>
            )}
          </section>

          {/* Recommended dishes under ₹200 */}
          <section aria-labelledby="value-dishes-heading">
            <SectionHeader
              eyebrow="Small price, real food"
              title="Dishes under ₹200"
              subtitle="Recommended dishes that fit your saved diet and declared allergens, each priced at ₹200 or less in the dataset."
              action={
                <Link href="/" className="cg-btn-ghost">
                  Browse menus
                  <ArrowRightIcon className="h-[18px] w-[18px]" />
                </Link>
              }
            />
            <h2 id="value-dishes-heading" className="sr-only">
              Dishes under ₹200
            </h2>

            {dishesError ? (
              <ErrorNotice
                message={dishesError}
                onRetry={() => setDishesReload((value) => value + 1)}
              />
            ) : dishesLoading ? (
              <CardGridSkeleton />
            ) : dishesData?.city_supported === false ? (
              <p className="mt-4 rounded-2xl border border-amber-200 bg-amber-50 px-5 py-4 text-[15px] leading-relaxed text-amber-900">
                Value dishes are only available in cities covered by the dataset. Switch to
                a supported city above to see them.
              </p>
            ) : valueDishes.length === 0 ? (
              <div className="mt-4 flex flex-col items-center rounded-3xl border border-dashed border-[#e6d2d2] bg-white px-5 py-12 text-center">
                <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
                  <UtensilsIcon className="h-7 w-7" />
                </span>
                <h3 className="mt-4 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c]">
                  No dishes under ₹200 matched your profile
                </h3>
                <p className="mt-2 max-w-md text-[15px] leading-relaxed text-[#7d6a6a]">
                  Nothing in {activeCity || "this city"} under ₹200 fits your saved diet and
                  allergens right now. Review your settings in{" "}
                  <Link
                    href="/profile"
                    className="font-semibold text-[#c2232f] underline underline-offset-2"
                  >
                    Profile
                  </Link>{" "}
                  or browse a restaurant menu for other prices.
                </p>
                <Link href="/" className="cg-btn-primary mt-6">
                  Browse restaurants
                </Link>
              </div>
            ) : (
              <div className="mt-4 grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-4">
                {valueDishes.map((dish) => (
                  <DishCard key={dish.id} dish={dish} />
                ))}
              </div>
            )}
          </section>
        </>
      )}

      {/* Genie CTA */}
      <section className="flex flex-col items-start justify-between gap-6 rounded-[26px] border border-[#f7dede] bg-[#fff5f2] p-6 sm:flex-row sm:items-center sm:rounded-[32px] sm:p-8">
        <div className="flex items-start gap-4">
          <span className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-white text-[#e23744] shadow-[0_16px_30px_-22px_rgba(128,24,36,0.55)] ring-1 ring-inset ring-[#f7d5d8]">
            <SparklesIcon className="h-7 w-7" />
          </span>
          <div>
            <h2 className="font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c] sm:text-[28px]">
              Let the Genie hunt for value
            </h2>
            <p className="mt-1.5 max-w-xl text-[15px] leading-relaxed text-[#7d6a6a]">
              Tell it your budget and craving in plain language. It searches real menus,
              applies your diet and allergen safety rules, and only orders after you confirm.
            </p>
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap gap-3">
          <button
            type="button"
            onClick={() =>
              openGenie("Show me a budget-friendly meal under ₹400 that fits my profile")
            }
            className="cg-btn-primary min-h-12 px-6 text-base"
          >
            <SparklesIcon className="h-5 w-5" />
            Ask the Genie
          </button>
          <Link href="/profile" className="cg-btn-secondary min-h-12 px-6 text-base">
            Set your budget
          </Link>
        </div>
      </section>

      <p className="flex items-start gap-2.5 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3.5 text-[13px] leading-relaxed text-amber-900">
        <CheckCircleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0 text-amber-700" />
        <span>
          There are no promo codes, coupon fields or hidden charges in CraveGenie because
          the dataset provides none. Ratings, price bands and prices are shown as provided;
          food photos are representative stock images, not the real plated dishes.
        </span>
      </p>
    </div>
  );
}
