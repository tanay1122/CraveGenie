"use client";

import { useId, useState, type FormEvent } from "react";
import { getErrorMessage, isUnauthorizedError, updateMe } from "@/lib/api";
import {
  allergenLabel,
  dietLabel,
  formatDateTime,
  formatRupees,
  initialsFor,
  parseAllergenInput,
} from "@/lib/format";
import {
  DIET_OPTIONS,
  type ProfileUpdate,
  type ProfileView,
} from "@/lib/types";
import { useApp } from "./AppProvider";
import {
  AlertTriangleIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  LogoutIcon,
  MapPinIcon,
  PencilIcon,
  ShieldIcon,
  UserIcon,
  WalletIcon,
} from "./Icons";
import { Spinner } from "./ui";

interface ProfileFormState {
  name: string;
  city: string;
  diet: string;
  budget: string;
  allergensText: string;
  address: string;
  lat: string;
  lng: string;
}

function toForm(profile: ProfileView): ProfileFormState {
  return {
    name: profile.name,
    city: profile.city,
    diet: profile.diet || "veg",
    budget: profile.budget === null ? "" : String(profile.budget),
    allergensText: profile.allergens.join(", "),
    address: profile.address ?? "",
    lat: profile.lat === null ? "" : String(profile.lat),
    lng: profile.lng === null ? "" : String(profile.lng),
  };
}

function formatCoord(value: number): string {
  return value.toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
}

