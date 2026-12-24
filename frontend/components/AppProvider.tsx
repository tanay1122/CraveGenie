"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  ApiError,
  addToCartItem,
  clearCartRequest,
  fetchCart,
  fetchCatalogMeta,
  fetchMe,
  getErrorMessage,
  isAbort,
  isUnauthorizedError,
  logout as apiLogout,
  removeCartItem as apiRemoveCartItem,
  updateCartItem as apiUpdateCartItem,
} from "@/lib/api";
import type {
  CartView,
  CatalogMeta,
  ProfileView,
} from "@/lib/types";

export type AuthPhase = "loading" | "error" | "ready";
export type ToastTone = "success" | "error" | "info";

export interface ToastItem {
  id: number;
  message: string;
  tone: ToastTone;
}

export interface PendingConflict {
  dish: { id: string; name: string };
  quantity: number;
  currentRestaurantName: string | null;
}

interface AppContextValue {
  // session
  phase: AuthPhase;
  authError: string | null;
  profile: ProfileView | null;
  notice: string | null;
  reloadSession: () => void;
  handleAuthed: (profile: ProfileView) => void;
  handleUnauthorized: () => void;
  logoutUser: () => Promise<void>;
  loggingOut: boolean;
  updateProfileState: (profile: ProfileView) => void;
  // catalog meta + browsing city
  meta: CatalogMeta | null;
  metaError: string | null;
  selectedCity: string;
  setSelectedCity: (city: string) => void;
  homeQuery: string;
  setHomeQuery: (query: string) => void;
  // cart
  cart: CartView | null;
  cartLoading: boolean;
  refreshCart: () => Promise<void>;
  setServerCart: (nextCart: CartView) => void;
  addDishToCart: (
    dish: { id: string; name: string },
    quantity?: number,
    options?: { replaceCart?: boolean },
  ) => Promise<boolean>;
  updateCartQuantity: (dishId: string, quantity: number) => Promise<boolean>;
  removeCartItem: (dishId: string) => Promise<boolean>;
  clearCart: () => Promise<boolean>;
  pendingConflict: PendingConflict | null;
  resolveConflict: (replace: boolean) => Promise<void>;
  // cart drawer
  cartOpen: boolean;
  openCart: () => void;
  closeCart: () => void;
  // genie
  genieOpen: boolean;
  genieSeed: { id: number; prompt: string } | null;
  openGenie: (prompt?: string) => void;
  closeGenie: () => void;
  // orders refresh signal
  ordersVersion: number;
  bumpOrdersVersion: () => void;
  // toasts
  toasts: ToastItem[];
  pushToast: (message: string, tone?: ToastTone) => void;
  dismissToast: (id: number) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside <AppProvider>");
  return ctx;
}

