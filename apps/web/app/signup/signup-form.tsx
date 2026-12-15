"use client";
/**
 * The sign-up form: name, email and password (at least 10 characters), inline
 * errors, and "Try the demo as a guest". Signing up creates the person's first
 * workspace, and the page goes straight to it.
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";
import { AuthShell, FormError, GuestOption, PasswordField, SubmitButton, TextField } from "@/components/marketing/AuthForm";
import { safeNextPath } from "@/lib/auth/token";
import { friendlyError, signUp } from "@/components/marketing/session";
import { ApiError } from "@/lib/api/client";

const EMAIL_SHAPE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
/** The server's minimum (apps/api auth/passwords.py). */
const MIN_PASSWORD = 10;

type Errors = { name?: string; email?: string; password?: string; form?: string };

export function SignupForm() {
  const router = useRouter();
  const next = safeNextPath(useSearchParams().get("next"));
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [busy, setBusy] = useState(false);
  const refs = { name: useRef<HTMLInputElement>(null), email: useRef<HTMLInputElement>(null), password: useRef<HTMLInputElement>(null) };

  async function submit(e: FormEvent) {
    e.preventDefault();
    const found: Errors = {};
    if (!name.trim()) found.name = "Enter your name.";
    if (!email.trim()) found.email = "Enter your email.";
    else if (!EMAIL_SHAPE.test(email.trim())) found.email = "Enter an email like sam@example.com.";
    if (password.length < MIN_PASSWORD) found.password = `Use at least ${MIN_PASSWORD} characters.`;
    setErrors(found);
    const first = (["name", "email", "password"] as const).find((k) => found[k]);
    if (first) return refs[first].current?.focus();

    setBusy(true);
    try {
      router.push(await signUp({ name: name.trim(), email: email.trim(), password }));
    } catch (err) {
      setErrors(placeError(err));
      setBusy(false);
    }
  }

  const loginHref = next ? `/login?next=${encodeURIComponent(next)}` : "/login";

  return (
    <AuthShell
      title="Create your account"
      subtitle="Your first workspace is ready as soon as you sign up."
      footer={
        <>
          Already have an account?{" "}
          <Link href={loginHref} className="rounded-[4px] font-medium text-accent hover:underline">
            Log in
          </Link>
        </>
      }
    >
      <form noValidate onSubmit={submit} className="space-y-5">
        <TextField ref={refs.name} label="Name" name="name" autoComplete="name" placeholder="Sam Drafter" value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
        <TextField
          ref={refs.email}
          label="Email"
          type="email"
          name="email"
          autoComplete="email"
          inputMode="email"
          placeholder="sam@example.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          error={errors.email}
        />
        <PasswordField
          ref={refs.password}
          label="Password"
          name="password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          error={errors.password}
          hint={`At least ${MIN_PASSWORD} characters.`}
        />
        <FormError>
          {errors.form === TAKEN ? (
            <>
              An account with this email already exists.{" "}
              <Link href={loginHref} className="font-medium underline">
                Log in instead
              </Link>
            </>
          ) : (
            errors.form
          )}
        </FormError>
        <SubmitButton busy={busy}>Create account</SubmitButton>
      </form>
      <GuestOption />
    </AuthShell>
  );
}

const TAKEN = "taken";

/** Put the server's answer next to the field it is about, or at the form. */
function placeError(err: unknown): Errors {
  if (err instanceof ApiError) {
    if (err.status === 409) return { form: TAKEN };
    if (err.status === 400) {
      const text = err.message.toLowerCase();
      if (text.includes("password")) return { password: err.message };
      if (text.includes("email")) return { email: err.message };
      if (text.includes("name")) return { name: err.message };
    }
  }
  return { form: friendlyError(err) };
}
