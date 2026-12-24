"use client";

import { useCallback, useEffect, useState } from "react";

const STORAGE_KEY = "cravegenie.recent_restaurants.v1";
const MAX_RECENT = 8;
const EVENT_NAME = "cravegenie:recent-restaurants";

function readIds(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is string => typeof item === "string")
      .map((item) => item.trim().toUpperCase())
      .filter((item) => /^R\d{3}$/.test(item))
      .slice(0, MAX_RECENT);
  } catch {
    return [];
  }
}

/** Stores only restaurant IDs (never tokens or personal data). */
export function recordRecentRestaurant(restaurantId: string): void {
  if (typeof window === "undefined") return;
  const id = restaurantId.trim().toUpperCase();
  if (!/^R\d{3}$/.test(id)) return;
  try {
    const current = readIds();
    const next = [id, ...current.filter((item) => item !== id)].slice(0, MAX_RECENT);
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    window.dispatchEvent(new Event(EVENT_NAME));
  } catch {
    // localStorage may be unavailable (private mode); browsing still works.
  }
}

export function useRecentRestaurantIds(): [string[], (id: string) => void] {
  const [ids, setIds] = useState<string[]>([]);

  useEffect(() => {
    const sync = () => setIds(readIds());
    sync();
    window.addEventListener(EVENT_NAME, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(EVENT_NAME, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  const record = useCallback((id: string) => {
    recordRecentRestaurant(id);
  }, []);

  return [ids, record];
}
