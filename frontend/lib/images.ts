/**
 * Representative food photography mapping.
 *
 * The dataset has no images, so every photo in the UI is an illustrative local
 * asset (downloaded from Unsplash) and the UI labels them as representative.
 */

const CUISINE_IMAGES: Record<string, string> = {
  Biryani: "/images/cuisine-biryani.jpg",
  Chinese: "/images/cuisine-chinese.jpg",
  Desserts: "/images/cuisine-desserts.jpg",
  Healthy: "/images/cuisine-healthy.jpg",
  "North Indian": "/images/cuisine-north-indian.jpg",
  Seafood: "/images/cuisine-seafood.jpg",
  "South Indian": "/images/cuisine-south-indian.jpg",
  "Street Food": "/images/cuisine-street-food.jpg",
};

export const FALLBACK_DISH_IMAGE = "/images/dish-fallback.jpg";
export const FALLBACK_RESTAURANT_IMAGE = "/images/restaurant-cover-1.jpg";

const RESTAURANT_COVERS = [
  "/images/restaurant-cover-1.jpg",
  "/images/restaurant-cover-2.jpg",
];

export const HERO_IMAGE = "/images/hero-spread.jpg";

export function cuisineImage(cuisine: string | null | undefined): string {
  if (!cuisine) return FALLBACK_DISH_IMAGE;
  return CUISINE_IMAGES[cuisine.trim()] ?? FALLBACK_DISH_IMAGE;
}

function hashString(value: string): number {
  let hash = 0;
  for (let i = 0; i < value.length; i += 1) {
    hash = (hash * 31 + value.charCodeAt(i)) >>> 0;
  }
  return hash;
}

/** A wide representative cover for a restaurant (cuisine photo or interior). */
export function restaurantCover(
  restaurant: { id?: string; cuisine?: string | null },
  variant: "card" | "hero" = "card",
): string {
  const cuisine = restaurant.cuisine ?? "";
  if (variant === "hero" && restaurant.id) {
    // Keep the restaurant's cuisine food as the visual anchor; some covers use interiors.
    if (hashString(restaurant.id) % 5 === 0) {
      return RESTAURANT_COVERS[hashString(restaurant.id) % RESTAURANT_COVERS.length];
    }
  }
  return cuisineImage(cuisine);
}

const DESSERT_WORDS = [
  "dessert",
  "kulfi",
  "gulab",
  "jamun",
  "rasmalai",
  "halwa",
  "cake",
  "brownie",
  "ice cream",
  "phirni",
  "ladoo",
  "barfi",
  "payasam",
  "tiramisu",
  "cheesecake",
  "rabri",
  "kheer",
  "sweet",
];

const SOUTH_WORDS = [
  "dosa",
  "idli",
  "vada",
  "sambar",
  "upma",
  "uttapam",
  "rasam",
  "pongal",
  "appam",
  "poori",
];

const BIRYANI_WORDS = ["biryani", "pulao", "fried rice", "rice", "tehri"];

const CHINESE_WORDS = [
  "noodle",
  "manchurian",
  "chilli",
  "schezwan",
  "hakka",
  "momo",
  "spring roll",
  "chow",
  "kung pao",
  "dragon",
];

const SEAFOOD_WORDS = ["fish", "prawn", "shrimp", "salmon", "crab", "seafood", "squid"];

const STREET_WORDS = [
  "chaat",
  "bhel",
  "pani puri",
  "samosa",
  "pav",
  "tikki",
  "kachori",
  "golgappa",
  "sevpuri",
  "dabeli",
];

const HEALTHY_WORDS = ["salad", "quinoa", "soup", "grilled", "bowl", "sprout"];

const CURRY_WORDS = [
  "paneer",
  "curry",
  "masala",
  "butter",
  "dal",
  "makhani",
  "kofta",
  "korma",
  "tikka",
  "naan",
  "roti",
  "kadai",
  "chettinad",
  "chicken",
  "mutton",
  "lamb",
  "kebab",
];

function includesAny(haystack: string, words: string[]): boolean {
  return words.some((word) => haystack.includes(word));
}

/**
 * Choose a representative dish photo from the dish name and (optional) cuisine.
 * Purely illustrative — never presented as the real plated dish.
 */
export function dishImage(
  dish: { name?: string | null; veg_type?: string | null },
  cuisine?: string | null,
): string {
  const name = (dish.name ?? "").toLowerCase();
  const veg = (dish.veg_type ?? "").toLowerCase();

  if (includesAny(name, DESSERT_WORDS)) return "/images/dish-dessert.jpg";
  if (includesAny(name, SOUTH_WORDS)) return "/images/dish-south-indian.jpg";
  if (includesAny(name, BIRYANI_WORDS)) {
    // Chicken/mutton biryani uses the darker biryani photo; veg uses the cuisine tile.
    return veg === "nonveg" || veg === "egg"
      ? "/images/dish-biryani.jpg"
      : "/images/cuisine-biryani.jpg";
  }
  if (includesAny(name, CHINESE_WORDS)) return "/images/cuisine-chinese.jpg";
  if (includesAny(name, SEAFOOD_WORDS)) return "/images/cuisine-seafood.jpg";
  if (includesAny(name, STREET_WORDS)) return "/images/cuisine-street-food.jpg";
  if (includesAny(name, HEALTHY_WORDS)) return "/images/cuisine-healthy.jpg";
  if (includesAny(name, CURRY_WORDS)) return "/images/dish-curry.jpg";

  const normalizedCuisine = (cuisine ?? "").trim();
  if (normalizedCuisine === "Desserts") return "/images/dish-dessert.jpg";
  if (normalizedCuisine === "South Indian") return "/images/dish-south-indian.jpg";
  if (normalizedCuisine === "Biryani") return "/images/dish-biryani.jpg";
  if (normalizedCuisine && CUISINE_IMAGES[normalizedCuisine]) {
    return CUISINE_IMAGES[normalizedCuisine];
  }
  return FALLBACK_DISH_IMAGE;
}
