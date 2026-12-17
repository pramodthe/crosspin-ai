"use client";
/**
 * The log-in form: email, password with show and hide, a disabled "Forgot
 * password?", inline errors, and "Try the demo as a guest". After logging in
 * it goes to `next` when that is a page on this site, otherwise to the
 * person's first workspace.
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";
import { AuthShell, FormError, GuestOption, PasswordField, SubmitButton, TextField } from "@/components/marketing/AuthForm";
import { DisabledAction } from "@/components/marketing/DisabledAction";
import { safeNextPath } from "@/lib/auth/token";
import { friendlyError, logIn } from "@/components/marketing/session";

const EMAIL_SHAPE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function LoginForm() {
  const router = useRouter();
  const next = safeNextPath(useSearchParams().get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<{ email?: string; password?: string; form?: string }>({});
  const [busy, setBusy] = useState(false);
  const emailRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const found: typeof errors = {};
    if (!email.trim()) found.email = "Enter your email.";
    else if (!EMAIL_SHAPE.test(email.trim())) found.email = "Enter an email like sam@example.com.";
    if (!password) found.password = "Enter your password.";
    setErrors(found);
    if (found.email) return emailRef.current?.focus();
    if (found.password) return passwordRef.current?.focus();

    setBusy(true);
    try {
      router.push(await logIn({ email: email.trim(), password }, next));
    } catch (err) {
      setErrors({ form: friendlyError(err) });
      setBusy(false);
    }
  }

  const signupHref = next ? `/signup?next=${encodeURIComponent(next)}` : "/signup";

  return (
    <AuthShell
      title="Log in"
      subtitle={next ? "Log in to open that page." : "Welcome back. Log in to your workspace."}
      footer={
        <>
          New here?{" "}
          <Link href={signupHref} className="rounded-[4px] font-medium text-accent hover:underline">
            Create an account
          </Link>
        </>
      }
    >
      <form noValidate onSubmit={submit} className="space-y-5">
        <TextField
          ref={emailRef}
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
          ref={passwordRef}
          label="Password"
          name="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          error={errors.password}
          aside={
            <DisabledAction reason="Not available yet" className="rounded-[4px] text-secondary font-medium text-faint">
              Forgot password?
            </DisabledAction>
          }
        />
        <FormError>{errors.form}</FormError>
        <SubmitButton busy={busy}>Log in</SubmitButton>
      </form>
      <GuestOption />
    </AuthShell>
  );
}
