import Link from "next/link";
import { formatEta, priceBandSymbols } from "@/lib/format";
import { restaurantCover } from "@/lib/images";
import type { RestaurantView } from "@/lib/types";
import FoodImage from "./FoodImage";
import { ArrowRightIcon, ClockIcon } from "./Icons";
import { RatingBadge } from "./ui";

/**
 * Restaurant discovery card. Every value shown comes from the backend view;
 * photos are labeled representative because the dataset has no real images.
 */
export default function RestaurantCard({
  restaurant,
}: {
  restaurant: RestaurantView;
}) {
  const eta = formatEta(restaurant.min_safe_eta_minutes);
  const band = priceBandSymbols(restaurant.price_band);
  const href = `/restaurant/${restaurant.id || restaurant.name}`;

  return (
    <article className="cg-card group flex h-full flex-col overflow-hidden transition-all duration-300 hover:-translate-y-0.5 hover:shadow-[0_28px_55px_-32px_rgba(128,24,36,0.55)]">
      <Link
        href={href}
        className="relative block aspect-[16/10] w-full overflow-hidden bg-[#fff1f1]"
        aria-label={`View menu for ${restaurant.name}`}
      >
        <FoodImage
          src={restaurantCover(restaurant, "card")}
          alt={`Representative food photo for ${restaurant.name}`}
          sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw"
          className={`object-cover transition-transform duration-500 group-hover:scale-[1.05] ${
            restaurant.is_open ? "" : "saturate-[0.82]"
          }`}
        />
        <span
          className={`absolute left-3 top-3 inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-bold shadow-[0_8px_18px_-10px_rgba(0,0,0,0.5)] ring-1 ring-inset ${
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
          {restaurant.is_open ? "Open" : "Closed"}
        </span>
        <span className="absolute right-3 top-3 rounded-full bg-black/55 px-2.5 py-1 text-[11px] font-medium text-white/95 backdrop-blur-sm">
          Representative photo
        </span>
        <RatingBadge value={restaurant.rating} className="absolute bottom-3 left-3 px-2.5 py-1 shadow-[0_10px_20px_-10px_rgba(0,0,0,0.55)] ring-2 ring-white/80" />
      </Link>

      <div className="flex flex-1 flex-col p-4 sm:p-5">
        <div className="min-w-0">
          <h3 className="font-display text-[19px] font-extrabold leading-snug tracking-tight text-[#1c1c1c] sm:text-[21px]">
            <Link
              href={href}
              className="break-words rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] hover:text-[#e23744]"
            >
              {restaurant.name}
            </Link>
          </h3>
          <p className="mt-1.5 text-[15px] font-medium text-[#7d6a6a]">
            {[restaurant.cuisine, restaurant.city].filter(Boolean).join(" · ")}
          </p>
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-x-2.5 gap-y-2 text-[13px] text-[#6e5b5b]">
          {eta ? (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[#fff8f8] px-2.5 py-1.5 font-semibold text-[#453535] ring-1 ring-inset ring-[#f5e7e7]">
              <ClockIcon className="h-4 w-4 text-[#e23744]" />
              ETA from {eta}
            </span>
          ) : null}
          {band ? (
            <span
              className="px-0.5 text-[15px] font-bold tracking-wide text-[#2d2424]"
              title="Restaurant price band from the dataset"
            >
              {band}
            </span>
          ) : null}
          {restaurant.safe_dish_count !== null ? (
            <span className="inline-flex items-center rounded-full bg-emerald-50 px-2.5 py-1.5 text-xs font-semibold text-emerald-800 ring-1 ring-inset ring-emerald-200">
              {restaurant.safe_dish_count} fit your profile
            </span>
          ) : null}
        </div>

        {restaurant.description ? (
          <p className="mt-3 line-clamp-2 text-[14px] leading-relaxed text-[#7d6a6a] sm:text-[15px]">
            {restaurant.description}
          </p>
        ) : null}

        <div className="mt-auto flex items-center justify-between gap-3 border-t border-[#f7e9e9] pt-3.5">
          <span className="text-[13px] font-medium text-[#918080]">
            {restaurant.total_dishes !== null
              ? `${restaurant.total_dishes} dishes`
              : restaurant.is_open
                ? "Open now"
                : "View menu only"}
          </span>
          <Link
            href={href}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-full px-1 text-[15px] font-bold text-[#e23744] transition-colors hover:text-[#c2232f] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-2"
          >
            View menu
            <ArrowRightIcon className="h-[18px] w-[18px] transition-transform duration-200 group-hover:translate-x-0.5" />
          </Link>
        </div>
      </div>
    </article>
  );
}
