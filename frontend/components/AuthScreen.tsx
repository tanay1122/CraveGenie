"use client";

import { useId, useState, type FormEvent, type ReactNode } from "react";
import { getErrorMessage, login, signup } from "@/lib/api";
import { allergenLabel, parseAllergenInput } from "@/lib/format";
import { HERO_IMAGE } from "@/lib/images";
import { DIET_OPTIONS, type Diet, type ProfileView } from "@/lib/types";
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  EyeIcon,
  EyeOffIcon,
  LockIcon,
  MapPinIcon,
  ShieldIcon,
  SparklesIcon,
  WalletIcon,
} from "./Icons";
import FoodImage from "./FoodImage";
import { BrandMark, Spinner } from "./ui";
import { useApp } from "./AppProvider";

function ErrorAlert({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="flex items-start gap-2.5 rounded-2xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-sm text-rose-800"
    >
      <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
      <span className="min-w-0 break-words">{message}</span>
    </div>
  );
}

function SubmitButton({
  pending,
  idleLabel,
  pendingLabel,
}: {
  pending: boolean;
  idleLabel: string;
  pendingLabel: string;
}) {
  return (
    <button
      type="submit"
      disabled={pending}
      className="cg-btn-primary group w-full py-3 text-[15px]"
    >
      {pending ? (
        <>
          <Spinner className="h-4 w-4" />
          {pendingLabel}
        </>
      ) : (
        <>
          {idleLabel}
          <ArrowRightIcon className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
        </>
      )}
    </button>
  );
}

