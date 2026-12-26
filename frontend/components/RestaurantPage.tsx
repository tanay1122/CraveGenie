"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import {
  ApiError,
  fetchMenu,
  getErrorMessage,
  isAbort,
  isUnauthorizedError,
} from "@/lib/api";
import {
  formatAllergens,
  formatEta,
  formatRupees,
  getDishSafety,
  priceBandSymbols,
} from "@/lib/format";
import { dishImage, restaurantCover } from "@/lib/images";
import { recordRecentRestaurant } from "@/lib/recent";
import type { DishView, MenuData, RestaurantView } from "@/lib/types";
import { useApp } from "./AppProvider";
import FoodImage from "./FoodImage";
import {
  AlertTriangleIcon,
  ArrowLeftIcon,
  CartIcon,
  CheckCircleIcon,
  ClockIcon,
  MapPinIcon,
  SearchIcon,
  SparklesIcon,
  StarIcon,
  StoreIcon,
  UtensilsIcon,
  XIcon,
} from "./Icons";
import QuantityStepper from "./QuantityStepper";
import { RatingBadge, Spinner, VegBadge, VegMark } from "./ui";

type MenuFilter = "all" | "profile" | "veg" | "nonveg" | "egg" | "jain" | "spicy";

const FILTERS: ReadonlyArray<{ value: MenuFilter; label: string }> = [
  { value: "all", label: "All" },
  { value: "profile", label: "Fits my profile" },
  { value: "veg", label: "Veg" },
  { value: "nonveg", label: "Non-veg" },
  { value: "egg", label: "Egg" },
  { value: "jain", label: "Jain" },
  { value: "spicy", label: "Spicy 3+" },
];

function matchesFilter(dish: DishView, filter: MenuFilter): boolean {
  switch (filter) {
    case "profile":
      return dish.safe_for_user === true;
    case "veg":
      return dish.veg_type === "veg";
    case "nonveg":
      return dish.veg_type === "nonveg";
    case "egg":
      return dish.veg_type === "egg";
    case "jain":
      return dish.jain_friendly;
    case "spicy":
      return (dish.spice_level ?? 0) >= 3;
    default:
      return true;
  }
}

function RestaurantSkeleton() {
  return (
    <div
      className="cg-container py-4 sm:py-7"
      role="status"
      aria-label="Loading restaurant menu"
    >
      <div className="cg-skeleton h-9 w-40 rounded-full" />
      <div className="cg-card mt-4 grid overflow-hidden lg:grid-cols-[1.05fr_0.95fr]">
        <div className="cg-skeleton min-h-[240px] w-full rounded-none sm:min-h-[300px]" />
        <div className="space-y-4 p-6 sm:p-8">
          <div className="cg-skeleton h-4 w-28" />
          <div className="cg-skeleton h-8 w-3/4" />
          <div className="cg-skeleton h-4 w-1/2" />
          <div className="cg-skeleton h-16 w-full" />
          <div className="cg-skeleton h-10 w-2/3" />
        </div>
      </div>
      <div className="mt-10 space-y-4">
        <div className="cg-skeleton h-8 w-48" />
        <div className="cg-skeleton h-12 w-full" />
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="cg-card overflow-hidden">
              <div className="cg-skeleton aspect-[16/9] w-full rounded-none" />
              <div className="space-y-2.5 p-4">
                <div className="cg-skeleton h-5 w-2/3" />
                <div className="cg-skeleton h-3.5 w-1/3" />
                <div className="cg-skeleton h-3.5 w-full" />
                <div className="cg-skeleton h-10 w-full rounded-full" />
              </div>
            </div>
          ))}
        </div>
      </div>
      <span className="sr-only">Loading menu…</span>
    </div>
  );
}

