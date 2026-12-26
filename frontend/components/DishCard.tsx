"use client";

import Link from "next/link";
import { useState } from "react";
import { dishImage } from "@/lib/images";
import { formatAllergens, formatRupees } from "@/lib/format";
import type { RecommendedDish } from "@/lib/types";
import { useApp } from "./AppProvider";
import FoodImage from "./FoodImage";
import { PlusIcon, StarIcon } from "./Icons";
import { SpiceMeter, VegMark } from "./ui";

/**
 * Recommended dish card used on the home page and the offers page.
 * Uses the real recommended-dishes endpoint and the real cart API.
 */
export default function DishCard({ dish }: { dish: RecommendedDish }) {
  const { addDishToCart, cart } = useApp();
  const [adding, setAdding] = useState(false);
  const inCart = cart?.items.find((item) => item.dish_id === dish.id);
  const blocked = dish.safe_for_user === false;
  const unknownAllergens =
    dish.allergens.length === 0 || dish.allergen_info_status === "unknown";
  const imageAlt = `Representative photo of ${dish.name}`;

  async function handleAdd() {
    if (adding || blocked) return;
    setAdding(true);
    try {
      await addDishToCart({ id: dish.id, name: dish.name });
    } finally {
      setAdding(false);
    }
  }

  return (
    <article className="cg-card group flex h-full flex-col overflow-hidden transition-all duration-300 hover:-translate-y-0.5 hover:shadow-[0_28px_55px_-32px_rgba(128,24,36,0.5)]">
      <div className="relative aspect-[4/3] w-full overflow-hidden bg-[#fff1f1]">
        <FoodImage
          src={dishImage(dish, dish.restaurant_cuisine)}
          alt={imageAlt}
          sizes="(max-width: 640px) 50vw, (max-width: 1024px) 33vw, 25vw"
          className="object-cover transition-transform duration-500 group-hover:scale-[1.05]"
        />
        <span className="absolute left-3 top-3 rounded-md bg-white/95 p-1.5 shadow-sm ring-1 ring-black/5">
          <VegMark vegType={dish.veg_type} className="h-[18px] w-[18px]" />
        </span>
        <span className="absolute bottom-2 right-2.5 rounded-full bg-black/55 px-2.5 py-1 text-[11px] font-medium text-white/95 backdrop-blur-sm">
          Representative photo
        </span>
      </div>

      <div className="flex flex-1 flex-col p-3 sm:p-4">
        {dish.restaurant_name ? (
          <Link
            href={`/restaurant/${dish.restaurant_id}`}
            className="truncate text-xs font-bold uppercase tracking-[0.12em] text-[#e23744] hover:text-[#c2232f] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
          >
            {dish.restaurant_name}
          </Link>
        ) : null}
        <h3 className="mt-1 line-clamp-2 font-display text-base font-bold leading-snug text-[#1c1c1c] sm:text-[18px]">
          {dish.name}
        </h3>

        <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-[13px] text-[#7d6a6a]">
          {dish.rating !== null ? (
            <span className="inline-flex items-center gap-1 rounded-md bg-emerald-50 px-1.5 py-0.5 font-bold text-emerald-800 ring-1 ring-inset ring-emerald-100">
              <StarIcon className="h-3.5 w-3.5 text-[#f5a524]" />
              {dish.rating.toFixed(1)}
            </span>
          ) : null}
          <SpiceMeter level={dish.spice_level} compact />
          {dish.prep_minutes !== null ? (
            <span className="text-xs font-medium">{Math.round(dish.prep_minutes)} min prep</span>
          ) : null}
        </div>

        <p
          className={`mt-2 text-xs leading-snug ${
            unknownAllergens ? "font-medium text-amber-800" : "text-[#7d6a6a]"
          }`}
        >
          {unknownAllergens
            ? "No declared allergens — unknown, not allergen-free."
            : `Contains: ${formatAllergens(dish.allergens)}`}
        </p>

        <div className="mt-auto flex items-end justify-between gap-1.5 border-t border-[#f7e9e9] pt-3 sm:gap-2">
          <div className="min-w-0">
            <p className="font-display text-lg font-extrabold tabular-nums leading-tight text-[#1c1c1c] sm:text-xl">
              {formatRupees(dish.price)}
            </p>
            {inCart ? (
              <p className="mt-0.5 text-xs font-semibold text-emerald-700">
                {inCart.quantity} in your cart
              </p>
            ) : dish.safe_for_user === true ? (
              <p className="mt-0.5 text-xs font-semibold text-emerald-700">
                Fits your profile
              </p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={() => void handleAdd()}
            disabled={adding || blocked || !dish.id}
            title={
              blocked
                ? "This dish doesn't fit your saved diet or allergen profile."
                : `Add ${dish.name} to cart`
            }
            className="cg-btn-primary min-h-11 shrink-0 gap-1.5 px-3.5 py-2 text-[13px] sm:gap-2 sm:px-5 sm:text-sm"
          >
            {adding ? (
              "Adding…"
            ) : (
              <>
                <PlusIcon className="h-4 w-4" />
                Add
              </>
            )}
          </button>
        </div>
      </div>
    </article>
  );
}