function ProfilePageContent({ profile }: { profile: ProfileView }) {
  const idPrefix = useId();
  const { meta, updateProfileState, handleUnauthorized, logoutUser, loggingOut } =
    useApp();

  const [form, setForm] = useState<ProfileFormState>(() => toForm(profile));
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  function update<K extends keyof ProfileFormState>(
    key: K,
    value: ProfileFormState[K],
  ) {
    setForm((current) => ({ ...current, [key]: value }));
    if (success) setSuccess(null);
  }

  const parsedAllergens = parseAllergenInput(form.allergensText);
  const commonAllergens = meta?.allergens ?? [
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
  ];

  function toggleAllergen(allergen: string) {
    const key = allergen.toLowerCase();
    const current = parseAllergenInput(form.allergensText);
    const next = current.includes(key)
      ? current.filter((item) => item !== key)
      : [...current, key];
    update("allergensText", next.join(", "));
  }

  function resetForm() {
    setForm(toForm(profile));
    setError(null);
    setSuccess(null);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;

    const name = form.name.trim();
    const city = form.city.trim();
    const address = form.address.trim();

    if (!name) {
      setError("Name can't be empty.");
      return;
    }
    if (!city) {
      setError("City can't be empty.");
      return;
    }
    if (address.length > 500) {
      setError("Address must be 500 characters or fewer.");
      return;
    }

    let budget: number | null = null;
    if (form.budget.trim() !== "") {
      const parsedBudget = Number(form.budget);
      if (
        !Number.isFinite(parsedBudget) ||
        !Number.isInteger(parsedBudget) ||
        !Number.isSafeInteger(parsedBudget) ||
        parsedBudget <= 0
      ) {
        setError(
          "Budget must be a positive whole number of rupees, or left blank for no cap.",
        );
        return;
      }
      budget = parsedBudget;
    }

    const latText = form.lat.trim();
    const lngText = form.lng.trim();
    let lat: number | null = null;
    let lng: number | null = null;
    if ((latText === "") !== (lngText === "")) {
      setError("Enter both latitude and longitude, or leave both blank.");
      return;
    }
    if (latText !== "" && lngText !== "") {
      const parsedLat = Number(latText);
      const parsedLng = Number(lngText);
      if (!Number.isFinite(parsedLat) || !Number.isFinite(parsedLng)) {
        setError("Latitude and longitude must be valid numbers.");
        return;
      }
      if (parsedLat < -90 || parsedLat > 90) {
        setError("Latitude must be between -90 and 90.");
        return;
      }
      if (parsedLng < -180 || parsedLng > 180) {
        setError("Longitude must be between -180 and 180.");
        return;
      }
      lat = parsedLat;
      lng = parsedLng;
    }

    const payload: ProfileUpdate = {
      name,
      city,
      diet: form.diet,
      budget,
      allergens: parseAllergenInput(form.allergensText),
      address: address || null,
      lat,
      lng,
    };

    setError(null);
    setSuccess(null);
    setPending(true);
    try {
      const updated = await updateMe(payload);
      updateProfileState(updated);
      setForm(toForm(updated));
      setSuccess(
        "Profile saved. Your cart has been revalidated with the new diet, allergen and budget settings.",
      );
    } catch (err) {
      if (isUnauthorizedError(err)) {
        handleUnauthorized();
        return;
      }
      setError(getErrorMessage(err));
    } finally {
      setPending(false);
    }
  }

  const hasCoordinates = profile.lat !== null && profile.lng !== null;
  const knownDiet = DIET_OPTIONS.some((option) => option.value === profile.diet);
  const formKnownDiet = DIET_OPTIONS.some((option) => option.value === form.diet);
  const dietDescription =
    DIET_OPTIONS.find((option) => option.value === profile.diet)?.description ?? null;

  const inputClass = "cg-input";
  const labelClass = "cg-label";

  return (
    <div className="mx-auto w-full max-w-6xl px-4 py-5 sm:px-6 sm:py-8 lg:px-8">
      <div>
        <p className="cg-eyebrow">Profile</p>
        <h1 className="mt-1 font-display text-[28px] font-extrabold leading-tight tracking-tight text-[#1c1c1c] sm:text-4xl">
          Your profile
        </h1>
        <p className="mt-1.5 max-w-2xl text-sm leading-relaxed text-[#7d6a6a]">
          Your diet, allergens, budget and location power every safety check on the server.
          Changes revalidate your cart without deleting items.
        </p>
      </div>

      <div className="mt-6 grid items-start gap-6 lg:grid-cols-[0.9fr_1.1fr]">
        {/* Summary */}
        <section aria-labelledby="account-summary-heading" className="cg-card overflow-hidden">
          <div className="border-b border-[#f1e1e1] bg-[#fff8f8] px-5 py-5 sm:px-6">
            <div className="flex items-center gap-4">
              <span className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full bg-[#1c1c1c] font-display text-lg font-extrabold text-white ring-4 ring-[#fff0f1]">
                {initialsFor(profile.name)}
              </span>
              <div className="min-w-0">
                <h2
                  id="account-summary-heading"
                  className="break-words font-display text-xl font-extrabold tracking-tight text-[#1c1c1c]"
                >
                  {profile.name || "CraveGenie user"}
                </h2>
                <p className="break-all text-sm text-[#7d6a6a]">{profile.email}</p>
                {profile.created_at ? (
                  <p className="mt-0.5 text-[11px] text-[#a39292]">
                    Member since {formatDateTime(profile.created_at)}
                  </p>
                ) : null}
              </div>
            </div>
          </div>

          <div className="space-y-4 px-5 py-5 sm:px-6">
            <dl className="space-y-3.5">
              <div className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744]">
                  <MapPinIcon className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                    City
                  </dt>
                  <dd className="mt-0.5 break-words text-sm font-semibold text-[#1c1c1c]">
                    {profile.city || "Not set"}
                  </dd>
                  <dd className="text-[11px] leading-relaxed text-[#918080]">
                    Used as your search default. If it matches one of the dataset cities,
                    its centre is the fallback for ETA.
                  </dd>
                </div>
              </div>

              <div className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744]">
                  <ShieldIcon className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                    Diet
                  </dt>
                  <dd className="mt-0.5 flex flex-wrap items-center gap-2">
                    <span className="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-bold text-emerald-800">
                      {dietLabel(profile.diet)}
                    </span>
                    {!knownDiet && profile.diet ? (
                      <span className="text-[10px] text-[#a39292]">(custom)</span>
                    ) : null}
                  </dd>
                  {dietDescription ? (
                    <dd className="text-[11px] leading-relaxed text-[#918080]">
                      {dietDescription}
                    </dd>
                  ) : null}
                </div>
              </div>

              <div className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744]">
                  <WalletIcon className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                    Order budget
                  </dt>
                  <dd className="mt-0.5 text-sm font-semibold text-[#1c1c1c]">
                    {profile.budget === null
                      ? "No cap"
                      : `${formatRupees(profile.budget)} hard cap`}
                  </dd>
                  <dd className="text-[11px] leading-relaxed text-[#918080]">
                    Enforced on cart changes, previews and order placement.
                  </dd>
                </div>
              </div>

              <div className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744]">
                  <ShieldIcon className="h-4 w-4" />
                </span>
                <div className="min-w-0 flex-1">
                  <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                    Allergens
                  </dt>
                  {profile.allergens.length > 0 ? (
                    <dd className="mt-1.5 flex flex-wrap gap-1.5">
                      {profile.allergens.map((allergen) => (
                        <span
                          key={allergen}
                          className="inline-flex items-center rounded-full border border-rose-200 bg-rose-50 px-2.5 py-0.5 text-xs font-semibold text-rose-800"
                        >
                          {allergenLabel(allergen)}
                        </span>
                      ))}
                    </dd>
                  ) : (
                    <dd className="mt-1.5 flex items-start gap-1.5 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] leading-relaxed text-amber-900">
                      <AlertTriangleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>
                        No allergens listed. That&apos;s treated as <strong>unknown</strong>{" "}
                        — never as allergen-free.
                      </span>
                    </dd>
                  )}
                  <dd className="mt-1 text-[11px] leading-relaxed text-[#918080]">
                    Dataset-declared allergens only; dishes with none are unknown, not
                    allergen-free.
                  </dd>
                </div>
              </div>

              <div className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#fff0f1] text-[#e23744]">
                  <MapPinIcon className="h-4 w-4" />
                </span>
                <div className="min-w-0 flex-1">
                  <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[#a39292]">
                    Delivery address &amp; ETA location
                  </dt>
                  <dd className="mt-0.5 break-words text-sm text-[#2d2424]">
                    {profile.address ?? "No address saved (optional, text only)"}
                  </dd>
                  <dd className="mt-1 text-[11px] leading-relaxed text-[#918080]">
                    {hasCoordinates && profile.lat !== null && profile.lng !== null ? (
                      <>
                        ETA uses your saved coordinates:{" "}
                        <span className="font-mono text-[#5c4b4b]">
                          {formatCoord(profile.lat)}, {formatCoord(profile.lng)}
                        </span>
                        .
                      </>
                    ) : (
                      "ETA falls back to your city centre when it is one of the dataset cities; otherwise ETA is unavailable. Your address is never geocoded."
                    )}
                  </dd>
                </div>
              </div>
            </dl>

            <div className="border-t border-[#f1e1e1] pt-4">
              <button
                type="button"
                onClick={() => void logoutUser()}
                disabled={loggingOut}
                className="cg-btn-secondary w-full border-rose-200 text-rose-700 hover:border-rose-300 hover:bg-rose-50"
              >
                {loggingOut ? (
                  <>
                    <Spinner className="h-4 w-4" />
                    Logging out…
                  </>
                ) : (
                  <>
                    <LogoutIcon className="h-4 w-4" />
                    Log out
                  </>
                )}
              </button>
              <p className="mt-2 text-center text-[11px] leading-relaxed text-[#918080]">
                Sessions use a secure HttpOnly cookie. Logging out revokes this session
                token on the server.
              </p>
            </div>
          </div>
        </section>

        {/* Edit form */}
        <section aria-labelledby="edit-profile-heading" className="cg-card overflow-hidden">
          <header className="flex items-center gap-3 border-b border-[#f1e1e1] px-5 py-4 sm:px-6">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-[#fff0f1] text-[#e23744]">
              <PencilIcon className="h-5 w-5" />
            </span>
            <div className="min-w-0">
              <h2
                id="edit-profile-heading"
                className="font-display text-lg font-extrabold tracking-tight text-[#1c1c1c]"
              >
                Edit details
              </h2>
              <p className="text-xs text-[#7d6a6a]">
                Saved changes apply immediately to menus, cart checks and checkout.
              </p>
            </div>
          </header>

          <form onSubmit={handleSubmit} noValidate className="space-y-4 px-5 py-5 sm:px-6">
            {error ? (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-2xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-xs leading-relaxed text-rose-800"
              >
                <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                <span className="min-w-0 break-words">{error}</span>
              </div>
            ) : null}
            {success ? (
              <div
                role="status"
                className="flex items-start gap-2 rounded-2xl border border-emerald-200 bg-emerald-50 px-3.5 py-3 text-xs leading-relaxed text-emerald-800"
              >
                <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                <span className="min-w-0 break-words">{success}</span>
              </div>
            ) : null}

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor={`${idPrefix}-name`} className={labelClass}>
                  Name
                </label>
                <input
                  id={`${idPrefix}-name`}
                  type="text"
                  autoComplete="name"
                  required
                  maxLength={100}
                  value={form.name}
                  onChange={(event) => update("name", event.target.value)}
                  disabled={pending}
                  className={inputClass}
                />
              </div>
              <div>
                <label htmlFor={`${idPrefix}-city`} className={labelClass}>
                  City
                </label>
                <input
                  id={`${idPrefix}-city`}
                  type="text"
                  autoComplete="address-level2"
                  required
                  maxLength={80}
                  value={form.city}
                  onChange={(event) => update("city", event.target.value)}
                  disabled={pending}
                  className={inputClass}
                />
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor={`${idPrefix}-diet`} className={labelClass}>
                  Diet
                </label>
                <div className="relative">
                  <select
                    id={`${idPrefix}-diet`}
                    value={form.diet}
                    onChange={(event) => update("diet", event.target.value)}
                    disabled={pending}
                    className={`${inputClass} appearance-none pr-10`}
                  >
                    {!formKnownDiet ? (
                      <option value={form.diet}>{dietLabel(form.diet)}</option>
                    ) : null}
                    {DIET_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                  <ChevronDownIcon className="pointer-events-none absolute right-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#918080]" />
                </div>
              </div>
              <div>
                <label htmlFor={`${idPrefix}-budget`} className={labelClass}>
                  Order budget{" "}
                  <span className="font-normal text-[#a39292]">(₹, optional)</span>
                </label>
                <div className="relative">
                  <span className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-sm font-semibold text-[#a39292]">
                    ₹
                  </span>
                  <input
                    id={`${idPrefix}-budget`}
                    type="number"
                    inputMode="numeric"
                    min={1}
                    step={1}
                    value={form.budget}
                    onChange={(event) => update("budget", event.target.value)}
                    placeholder="No cap"
                    disabled={pending}
                    className={`${inputClass} pl-8`}
                  />
                </div>
                <p className="mt-1 text-[11px] leading-relaxed text-[#918080]">
                  Hard cap on order total. Leave blank for no cap.
                </p>
              </div>
            </div>

            <div>
              <label htmlFor={`${idPrefix}-allergens`} className={labelClass}>
                Allergens
              </label>
              <div
                className="mb-2 flex flex-wrap gap-1.5"
                role="group"
                aria-label="Common allergens"
              >
                {commonAllergens.map((allergen) => {
                  const active = parsedAllergens.includes(allergen.toLowerCase());
                  return (
                    <button
                      key={allergen}
                      type="button"
                      aria-pressed={active}
                      onClick={() => toggleAllergen(allergen)}
                      disabled={pending}
                      className={`rounded-full border px-3 py-1.5 text-xs font-semibold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] disabled:opacity-60 ${
                        active
                          ? "border-rose-300 bg-rose-100 text-rose-900"
                          : "border-[#eddada] bg-white text-[#5c4b4b] hover:border-[#e23744]/45 hover:bg-[#fff7f7]"
                      }`}
                    >
                      {active ? "✓ " : "+ "}
                      {allergenLabel(allergen)}
                    </button>
                  );
                })}
              </div>
              <input
                id={`${idPrefix}-allergens`}
                type="text"
                value={form.allergensText}
                onChange={(event) => update("allergensText", event.target.value)}
                placeholder="peanut, dairy, gluten"
                disabled={pending}
                aria-describedby={`${idPrefix}-allergens-hint`}
                className={inputClass}
              />
              <p
                id={`${idPrefix}-allergens-hint`}
                className="mt-1 text-[11px] leading-relaxed text-[#918080]"
              >
                Comma-separated. Common aliases (peanuts → peanut, milk → dairy) and custom
                allergens are normalized by the server. Leave blank if unknown — that is
                never treated as allergen-free.
              </p>
            </div>

            <div>
              <label htmlFor={`${idPrefix}-address`} className={labelClass}>
                Delivery address{" "}
                <span className="font-normal text-[#a39292]">(optional, text only)</span>
              </label>
              <input
                id={`${idPrefix}-address`}
                type="text"
                autoComplete="street-address"
                maxLength={500}
                value={form.address}
                onChange={(event) => update("address", event.target.value)}
                placeholder="Flat, street, area"
                disabled={pending}
                className={inputClass}
              />
              <p className="mt-1 text-[11px] leading-relaxed text-[#918080]">
                Stored as text only and never geocoded. Clear the field to remove it.
              </p>
            </div>

            <fieldset className="rounded-2xl border border-[#f1e1e1] bg-[#fff8f8] p-3.5">
              <legend className="px-1.5 text-[13px] font-semibold text-[#2d2424]">
                Coordinates{" "}
                <span className="font-normal text-[#a39292]">(optional, for ETA)</span>
              </legend>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label htmlFor={`${idPrefix}-lat`} className={labelClass}>
                    Latitude
                  </label>
                  <input
                    id={`${idPrefix}-lat`}
                    type="number"
                    inputMode="decimal"
                    step="any"
                    min={-90}
                    max={90}
                    value={form.lat}
                    onChange={(event) => update("lat", event.target.value)}
                    placeholder="e.g. 18.5204"
                    disabled={pending}
                    aria-describedby={`${idPrefix}-coords-hint`}
                    className={inputClass}
                  />
                </div>
                <div>
                  <label htmlFor={`${idPrefix}-lng`} className={labelClass}>
                    Longitude
                  </label>
                  <input
                    id={`${idPrefix}-lng`}
                    type="number"
                    inputMode="decimal"
                    step="any"
                    min={-180}
                    max={180}
                    value={form.lng}
                    onChange={(event) => update("lng", event.target.value)}
                    placeholder="e.g. 73.8567"
                    disabled={pending}
                    aria-describedby={`${idPrefix}-coords-hint`}
                    className={inputClass}
                  />
                </div>
              </div>
              <p
                id={`${idPrefix}-coords-hint`}
                className="mt-2 text-[11px] leading-relaxed text-[#918080]"
              >
                Fill in both latitude and longitude, or leave both blank. Leave blank to use
                your city&apos;s centre for ETA when available. Clear both to remove saved
                coordinates.
              </p>
            </fieldset>

            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <button type="submit" disabled={pending} className="cg-btn-primary px-5 py-3">
                {pending ? (
                  <>
                    <Spinner className="h-4 w-4" />
                    Saving…
                  </>
                ) : (
                  "Save changes"
                )}
              </button>
              <button
                type="button"
                onClick={resetForm}
                disabled={pending}
                className="cg-btn-secondary px-5 py-3"
              >
                Reset
              </button>
              <span className="flex items-center gap-1.5 text-[11px] text-[#918080]">
                <UserIcon className="h-3.5 w-3.5" />
                Signed in as {profile.email}
              </span>
            </div>
          </form>
        </section>
      </div>
    </div>
  );
}

export default function ProfilePage() {
  const { profile } = useApp();
  if (!profile) return null;
  return <ProfilePageContent profile={profile} />;
}