function LoginForm({ onAuthed }: { onAuthed: (profile: ProfileView) => void }) {
  const idPrefix = useId();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const cleanEmail = email.trim();
    if (!cleanEmail || !password) {
      setError("Enter your email and password to log in.");
      return;
    }
    setError(null);
    setPending(true);
    try {
      const profile = await login(cleanEmail, password);
      onAuthed(profile);
    } catch (err) {
      setError(getErrorMessage(err));
      setPending(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-4">
      {error ? <ErrorAlert message={error} /> : null}

      <div>
        <label htmlFor={`${idPrefix}-email`} className="cg-label">
          Email
        </label>
        <input
          id={`${idPrefix}-email`}
          name="email"
          type="email"
          inputMode="email"
          autoComplete="email"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          placeholder="you@example.com"
          disabled={pending}
          className="cg-input"
        />
      </div>

      <div>
        <label htmlFor={`${idPrefix}-password`} className="cg-label">
          Password
        </label>
        <div className="relative">
          <input
            id={`${idPrefix}-password`}
            name="password"
            type={showPassword ? "text" : "password"}
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            placeholder="Your password"
            disabled={pending}
            className="cg-input pr-12"
          />
          <button
            type="button"
            onClick={() => setShowPassword((current) => !current)}
            aria-label={showPassword ? "Hide password" : "Show password"}
            aria-pressed={showPassword}
            className="absolute inset-y-0 right-0 flex w-12 items-center justify-center rounded-r-2xl text-[#918080] transition-colors hover:text-[#1c1c1c] focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#e23744]"
          >
            {showPassword ? <EyeOffIcon className="h-4.5 w-4.5" /> : <EyeIcon className="h-4.5 w-4.5" />}
          </button>
        </div>
      </div>

      <SubmitButton pending={pending} idleLabel="Log in" pendingLabel="Logging in…" />
    </form>
  );
}

interface SignupState {
  name: string;
  email: string;
  password: string;
  city: string;
  diet: Diet;
  budget: string;
  allergens: string;
  address: string;
}

const initialSignupState: SignupState = {
  name: "",
  email: "",
  password: "",
  city: "",
  diet: "veg",
  budget: "",
  allergens: "",
  address: "",
};

function SignupForm({ onAuthed }: { onAuthed: (profile: ProfileView) => void }) {
  const { meta } = useApp();
  const idPrefix = useId();
  const [form, setForm] = useState<SignupState>(initialSignupState);
  const [showPassword, setShowPassword] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cities = meta?.cities ?? [];
  const allergenOptions = meta?.allergens ?? [];

  function update<K extends keyof SignupState>(key: K, value: SignupState[K]) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  function toggleAllergen(allergen: string) {
    const current = parseAllergenInput(form.allergens);
    const lower = allergen.toLowerCase();
    const next = current.includes(lower)
      ? current.filter((item) => item !== lower)
      : [...current, lower];
    update("allergens", next.join(", "));
  }

  const selectedAllergens = parseAllergenInput(form.allergens);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;

    const name = form.name.trim();
    const email = form.email.trim();
    const city = form.city.trim();
    const address = form.address.trim();

    if (!name) {
      setError("Please enter your name.");
      return;
    }
    if (!email) {
      setError("Please enter your email address.");
      return;
    }
    if (!form.password) {
      setError("Please choose a password.");
      return;
    }
    if (!city) {
      setError("Please enter your city.");
      return;
    }

    let budget: number | null = null;
    if (form.budget.trim() !== "") {
      const parsed = Number(form.budget);
      if (!Number.isFinite(parsed) || !Number.isInteger(parsed) || parsed <= 0) {
        setError("Budget must be a positive whole number of rupees, or leave it blank for no cap.");
        return;
      }
      budget = parsed;
    }

    setError(null);
    setPending(true);
    try {
      const profile = await signup({
        name,
        email,
        password: form.password,
        city,
        diet: form.diet,
        allergens: parseAllergenInput(form.allergens),
        budget,
        address: address || null,
      });
      onAuthed(profile);
    } catch (err) {
      setError(getErrorMessage(err));
      setPending(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-4">
      {error ? <ErrorAlert message={error} /> : null}

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <label htmlFor={`${idPrefix}-name`} className="cg-label">
            Name
          </label>
          <input
            id={`${idPrefix}-name`}
            name="name"
            type="text"
            autoComplete="name"
            required
            maxLength={100}
            value={form.name}
            onChange={(event) => update("name", event.target.value)}
            placeholder="Your name"
            disabled={pending}
            className="cg-input"
          />
        </div>

        <div>
          <label htmlFor={`${idPrefix}-email`} className="cg-label">
            Email
          </label>
          <input
            id={`${idPrefix}-email`}
            name="email"
            type="email"
            inputMode="email"
            autoComplete="email"
            required
            value={form.email}
            onChange={(event) => update("email", event.target.value)}
            placeholder="you@example.com"
            disabled={pending}
            className="cg-input"
          />
        </div>

        <div>
          <label htmlFor={`${idPrefix}-password`} className="cg-label">
            Password
          </label>
          <div className="relative">
            <input
              id={`${idPrefix}-password`}
              name="password"
              type={showPassword ? "text" : "password"}
              autoComplete="new-password"
              required
              value={form.password}
              onChange={(event) => update("password", event.target.value)}
              placeholder="Create a password"
              disabled={pending}
              className="cg-input pr-12"
            />
            <button
              type="button"
              onClick={() => setShowPassword((current) => !current)}
              aria-label={showPassword ? "Hide password" : "Show password"}
              aria-pressed={showPassword}
              className="absolute inset-y-0 right-0 flex w-12 items-center justify-center rounded-r-2xl text-[#918080] transition-colors hover:text-[#1c1c1c] focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#e23744]"
            >
              {showPassword ? <EyeOffIcon className="h-4.5 w-4.5" /> : <EyeIcon className="h-4.5 w-4.5" />}
            </button>
          </div>
        </div>

        <div>
          <label htmlFor={`${idPrefix}-city`} className="cg-label">
            City
          </label>
          <input
            id={`${idPrefix}-city`}
            name="city"
            type="text"
            autoComplete="address-level2"
            required
            list={`${idPrefix}-city-list`}
            value={form.city}
            onChange={(event) => update("city", event.target.value)}
            placeholder="e.g. Pune"
            disabled={pending}
            className="cg-input"
          />
          {cities.length > 0 ? (
            <datalist id={`${idPrefix}-city-list`}>
              {cities.map((city) => (
                <option key={city} value={city} />
              ))}
            </datalist>
          ) : null}
          <p className="mt-1 text-xs text-[#918080]">
            Menus are live in {cities.length > 0 ? cities.join(", ") : "six cities"}.
          </p>
        </div>

        <div>
          <label htmlFor={`${idPrefix}-budget`} className="cg-label">
            Order budget <span className="font-normal text-[#918080]">(optional)</span>
          </label>
          <div className="relative">
            <span className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-[15px] text-[#918080]">
              ₹
            </span>
            <input
              id={`${idPrefix}-budget`}
              name="budget"
              type="number"
              inputMode="numeric"
              min={1}
              step={1}
              value={form.budget}
              onChange={(event) => update("budget", event.target.value)}
              placeholder="No cap"
              disabled={pending}
              className="cg-input pl-8"
            />
          </div>
          <p className="mt-1 text-xs text-[#918080]">A hard cap on order totals.</p>
        </div>

        <fieldset className="sm:col-span-2">
          <legend className="cg-label">Diet</legend>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {DIET_OPTIONS.map((option) => {
              const active = form.diet === option.value;
              return (
                <label
                  key={option.value}
                  className={`flex cursor-pointer flex-col rounded-2xl border px-3 py-2.5 transition-all focus-within:ring-2 focus-within:ring-[#e23744] focus-within:ring-offset-1 ${
                    active
                      ? "border-[#e23744] bg-[#fff4f4] text-[#1c1c1c] shadow-[0_8px_16px_-12px_rgba(226,55,68,0.8)]"
                      : "border-[#eddada] bg-white text-[#5c4b4b] hover:border-[#e23744]/40"
                  }`}
                >
                  <input
                    type="radio"
                    name="diet"
                    value={option.value}
                    checked={active}
                    onChange={() => update("diet", option.value)}
                    disabled={pending}
                    className="sr-only"
                  />
                  <span className="text-sm font-semibold">{option.label}</span>
                  <span className="mt-0.5 text-[11px] leading-snug text-[#918080]">
                    {option.description}
                  </span>
                </label>
              );
            })}
          </div>
        </fieldset>

        <div className="sm:col-span-2">
          <label htmlFor={`${idPrefix}-allergens`} className="cg-label">
            Allergens <span className="font-normal text-[#918080]">(optional)</span>
          </label>
          <input
            id={`${idPrefix}-allergens`}
            name="allergens"
            type="text"
            value={form.allergens}
            onChange={(event) => update("allergens", event.target.value)}
            placeholder="peanut, dairy, gluten"
            disabled={pending}
            aria-describedby={`${idPrefix}-allergens-hint`}
            className="cg-input"
          />
          {allergenOptions.length > 0 ? (
            <div className="mt-2 flex flex-wrap gap-1.5" role="group" aria-label="Quick add allergens">
              {allergenOptions.map((allergen) => {
                const active = selectedAllergens.includes(allergen.toLowerCase());
                return (
                  <button
                    key={allergen}
                    type="button"
                    onClick={() => toggleAllergen(allergen)}
                    aria-pressed={active}
                    disabled={pending}
                    className={`rounded-full border px-2.5 py-1 text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] focus-visible:ring-offset-1 ${
                      active
                        ? "border-[#1c1c1c] bg-[#1c1c1c] text-white"
                        : "border-[#eddada] bg-white text-[#5c4b4b] hover:border-[#e23744]/40"
                    }`}
                  >
                    {allergenLabel(allergen)}
                  </button>
                );
              })}
            </div>
          ) : null}
          <p id={`${idPrefix}-allergens-hint`} className="mt-1.5 text-xs leading-relaxed text-[#918080]">
            Leave blank if unknown — empty does not mean allergen-free. Custom allergens are
            kept and flagged as unverifiable.
          </p>
        </div>

        <div className="sm:col-span-2">
          <label htmlFor={`${idPrefix}-address`} className="cg-label">
            Delivery address <span className="font-normal text-[#918080]">(optional)</span>
          </label>
          <input
            id={`${idPrefix}-address`}
            name="address"
            type="text"
            autoComplete="street-address"
            value={form.address}
            onChange={(event) => update("address", event.target.value)}
            placeholder="Flat, street, area"
            disabled={pending}
            className="cg-input"
          />
          <p className="mt-1 text-xs text-[#918080]">
            Saved as text only — never geocoded. Add coordinates later in your profile for
            precise ETAs.
          </p>
        </div>
      </div>

      <SubmitButton pending={pending} idleLabel="Create my account" pendingLabel="Creating account…" />
    </form>
  );
}

function FeatureRow({
  icon,
  title,
  children,
}: {
  icon: ReactNode;
  title: string;
  children: ReactNode;
}) {
  return (
    <li className="flex items-start gap-3">
      <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-white/10 text-[#ff9aa2]">
        {icon}
      </span>
      <div className="min-w-0">
        <p className="text-sm font-semibold text-white">{title}</p>
        <p className="mt-0.5 text-xs leading-relaxed text-[#d9c8c8]">{children}</p>
      </div>
    </li>
  );
}

export default function AuthScreen() {
  const { handleAuthed, notice, meta } = useApp();
  const [tab, setTab] = useState<"login" | "signup">("login");
  const baseId = useId();

  return (
    <main className="flex flex-1 flex-col">
      <header className="mx-auto flex w-full max-w-6xl items-center justify-between gap-3 px-4 py-5 sm:px-6 lg:px-8">
        <div className="flex items-center gap-3">
          <BrandMark className="h-10 w-10" />
          <div>
            <p className="font-display text-lg font-extrabold leading-tight tracking-tight text-[#1c1c1c]">
              CraveGenie
            </p>
            <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-[#e23744]">
              Your cravings. One intelligent Genie.
            </p>
          </div>
        </div>
        <span className="hidden items-center gap-1.5 rounded-full border border-[#eddada] bg-white px-3 py-1.5 text-xs font-semibold text-[#5c4b4b] sm:inline-flex">
          <MapPinIcon className="h-3.5 w-3.5 text-[#e23744]" />
          {meta ? `${meta.cities.length} cities · ` : ""}Real menus, real prices
        </span>
      </header>

      <div className="mx-auto grid w-full max-w-6xl flex-1 items-start gap-6 px-4 pb-12 sm:px-6 lg:grid-cols-[minmax(0,1.02fr)_minmax(0,0.98fr)] lg:gap-10 lg:px-8 lg:py-4">
        <section className="overflow-hidden rounded-[2rem] bg-[#1c1c1c] text-white shadow-[0_30px_60px_-35px_rgba(110,22,32,0.65)]">
          <div className="relative h-52 w-full sm:h-64 lg:h-[300px]">
            <FoodImage
              src={HERO_IMAGE}
              alt="Representative photo of an Indian spread with naan and curries"
              sizes="(max-width: 1024px) 100vw, 560px"
              priority
            />
            <div
              aria-hidden="true"
              className="absolute inset-0 bg-linear-to-t from-[#1c1c1c] via-[#1c1c1c]/25 to-transparent"
            />
            <span className="absolute left-4 top-4 inline-flex items-center gap-1.5 rounded-full bg-white/95 px-3 py-1 text-[11px] font-bold text-[#1c1c1c] shadow-sm">
              <SparklesIcon className="h-3.5 w-3.5 text-[#e23744]" />
              AI food ordering, grounded in real menus
            </span>
            <p className="absolute bottom-2 right-4 text-[10px] font-medium text-white/70">
              Representative photo
            </p>
          </div>
          <div className="p-6 sm:p-8 lg:p-9">
            <h1 className="font-display text-3xl font-extrabold leading-[1.08] tracking-tight sm:text-4xl">
              Hungry? Just{" "}
              <span className="text-[#ff7a85]">tell the Genie.</span>
            </h1>
            <p className="mt-3 max-w-xl text-sm leading-relaxed text-[#d9c8c8] sm:text-[15px]">
              Describe what you&apos;re craving in plain language. CraveGenie searches real
              restaurants, checks every dish against your diet, allergens and budget, and only
              places your order after you explicitly confirm.
            </p>

            <ul className="mt-6 grid gap-3.5 sm:grid-cols-3 lg:grid-cols-1 xl:grid-cols-3">
              <FeatureRow icon={<ShieldIcon className="h-4 w-4" />} title="Knows your plate">
                Diet, Jain and allergen checks on every dish, server-side.
              </FeatureRow>
              <FeatureRow icon={<WalletIcon className="h-4 w-4" />} title="Respects your budget">
                Your cap is enforced on cart, preview and order.
              </FeatureRow>
              <FeatureRow icon={<CheckCircleIcon className="h-4 w-4" />} title="Confirms first">
                Preview, then a second yes for orders above ₹2,000.
              </FeatureRow>
            </ul>

            <p className="mt-6 border-t border-white/10 pt-4 text-[11px] leading-relaxed text-[#b8a8a8]">
              {meta
                ? `${meta.cities.length} cities · ${meta.cuisines.length} cuisines · menus served straight from the dataset.`
                : "Menus served straight from the dataset."}{" "}
              No invented restaurants, prices or fees.
            </p>
          </div>
        </section>

        <section
          aria-label="Account access"
          className="rounded-[2rem] border border-[#f1e1e1] bg-white p-5 shadow-[0_30px_60px_-40px_rgba(128,24,36,0.5)] sm:p-7"
        >
          <div className="mb-5">
            <p className="cg-eyebrow">{tab === "login" ? "Welcome back" : "Join the table"}</p>
            <h2 className="mt-1 font-display text-2xl font-extrabold tracking-tight text-[#1c1c1c] sm:text-[28px]">
              {tab === "login" ? "Log in to your Genie" : "Create your account"}
            </h2>
            <p className="mt-1 text-sm text-[#7d6a6a]">
              {tab === "login"
                ? "Pick up your cart and cravings where you left off."
                : "Set your diet, allergens and budget once — the Genie remembers."}
            </p>
          </div>

          {notice ? (
            <div
              role="status"
              className="mb-4 rounded-2xl border border-[#f7c9cd] bg-[#fff4f4] px-3.5 py-3 text-sm text-[#8f1f27]"
            >
              {notice}
            </div>
          ) : null}

          <div
            role="tablist"
            aria-label="Log in or sign up"
            className="mb-5 grid grid-cols-2 gap-1 rounded-2xl bg-[#fbf0f0] p-1"
          >
            <button
              type="button"
              role="tab"
              id={`${baseId}-tab-login`}
              aria-selected={tab === "login"}
              aria-controls={`${baseId}-panel`}
              onClick={() => setTab("login")}
              className={`rounded-xl px-3 py-2.5 text-sm font-semibold transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] ${
                tab === "login"
                  ? "bg-white text-[#1c1c1c] shadow-sm"
                  : "text-[#7d6a6a] hover:text-[#1c1c1c]"
              }`}
            >
              Log in
            </button>
            <button
              type="button"
              role="tab"
              id={`${baseId}-tab-signup`}
              aria-selected={tab === "signup"}
              aria-controls={`${baseId}-panel`}
              onClick={() => setTab("signup")}
              className={`rounded-xl px-3 py-2.5 text-sm font-semibold transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-[#e23744] ${
                tab === "signup"
                  ? "bg-white text-[#1c1c1c] shadow-sm"
                  : "text-[#7d6a6a] hover:text-[#1c1c1c]"
              }`}
            >
              Sign up
            </button>
          </div>

          <div
            id={`${baseId}-panel`}
            role="tabpanel"
            aria-labelledby={tab === "login" ? `${baseId}-tab-login` : `${baseId}-tab-signup`}
          >
            {tab === "login" ? (
              <LoginForm key="login" onAuthed={handleAuthed} />
            ) : (
              <SignupForm key="signup" onAuthed={handleAuthed} />
            )}
          </div>

          <p className="mt-5 flex items-start gap-2 border-t border-[#f9eded] pt-4 text-xs leading-relaxed text-[#918080]">
            <LockIcon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
            <span>
              Sessions use a secure HttpOnly cookie through this site&apos;s same-origin API.
              Passwords and session tokens are never stored in browser storage.
            </span>
          </p>
        </section>
      </div>
    </main>
  );
}
