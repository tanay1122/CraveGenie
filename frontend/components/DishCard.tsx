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
    <article className="cg-card group flex h-full flex-col overflow-hidden">
      <div className="relative aspect-[4/3] w-full overflow-hidden bg-[#fff1f1]">
        <FoodImage
          src={dishImage(dish, dish.restaurant_cuisine)}
          alt={imageAlt}
          sizes="(max-width: 640px) 50vw, (max-width: 1024px) 33vw, 25vw"
          className="object-cover transition-transform duration-500 group-hover:scale-[1.04]"
        />
        <span className="absolute left-2.5 top-2.5 rounded-md bg-white/95 p-1 shadow-sm">
          <VegMark vegType={dish.veg_type} />
        </span>
        <span className="absolute bottom-2 right-2.5 rounded-full bg-black/55 px-2 py-0.5 text-[10px] font-medium text-white/95">
          Representative photo
        </span>
      </div>

      <div className="flex flex-1 flex-col p-3.5 sm:p-4">
        {dish.restaurant_name ? (
          <Link
            href={`/restaurant/${dish.restaurant_id}`}
            className="truncate text-[11px] font-bold uppercase tracking-[0.12em] text-[#e23744] hover:text-[#c2232f] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744]"
          >
            {dish.restaurant_name}
          </Link>
        ) : null}
        <h3 className="mt-1 line-clamp-2 font-display text-[15px] font-bold leading-snug text-[#1c1c1c]">
          {dish.name}
        </h3>

        <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-[#7d6a6a]">
          {dish.rating !== null ? (
            <span className="inline-flex items-center gap-0.5 font-semibold text-[#2d2424]">
              <StarIcon className="h-3 w-3 text-[#f5a524]" />
              {dish.rating.toFixed(1)}
            </span>
          ) : null}
          <SpiceMeter level={dish.spice_level} compact />
          {dish.prep_minutes !== null ? (
            <span>{Math.round(dish.prep_minutes)} min prep</span>
          ) : null}
        </div>

        <p
          className={`mt-2 text-[11px] leading-snug ${
            unknownAllergens ? "text-amber-800" : "text-[#7d6a6a]"
          }`}
        >
          {unknownAllergens
            ? "No declared allergens — unknown, not allergen-free."
            : `Contains: ${formatAllergens(dish.allergens)}`}
        </p>

        <div className="mt-auto flex items-end justify-between gap-2 pt-3">
          <div>
            <p className="font-display text-lg font-extrabold tabular-nums text-[#1c1c1c]">
              {formatRupees(dish.price)}
            </p>
            {inCart ? (
              <p className="text-[11px] font-semibold text-emerald-700">
                {inCart.quantity} in your cart
              </p>
            ) : dish.safe_for_user === true ? (
              <p className="text-[11px] font-semibold text-emerald-700">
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
            className="cg-btn-primary px-4 py-2 text-xs"
          >
            {adding ? (
              "Adding…"
            ) : (
              <>
                <PlusIcon className="h-3.5 w-3.5" />
                Add
              </>
            )}
          </button>
        </div>
      </div>
    </article>
  );
}
