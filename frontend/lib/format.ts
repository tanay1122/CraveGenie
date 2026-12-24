import type { DishView } from "./types";

const ALLERGEN_LABELS: Record<string, string> = {
  dairy: "Dairy",
  egg: "Egg",
  gluten: "Gluten",
  peanut: "Peanut",
  shellfish: "Shellfish",
  soy: "Soy",
  tree_nut: "Tree nut",
};

const DIET_LABELS: Record<string, string> = {
  veg: "Vegetarian",
  jain: "Jain",
  eggetarian: "Eggetarian",
  nonveg: "Non-vegetarian",
};

const STATUS_LABELS: Record<string, string> = {
  PLACED: "Order placed",
  ACCEPTED: "Accepted by restaurant",
  PREPARING: "Being prepared",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
  UNKNOWN: "Status unavailable",
};

const STATUS_HINTS: Record<string, string> = {
  PLACED: "We sent your order to the restaurant.",
  ACCEPTED: "The restaurant has accepted your order.",
  PREPARING: "Your food is being freshly prepared.",
  OUT_FOR_DELIVERY: "Your rider is on the way.",
  DELIVERED: "Enjoy your meal!",
  CANCELLED: "This order was cancelled.",
};

export const ORDER_LIFECYCLE = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
] as const;

export function titleCase(value: string): string {
  return value
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function dietLabel(diet: string): string {
  const key = diet.trim().toLowerCase();
  return DIET_LABELS[key] ?? (key ? titleCase(key) : "Not set");
}

export function vegTypeLabel(vegType: string): string {
  switch (vegType.trim().toLowerCase()) {
    case "veg":
      return "Veg";
    case "egg":
      return "Egg";
    case "nonveg":
    case "non-veg":
      return "Non-veg";
    default:
      return vegType.trim() ? titleCase(vegType) : "Type unknown";
  }
}

export function allergenLabel(allergen: string): string {
  const key = allergen.trim().toLowerCase();
  return ALLERGEN_LABELS[key] ?? titleCase(key);
}

export function formatAllergens(allergens: string[]): string {
  if (allergens.length === 0) return "";
  return allergens.map(allergenLabel).join(", ");
}

export function formatRupees(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  const rounded = Math.round(value);
  const sign = rounded < 0 ? "-" : "";
  return `${sign}₹${Math.abs(rounded).toLocaleString("en-IN")}`;
}

export function formatNumber(
  value: number | null | undefined,
  digits = 1,
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return value.toFixed(digits).replace(/\.0$/, "");
}

export function formatMinutes(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return `${Math.max(0, Math.round(value))} min`;
}

/**
 * Dataset `price_band` is a coarse 1–3 restaurant attribute (no rupee
 * thresholds are documented), so we show it only as ₹ symbols.
 */
export function priceBandSymbols(band: number | null | undefined): string | null {
  if (band === null || band === undefined || !Number.isFinite(band)) return null;
  const rounded = Math.round(band);
  if (rounded < 1) return null;
  return "₹".repeat(Math.min(4, rounded));
}

export function initialsFor(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "U";
  return words
    .slice(0, 2)
    .map((word) => word.charAt(0).toUpperCase())
    .join("");
}

export function pluralize(count: number, singular: string, plural?: string): string {
  return `${count} ${count === 1 ? singular : (plural ?? `${singular}s`)}`;
}

export function formatEta(value: number | null | undefined): string | null {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return null;
  }
  return `${Math.max(0, Math.round(value))} min`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat("en-IN", {
      day: "numeric",
      month: "short",
      hour: "numeric",
      minute: "2-digit",
    }).format(date);
  } catch {
    return date.toISOString();
  }
}

export function formatClockTime(timestamp: number | null | undefined): string {
  if (timestamp === null || timestamp === undefined) return "";
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return "";
  try {
    return new Intl.DateTimeFormat("en-IN", {
      hour: "numeric",
      minute: "2-digit",
    }).format(date);
  } catch {
    return "";
  }
}

export function formatShortTimestamp(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  try {
    return new Intl.DateTimeFormat("en-IN", {
      hour: "numeric",
      minute: "2-digit",
    }).format(date);
  } catch {
    return "";
  }
}

export function parseAllergenInput(value: string): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const part of value.split(/[,\n]/)) {
    const normalized = part.trim().toLowerCase().replace(/\s+/g, " ");
    if (!normalized || seen.has(normalized)) continue;
    seen.add(normalized);
    result.push(normalized);
  }
  return result;
}

export function statusLabel(status: string): string {
  const key = status.trim().toUpperCase();
  return STATUS_LABELS[key] ?? (key ? titleCase(key) : "Status unavailable");
}

export function statusHint(status: string): string {
  const key = status.trim().toUpperCase();
  return STATUS_HINTS[key] ?? "";
}

export function isCancelledStatus(status: string): boolean {
  return status.trim().toUpperCase() === "CANCELLED";
}

export function isDeliveredStatus(status: string): boolean {
  return status.trim().toUpperCase() === "DELIVERED";
}

export function locationLabel(location: string | null): string {
  if (!location) return "location unavailable";
  switch (location) {
    case "profile_coordinates":
      return "your saved coordinates";
    case "city_centroid":
      return "your city centre";
    default:
      return titleCase(location);
  }
}

export interface DishSafetyNote {
  tone: "safe" | "warning" | "danger";
  label: string;
  detail: string;
}

export function getDishSafety(dish: DishView): DishSafetyNote {
  if (dish.allergen_conflict.length > 0) {
    return {
      tone: "danger",
      label: "Allergen conflict",
      detail: `Contains ${formatAllergens(dish.allergen_conflict)} from your allergen list.`,
    };
  }
  if (dish.diet_ok === false) {
    return {
      tone: "danger",
      label: "Not for your diet",
      detail: "This dish does not match your saved diet preference.",
    };
  }
  if (dish.allergen_unverifiable) {
    return {
      tone: "danger",
      label: "Allergen unverifiable",
      detail:
        "A custom allergen in your profile cannot be verified against declared dataset allergens.",
    };
  }
  const infoUnknown =
    dish.allergen_unknown ||
    dish.allergens.length === 0 ||
    dish.allergen_info_status === "unknown";
  if (infoUnknown) {
    return {
      tone: "warning",
      label: "Allergen info unknown",
      detail:
        "No declared allergens in the dataset. This does NOT mean allergen-free — confirm with the restaurant.",
    };
  }
  if (dish.safe_for_user === false) {
    return {
      tone: "danger",
      label: "Doesn't fit your profile",
      detail: "This dish conflicts with your saved diet or allergen settings.",
    };
  }
  return {
    tone: "safe",
    label: "Fits your profile",
    detail:
      "No conflict with your saved diet or declared allergens. Dataset-declared info only — confirm with the restaurant.",
  };
}