function MenuDishCard({
  dish,
  cuisine,
  closed,
}: {
  dish: DishView;
  cuisine: string;
  closed: boolean;
}) {
  const { cart, addDishToCart, updateCartQuantity, removeCartItem } = useApp();
  const [busy, setBusy] = useState(false);
  const inCart = cart?.items.find((item) => item.dish_id === dish.id);
  const safety = getDishSafety(dish);
  const unknownAllergens =
    dish.allergens.length === 0 || dish.allergen_info_status === "unknown";
  const notEligible = dish.safe_for_user === false;
  const blocked = closed || notEligible || !dish.id;
  const eta = formatEta(dish.eta_minutes);
  const prep = dish.prep_minutes !== null ? `${Math.round(dish.prep_minutes)} min prep` : null;

  async function handleAdd() {
    if (busy || blocked) return;
    setBusy(true);
    try {
      await addDishToCart({ id: dish.id, name: dish.name });
    } finally {
      setBusy(false);
    }
  }

  async function handleQuantity(next: number) {
    if (busy) return;
    setBusy(true);
    try {
      if (next <= 0) {
        await removeCartItem(dish.id);
      } else {
        await updateCartQuantity(dish.id, next);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="cg-card flex h-full flex-col overflow-hidden">
      <div className="relative aspect-[16/9] w-full overflow-hidden bg-[#fff1f1]">
        <FoodImage
          src={dishImage(dish, cuisine)}
          alt={`Representative photo of ${dish.name}`}
          sizes="(max-width: 640px) 100vw, (max-width: 1280px) 50vw, 33vw"
          className="object-cover"
        />
        <span className="absolute left-3 top-3 rounded-lg bg-white/95 p-1.5 shadow-sm">
          <VegMark vegType={dish.veg_type} className="h-5 w-5" />
        </span>
        {dish.jain_friendly ? (
          <span className="absolute right-3 top-3 rounded-full bg-emerald-700/95 px-3 py-1 text-xs font-bold text-white shadow-sm">
            Jain-friendly
          </span>
        ) : null}
        <span className="absolute bottom-2 right-3 rounded-full bg-black/55 px-2.5 py-1 text-[11px] font-medium text-white/95">
          Representative photo
        </span>
      </div>

      <div className="flex flex-1 flex-col p-4 sm:p-5">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="break-words font-display text-[19px] font-extrabold leading-snug tracking-tight text-[#1c1c1c] sm:text-xl">
              {dish.name}
            </h3>
            <p className="mt-1 text-xs font-medium text-[#a39292]">
              {dish.id ? `#${dish.id}` : ""}
            </p>
          </div>
          <p className="shrink-0 font-display text-xl font-extrabold tabular-nums text-[#1c1c1c] sm:text-2xl">
            {formatRupees(dish.price)}
          </p>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2 text-[13px] text-[#7d6a6a]">
          <VegBadge vegType={dish.veg_type} jainFriendly={dish.jain_friendly} />
          <SpiceRow level={dish.spice_level} />
          {prep ? (
            <span className="inline-flex items-center gap-1.5">
              <UtensilsIcon className="h-4 w-4 text-[#b8a8a8]" />
              {prep}
            </span>
          ) : null}
          {eta ? (
            <span className="inline-flex items-center gap-1.5">
              <ClockIcon className="h-4 w-4 text-[#e23744]" />
              {eta}
            </span>
          ) : null}
          {dish.rating !== null ? (
            <span className="inline-flex items-center gap-1 font-semibold text-[#2d2424]">
              <StarIcon className="h-3.5 w-3.5 text-[#f5a524]" />
              {dish.rating.toFixed(1)}
            </span>
          ) : null}
        </div>

        <div className="mt-3.5 space-y-2">
          {unknownAllergens ? (
            <p className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs leading-snug text-amber-900">
              <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
              <span>
                No declared allergens in the dataset — <strong>unknown, not allergen-free</strong>.
                Confirm with the restaurant.
              </span>
            </p>
          ) : (
            <p className="text-xs leading-snug text-[#7d6a6a]">
              Declared allergens: {formatAllergens(dish.allergens)}
            </p>
          )}

          {safety.tone === "danger" ? (
            <p className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs font-medium leading-snug text-rose-800">
              <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
              <span>
                {safety.label}: {safety.detail}
              </span>
            </p>
          ) : safety.tone === "safe" ? (
            <p className="flex items-start gap-2 text-xs leading-snug text-emerald-700">
              <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
              <span>Fits your saved diet and declared allergens.</span>
            </p>
          ) : null}
        </div>

        <div className="mt-auto pt-4">
          {closed ? (
            <div className="flex items-center justify-between gap-2">
              <span className="text-[13px] font-semibold text-rose-700">
                Restaurant is closed
              </span>
              {inCart ? (
                <QuantityStepper
                  value={inCart.quantity}
                  size="sm"
                  label={dish.name}
                  busy={busy}
                  max={inCart.quantity}
                  onChange={(next) => void handleQuantity(next)}
                />
              ) : (
                <button type="button" disabled className="cg-btn-secondary">
                  Unavailable
                </button>
              )}
            </div>
          ) : inCart ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[13px] font-semibold text-emerald-700">
                {inCart.quantity} in your cart ·{" "}
                {formatRupees(
                  inCart.line_total ??
                    (inCart.unit_price !== null ? inCart.unit_price * inCart.quantity : null),
                )}
              </span>
              <QuantityStepper
                value={inCart.quantity}
                size="sm"
                label={dish.name}
                busy={busy}
                onChange={(next) => void handleQuantity(next)}
              />
            </div>
          ) : (
            <button
              type="button"
              onClick={() => void handleAdd()}
              disabled={busy || blocked}
              title={
                notEligible
                  ? `${safety.label}: ${safety.detail}`
                  : `Add ${dish.name} to your cart`
              }
              className="cg-btn-primary w-full"
            >
              {busy ? (
                <Spinner className="h-[18px] w-[18px]" />
              ) : notEligible ? (
                "Doesn't fit your profile"
              ) : (
                "Add to cart"
              )}
            </button>
          )}
        </div>
      </div>
    </article>
  );
}

function SpiceRow({ level }: { level: number | null }) {
  if (level === null) {
    return <span className="text-xs text-[#a39292]">Spice unknown</span>;
  }
  const clamped = Math.max(0, Math.min(5, Math.round(level)));
  const caption =
    clamped === 0 ? "No heat" : clamped <= 2 ? "Mild" : clamped <= 4 ? "Medium" : "Hot";
  return (
    <span
      className="inline-flex items-center gap-1.5 text-xs font-medium text-[#6e5b5b]"
      title={`Spice level ${clamped}/5 — ${caption}`}
      aria-label={`Spice level ${clamped} out of 5, ${caption}`}
    >
      <span className="flex items-center gap-1" aria-hidden="true">
        {Array.from({ length: 5 }).map((_, index) => (
          <span
            key={index}
            className={`h-2 w-2 rounded-full ${
              index < clamped ? "bg-[#e23744]" : "bg-[#eedede]"
            }`}
          />
        ))}
      </span>
      {caption}
    </span>
  );
}

function ClosedBanner({ restaurant }: { restaurant: RestaurantView }) {
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-4 text-[15px] text-rose-900"
    >
      <AlertTriangleIcon className="mt-0.5 h-6 w-6 shrink-0" />
      <div className="min-w-0">
        <p className="font-bold">
          {restaurant.name} is marked closed in the dataset
        </p>
        <p className="mt-1 text-[13px] leading-relaxed text-rose-800">
          Its status is authoritative, so dishes can&apos;t be added to a cart or ordered
          right now. You can still browse the menu — try another open restaurant for your
          meal.
        </p>
      </div>
    </div>
  );
}

export default function RestaurantPage() {
  const params = useParams();
  const rawId = params?.id;
  const restaurantId = (Array.isArray(rawId) ? rawId[0] : (rawId ?? ""))
    .trim()
    .toUpperCase();

  // Remount on id change so search, filters and fetched data start fresh.
  return <RestaurantPageContent key={restaurantId} restaurantId={restaurantId} />;
}

function RestaurantPageContent({ restaurantId }: { restaurantId: string }) {
  const { cart, openCart, openGenie, handleUnauthorized } = useApp();

  const [reloadKey, setReloadKey] = useState(0);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<MenuFilter>("all");

  const requestKey = `${restaurantId}|${reloadKey}`;
  const [result, setResult] = useState<{
    key: string;
    data: MenuData | null;
    error: string | null;
    notFound: boolean;
  } | null>(null);
  const currentResult =
    result !== null && result.key === requestKey ? result : null;
  const loading = restaurantId !== "" && currentResult === null;
  const data = currentResult?.data ?? null;
  const error = currentResult?.error ?? null;
  const notFound = restaurantId === "" || (currentResult?.notFound ?? false);

  useEffect(() => {
    if (!restaurantId) return;
    const controller = new AbortController();
    fetchMenu(restaurantId, {}, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setResult({ key: requestKey, data: next, error: null, notFound: false });
        if (next.restaurant?.id) {
          recordRecentRestaurant(next.restaurant.id);
        } else if (next.restaurant) {
          recordRecentRestaurant(restaurantId);
        }
        if (next.restaurant?.name) {
          document.title = `${next.restaurant.name} — CraveGenie`;
        }
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return;
        }
        if (
          err instanceof ApiError &&
          (err.status === 404 || err.code === "RESTAURANT_NOT_FOUND")
        ) {
          setResult({ key: requestKey, data: null, error: null, notFound: true });
          return;
        }
        setResult({
          key: requestKey,
          data: null,
          error: getErrorMessage(err),
          notFound: false,
        });
      });
    return () => controller.abort();
  }, [restaurantId, requestKey, handleUnauthorized]);

  const restaurant = data?.restaurant ?? null;
  const dishes = useMemo(() => data?.dishes ?? [], [data]);
  const closed = restaurant ? !restaurant.is_open : false;

  const counts = useMemo(() => {
    const result: Record<MenuFilter, number> = {
      all: dishes.length,
      profile: 0,
      veg: 0,
      nonveg: 0,
      egg: 0,
      jain: 0,
      spicy: 0,
    };
    for (const dish of dishes) {
      if (dish.safe_for_user === true) result.profile += 1;
      if (dish.veg_type === "veg") result.veg += 1;
      if (dish.veg_type === "nonveg") result.nonveg += 1;
      if (dish.veg_type === "egg") result.egg += 1;
      if (dish.jain_friendly) result.jain += 1;
      if ((dish.spice_level ?? 0) >= 3) result.spicy += 1;
    }
    return result;
  }, [dishes]);

  const normalizedQuery = query.trim().toLowerCase();
  const filteredDishes = useMemo(() => {
    return dishes.filter((dish) => {
      if (!matchesFilter(dish, filter)) return false;
      if (!normalizedQuery) return true;
      return (
        dish.name.toLowerCase().includes(normalizedQuery) ||
        dish.id.toLowerCase().includes(normalizedQuery)
      );
    });
  }, [dishes, filter, normalizedQuery]);

  const hasActiveFilter = filter !== "all" || normalizedQuery !== "";
  const cartCount = cart?.item_count ?? 0;

  function resetFilters() {
    setFilter("all");
    setQuery("");
  }

  if (loading && !data) return <RestaurantSkeleton />;

  if (notFound) {
    return (
      <div className="mx-auto flex w-full max-w-2xl flex-col items-center px-4 py-16 text-center sm:px-6">
        <span className="flex h-16 w-16 items-center justify-center rounded-3xl bg-[#fff0f1] text-[#e23744]">
          <StoreIcon className="h-8 w-8" />
        </span>
        <h1 className="mt-5 font-display text-[34px] font-extrabold tracking-tight text-[#1c1c1c]">
          Restaurant not found
        </h1>
        <p className="mt-2 max-w-md text-[15px] leading-relaxed text-[#7d6a6a]">
          We couldn&apos;t find a restaurant with ID{" "}
          <span className="font-mono font-semibold text-[#2d2424]">
            {restaurantId || "—"}
          </span>{" "}
          in the dataset. Check the link or browse the restaurants on the home page.
        </p>
        <Link href="/" className="cg-btn-primary mt-6">
          <ArrowLeftIcon className="h-4 w-4" />
          Browse restaurants
        </Link>
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="mx-auto flex w-full max-w-2xl flex-col items-center px-4 py-16 text-center sm:px-6">
        <span className="flex h-16 w-16 items-center justify-center rounded-3xl bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200">
          <AlertTriangleIcon className="h-8 w-8" />
        </span>
        <h1 className="mt-5 font-display text-[34px] font-extrabold tracking-tight text-[#1c1c1c]">
          We couldn&apos;t load this menu
        </h1>
        <p role="alert" className="mt-2 max-w-md break-words text-[15px] leading-relaxed text-[#7d6a6a]">
          {error}
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-2">
          <button
            type="button"
            onClick={() => setReloadKey((key) => key + 1)}
            className="cg-btn-primary"
          >
            Try again
          </button>
          <Link href="/" className="cg-btn-secondary">
            <ArrowLeftIcon className="h-4 w-4" />
            Back to restaurants
          </Link>
        </div>
      </div>
    );
  }

  if (!data || !restaurant) return <RestaurantSkeleton />;

  const eta = formatEta(restaurant.min_safe_eta_minutes);
  const band = priceBandSymbols(restaurant.price_band);
  const totalDishes =
    restaurant.total_dishes !== null ? restaurant.total_dishes : (data.count ?? dishes.length);
  const safeCount =
    data.safe_count !== null
      ? data.safe_count
      : dishes.filter((dish) => dish.safe_for_user === true).length;

  return (
    <div className="cg-container space-y-8 py-4 sm:space-y-10 sm:py-7">
      <div>
        <Link
          href="/"
          className="inline-flex min-h-10 items-center gap-1.5 rounded-full px-3.5 py-2 text-[15px] font-semibold text-[#5c4b4b] transition-colors hover:bg-[#fff1f1] hover:text-[#1c1c1c] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
        >
          <ArrowLeftIcon className="h-[18px] w-[18px]" />
          Back to restaurants
        </Link>
      </div>

      <section className="cg-card grid overflow-hidden lg:grid-cols-[1.05fr_0.95fr]">
        <div className="relative min-h-[230px] sm:min-h-[300px] lg:min-h-[360px]">
          <FoodImage
            src={restaurantCover(restaurant, "hero")}
            alt={`Representative food photo for ${restaurant.name}`}
            sizes="(max-width: 1024px) 100vw, 640px"
            priority
            className="object-cover"
          />
          <span className="absolute left-4 top-4 rounded-full bg-white/95 px-3.5 py-1.5 text-xs font-semibold text-[#2d2424] shadow-sm">
            Representative photo
          </span>
          <span
            className={`absolute right-4 top-4 inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-bold shadow-sm ring-1 ring-inset ${
              restaurant.is_open
                ? "bg-white/95 text-emerald-800 ring-emerald-200"
                : "bg-white/95 text-rose-700 ring-rose-200"
            }`}
          >
            <span
              aria-hidden="true"
              className={`h-2 w-2 rounded-full ${
                restaurant.is_open ? "bg-emerald-500" : "bg-rose-500"
              }`}
            />
            {restaurant.is_open ? "Open now" : "Closed"}
          </span>
        </div>

        <div className="flex flex-col justify-center p-6 sm:p-9">
          <p className="cg-eyebrow">
            {restaurant.cuisine} · {restaurant.city}
          </p>
          <div className="mt-2.5 flex flex-wrap items-start justify-between gap-3">
            <h1 className="min-w-0 break-words font-display text-[34px] font-extrabold leading-tight tracking-tight text-[#1c1c1c] sm:text-[42px]">
              {restaurant.name}
            </h1>
            <RatingBadge value={restaurant.rating} className="mt-1 shrink-0 px-2.5 py-1" />
          </div>

          <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-[15px] text-[#6e5b5b]">
            <span className="inline-flex items-center gap-1.5">
              <MapPinIcon className="h-[18px] w-[18px] text-[#e23744]" />
              {restaurant.city}
            </span>
            {eta ? (
              <span className="inline-flex items-center gap-1.5 font-medium">
                <ClockIcon className="h-[18px] w-[18px] text-[#e23744]" />
                ETA from {eta}
              </span>
            ) : (
              <span className="text-[13px] text-[#a39292]">ETA not available for this profile</span>
            )}
            {band ? (
              <span
                className="font-bold tracking-wide text-[#2d2424]"
                title="Restaurant price band from the dataset (no rupee thresholds documented)"
              >
                {band}
                <span className="ml-1 text-xs font-normal text-[#918080]">price band</span>
              </span>
            ) : null}
            {restaurant.open_hours ? (
              <span className="inline-flex items-center gap-1.5 text-[13px] text-[#7d6a6a]">
                <ClockIcon className="h-4 w-4" />
                Hours: {restaurant.open_hours}
              </span>
            ) : null}
          </div>

          {restaurant.description ? (
            <p className="mt-4 max-w-xl text-[15px] leading-relaxed text-[#6e5b5b] sm:text-base">
              {restaurant.description}
            </p>
          ) : null}

          <dl className="mt-6 flex flex-wrap gap-3">
            <div className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] px-4 py-3">
              <dt className="text-xs font-bold uppercase tracking-[0.12em] text-[#a39292]">
                Menu size
              </dt>
              <dd className="mt-1 text-[15px] font-bold text-[#1c1c1c]">
                {totalDishes} dishes
              </dd>
            </div>
            <div className="rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3">
              <dt className="text-xs font-bold uppercase tracking-[0.12em] text-emerald-700">
                Fits your profile
              </dt>
              <dd className="mt-1 text-[15px] font-bold text-emerald-900">
                {safeCount} safe {safeCount === 1 ? "dish" : "dishes"}
              </dd>
            </div>
          </dl>

          <div className="mt-7 flex flex-wrap items-center gap-3">
            {cartCount > 0 ? (
              <button type="button" onClick={openCart} className="cg-btn-dark">
                <CartIcon className="h-[18px] w-[18px]" />
                View cart ({cartCount} · {formatRupees(cart?.pricing.total)})
              </button>
            ) : null}
            {restaurant.is_open ? (
              <button
                type="button"
                onClick={() =>
                  openGenie(
                    `What's good at ${restaurant.name} (${restaurant.id})? Show me dishes that fit my profile.`,
                  )
                }
                className="cg-btn-primary min-h-12 px-6 text-base"
              >
                <SparklesIcon className="h-5 w-5" />
                Ask the Genie
              </button>
            ) : null}
          </div>
        </div>
      </section>

      {closed ? <ClosedBanner restaurant={restaurant} /> : null}

      <section aria-labelledby="menu-heading">
        <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
          <div>
            <p className="cg-eyebrow flex items-center gap-2">
              <span aria-hidden="true" className="h-[3px] w-5 rounded-full bg-[#e23744]" />
              Menu
            </p>
            <h2
              id="menu-heading"
              className="mt-2 font-display text-[28px] font-extrabold tracking-tight text-[#1c1c1c] sm:text-[36px]"
            >
              What&apos;s cooking at {restaurant.name}
            </h2>
            <p className="mt-2 max-w-2xl text-[15px] leading-relaxed text-[#7d6a6a]">
              Real prices from the dataset. Allergen info is dataset-declared only — dishes
              with no declared allergens are unknown, never allergen-free.
            </p>
          </div>
        </div>

        <div className="mt-6 space-y-3.5 rounded-[24px] border border-[#f2e2e2] bg-white p-4 shadow-[0_22px_48px_-38px_rgba(128,24,36,0.55)] sm:p-5">
          <div className="relative">
            <label htmlFor="menu-search" className="sr-only">
              Search this menu
            </label>
            <SearchIcon className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-[#a39292]" />
            <input
              id="menu-search"
              type="search"
              enterKeyHint="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={`Search ${dishes.length} dishes by name…`}
              className="h-14 w-full rounded-2xl border border-[#eddada] bg-[#fffafa] pl-12 pr-12 text-base text-[#1c1c1c] shadow-[inset_0_1px_2px_rgba(128,24,36,0.04)] placeholder:text-[#b3a2a2] transition-colors hover:border-[#e2caca] focus:border-[#e23744] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#e23744]/10"
            />
            {query ? (
              <button
                type="button"
                onClick={() => setQuery("")}
                aria-label="Clear menu search"
                className="absolute right-1.5 top-1/2 inline-flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full text-[#918080] transition-colors hover:bg-[#fff1f1] hover:text-[#1c1c1c] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
              >
                <XIcon className="h-[18px] w-[18px]" />
              </button>
            ) : null}
          </div>

          <div
            className="no-scrollbar flex gap-2 overflow-x-auto border-t border-[#f8eded] pb-0.5 pt-3.5"
            role="group"
            aria-label="Filter menu by dish attributes"
          >
            {FILTERS.map((item) => {
              const active = filter === item.value;
              return (
                <button
                  key={item.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setFilter(item.value)}
                  className={`cg-chip shrink-0 whitespace-nowrap ${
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
            {hasActiveFilter ? (
              <button
                type="button"
                onClick={resetFilters}
                className="min-h-10 shrink-0 rounded-full px-3.5 py-2.5 text-[13px] font-bold text-[#c2232f] underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
              >
                Reset
              </button>
            ) : null}
          </div>
        </div>

        <div className="mt-6 flex flex-wrap items-center justify-between gap-2">
          <p className="text-[15px] text-[#7d6a6a]" role="status">
            Showing {filteredDishes.length} of {dishes.length}{" "}
            {dishes.length === 1 ? "dish" : "dishes"}
            {filter !== "all" ? ` · ${FILTERS.find((item) => item.value === filter)?.label}` : ""}
          </p>
          {loading ? (
            <span className="inline-flex items-center gap-1.5 text-[13px] text-[#918080]">
              <Spinner className="h-4 w-4 text-[#e23744]" />
              Refreshing menu…
            </span>
          ) : null}
        </div>

        {error ? (
          <div
            role="alert"
            className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-4 text-[15px] text-rose-800"
          >
            <span className="flex min-w-0 items-start gap-2">
              <AlertTriangleIcon className="mt-0.5 h-[18px] w-[18px] shrink-0" />
              <span className="min-w-0 break-words">{error}</span>
            </span>
            <button
              type="button"
              onClick={() => setReloadKey((key) => key + 1)}
              className="shrink-0 rounded-full border border-rose-200 bg-white px-4 py-2 text-[13px] font-semibold text-rose-700 transition-colors hover:bg-rose-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
            >
              Try again
            </button>
          </div>
        ) : null}

        {dishes.length === 0 ? (
          <div className="mt-4 flex flex-col items-center rounded-3xl border border-dashed border-[#e6d2d2] bg-white px-5 py-12 text-center">
            <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
              <UtensilsIcon className="h-7 w-7" />
            </span>
            <h3 className="mt-4 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c]">
              No dishes on this menu yet
            </h3>
            <p className="mt-2 max-w-md text-[15px] leading-relaxed text-[#7d6a6a]">
              The dataset doesn&apos;t list any dishes for this restaurant. Try another
              restaurant from the home page.
            </p>
            <Link href="/" className="cg-btn-primary mt-6">
              Browse restaurants
            </Link>
          </div>
        ) : filteredDishes.length === 0 ? (
          <div className="mt-4 flex flex-col items-center rounded-3xl border border-dashed border-[#e6d2d2] bg-white px-5 py-12 text-center">
            <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
              <SearchIcon className="h-7 w-7" />
            </span>
            <h3 className="mt-4 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c]">
              No dishes matched
            </h3>
            <p className="mt-2 max-w-md text-[15px] leading-relaxed text-[#7d6a6a]">
              Nothing on this menu matched your search or attribute filter. Some combinations
              simply aren&apos;t on the menu — try clearing the filter.
            </p>
            <button type="button" onClick={resetFilters} className="cg-btn-secondary mt-6">
              Clear search &amp; filters
            </button>
          </div>
        ) : (
          <div className="mt-5 grid gap-4 sm:grid-cols-2 sm:gap-5 xl:grid-cols-3 2xl:grid-cols-4">
            {filteredDishes.map((dish) => (
              <MenuDishCard
                key={dish.id || dish.name}
                dish={dish}
                cuisine={restaurant.cuisine}
                closed={closed}
              />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