export default function AppProvider({ children }: { children: ReactNode }) {
  const [phase, setPhase] = useState<AuthPhase>("loading");
  const [authError, setAuthError] = useState<string | null>(null);
  const [profile, setProfile] = useState<ProfileView | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [loggingOut, setLoggingOut] = useState(false);

  const [meta, setMeta] = useState<CatalogMeta | null>(null);
  const [metaError, setMetaError] = useState<string | null>(null);
  const [selectedCity, setSelectedCity] = useState("");
  const [homeQuery, setHomeQuery] = useState("");

  const [cart, setCart] = useState<CartView | null>(null);
  const [cartLoading, setCartLoading] = useState(true);
  const [pendingConflict, setPendingConflict] = useState<PendingConflict | null>(null);

  const [cartOpen, setCartOpen] = useState(false);
  const [genieOpen, setGenieOpen] = useState(false);
  const [genieSeed, setGenieSeed] = useState<{ id: number; prompt: string } | null>(null);
  const [ordersVersion, setOrdersVersion] = useState(0);

  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const toastSeq = useRef(0);
  const genieSeq = useRef(0);
  const profileRef = useRef<ProfileView | null>(null);
  useEffect(() => {
    profileRef.current = profile;
  }, [profile]);

  const pushToast = useCallback((message: string, tone: ToastTone = "info") => {
    toastSeq.current += 1;
    const id = toastSeq.current;
    setToasts((prev) => [...prev.slice(-2), { id, message, tone }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 4200);
  }, []);

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const bumpOrdersVersion = useCallback(() => {
    setOrdersVersion((value) => value + 1);
  }, []);

  // ---- Initial session load -------------------------------------------------
  useEffect(() => {
    const controller = new AbortController();
    fetchMe(controller.signal)
      .then((nextProfile) => {
        if (controller.signal.aborted) return;
        setProfile(nextProfile);
        if (nextProfile) setSelectedCity(nextProfile.city.trim());
        setPhase("ready");
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        setAuthError(getErrorMessage(err));
        setPhase("error");
      });
    return () => controller.abort();
  }, [reloadKey]);

  // ---- Public catalog metadata ---------------------------------------------
  useEffect(() => {
    const controller = new AbortController();
    fetchCatalogMeta(controller.signal)
      .then((nextMeta) => {
        if (controller.signal.aborted) return;
        setMeta(nextMeta);
        setMetaError(null);
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        setMetaError(getErrorMessage(err));
      });
    return () => controller.abort();
  }, []);

  // ---- Reset everything on logout / expiry ----------------------------------
  const handleUnauthorized = useCallback(() => {
    const wasSignedIn = profileRef.current !== null;
    setProfile(null);
    setCart(null);
    setCartLoading(false);
    setPendingConflict(null);
    setCartOpen(false);
    setGenieOpen(false);
    setGenieSeed(null);
    setSelectedCity("");
    setHomeQuery("");
    setLoggingOut(false);
    if (wasSignedIn) {
      setNotice("Your session expired. Please log in again.");
    }
  }, []);

  const handleAuthed = useCallback((nextProfile: ProfileView) => {
    setNotice(null);
    setAuthError(null);
    setProfile(nextProfile);
    setSelectedCity(nextProfile.city.trim());
    setCart(null);
    setCartLoading(true);
    setPendingConflict(null);
    setCartOpen(false);
    setGenieOpen(false);
    setGenieSeed(null);
    setPhase("ready");
    bumpOrdersVersion();
  }, [bumpOrdersVersion]);

  const reloadSession = useCallback(() => {
    setPhase("loading");
    setAuthError(null);
    setCartLoading(true);
    setReloadKey((key) => key + 1);
  }, []);

  // ---- Cart loading ---------------------------------------------------------
  const refreshCart = useCallback(async () => {
    if (!profileRef.current) return;
    setCartLoading(true);
    try {
      const nextCart = await fetchCart();
      setCart(nextCart);
    } catch (err) {
      if (isUnauthorizedError(err)) {
        handleUnauthorized();
      } else if (!isAbort(err)) {
        pushToast(getErrorMessage(err), "error");
      }
    } finally {
      setCartLoading(false);
    }
  }, [handleUnauthorized, pushToast]);

  useEffect(() => {
    if (phase !== "ready" || !profile) return;
    const controller = new AbortController();
    fetchCart(controller.signal)
      .then((nextCart) => {
        if (controller.signal.aborted) return;
        setCart(nextCart);
      })
      .catch((err: unknown) => {
        if (isAbort(err) || controller.signal.aborted) return;
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setCartLoading(false);
      });
    return () => controller.abort();
    // profile?.id keeps the cart fetch tied to the signed-in account only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, profile?.id, handleUnauthorized]);

  const logoutUser = useCallback(async () => {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await apiLogout();
      setProfile(null);
      setCart(null);
      setCartLoading(false);
      setPendingConflict(null);
      setCartOpen(false);
      setGenieOpen(false);
      setGenieSeed(null);
      setSelectedCity("");
      setHomeQuery("");
      setNotice("You've been logged out. See you soon!");
    } catch (err) {
      if (isUnauthorizedError(err)) {
        handleUnauthorized();
      } else {
        pushToast(`Couldn't log out: ${getErrorMessage(err)}`, "error");
      }
    } finally {
      setLoggingOut(false);
    }
  }, [handleUnauthorized, loggingOut, pushToast]);

  const setServerCart = useCallback((nextCart: CartView) => {
    setCart(nextCart);
    setCartLoading(false);
  }, []);

  const updateProfileState = useCallback(
    (nextProfile: ProfileView) => {
      const previousCity = profileRef.current?.city;
      setProfile(nextProfile);
      if (nextProfile.city !== previousCity) {
        setSelectedCity(nextProfile.city.trim());
      }
      // Profile changes revalidate the cart on the server without deleting items.
      void refreshCart();
    },
    [refreshCart],
  );

  // ---- Cart mutations -------------------------------------------------------
  const addDishToCart = useCallback(
    async (
      dish: { id: string; name: string },
      quantity = 1,
      options: { replaceCart?: boolean } = {},
    ): Promise<boolean> => {
      try {
        const result = await addToCartItem(dish.id, quantity, options.replaceCart ?? false);
        setCart(result.cart);
        pushToast(`${dish.name} added to cart`, "success");
        return true;
      } catch (err) {
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return false;
        }
        if (
          err instanceof ApiError &&
          err.code === "CART_RESTAURANT_CONFLICT" &&
          !options.replaceCart
        ) {
          setPendingConflict({
            dish,
            quantity,
            currentRestaurantName: cart?.restaurant?.name ?? null,
          });
          return false;
        }
        pushToast(getErrorMessage(err), "error");
        return false;
      }
    },
    [cart?.restaurant?.name, handleUnauthorized, pushToast],
  );

  const resolveConflict = useCallback(
    async (replace: boolean) => {
      const pending = pendingConflict;
      if (!pending) return;
      setPendingConflict(null);
      if (!replace) return;
      await addDishToCart(pending.dish, pending.quantity, { replaceCart: true });
    },
    [addDishToCart, pendingConflict],
  );

  const updateCartQuantity = useCallback(
    async (dishId: string, quantity: number): Promise<boolean> => {
      try {
        const nextCart = await apiUpdateCartItem(dishId, quantity);
        setCart(nextCart);
        return true;
      } catch (err) {
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return false;
        }
        pushToast(getErrorMessage(err), "error");
        return false;
      }
    },
    [handleUnauthorized, pushToast],
  );

  const removeCartItem = useCallback(
    async (dishId: string): Promise<boolean> => {
      try {
        const nextCart = await apiRemoveCartItem(dishId);
        setCart(nextCart);
        return true;
      } catch (err) {
        if (isUnauthorizedError(err)) {
          handleUnauthorized();
          return false;
        }
        pushToast(getErrorMessage(err), "error");
        return false;
      }
    },
    [handleUnauthorized, pushToast],
  );

  const clearCart = useCallback(async (): Promise<boolean> => {
    try {
      const nextCart = await clearCartRequest();
      setCart(nextCart);
      pushToast("Cart cleared", "info");
      return true;
    } catch (err) {
      if (isUnauthorizedError(err)) {
        handleUnauthorized();
        return false;
      }
      pushToast(getErrorMessage(err), "error");
      return false;
    }
  }, [handleUnauthorized, pushToast]);

  // ---- Cart drawer + Genie ---------------------------------------------------
  const openCart = useCallback(() => setCartOpen(true), []);
  const closeCart = useCallback(() => setCartOpen(false), []);

  const openGenie = useCallback((prompt?: string) => {
    setGenieOpen(true);
    if (prompt && prompt.trim()) {
      genieSeq.current += 1;
      setGenieSeed({ id: genieSeq.current, prompt: prompt.trim() });
    }
  }, []);
  const closeGenie = useCallback(() => setGenieOpen(false), []);

  const value = useMemo<AppContextValue>(
    () => ({
      phase,
      authError,
      profile,
      notice,
      reloadSession,
      handleAuthed,
      handleUnauthorized,
      logoutUser,
      loggingOut,
      updateProfileState,
      meta,
      metaError,
      selectedCity,
      setSelectedCity,
      homeQuery,
      setHomeQuery,
      cart,
      cartLoading,
      refreshCart,
      setServerCart,
      addDishToCart,
      updateCartQuantity,
      removeCartItem,
      clearCart,
      pendingConflict,
      resolveConflict,
      cartOpen,
      openCart,
      closeCart,
      genieOpen,
      genieSeed,
      openGenie,
      closeGenie,
      ordersVersion,
      bumpOrdersVersion,
      toasts,
      pushToast,
      dismissToast,
    }),
    [
      phase,
      authError,
      profile,
      notice,
      reloadSession,
      handleAuthed,
      handleUnauthorized,
      logoutUser,
      loggingOut,
      updateProfileState,
      meta,
      metaError,
      selectedCity,
      homeQuery,
      cart,
      cartLoading,
      refreshCart,
      setServerCart,
      addDishToCart,
      updateCartQuantity,
      removeCartItem,
      clearCart,
      pendingConflict,
      resolveConflict,
      cartOpen,
      openCart,
      closeCart,
      genieOpen,
      genieSeed,
      openGenie,
      closeGenie,
      ordersVersion,
      bumpOrdersVersion,
      toasts,
      pushToast,
      dismissToast,
    ],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}
