/**
 * Log in (docs/ui-redesign-v3.md section 4). The form reads `?next=`, so it
 * renders inside a Suspense boundary.
 */
import type { Metadata } from "next";
import { Suspense } from "react";
import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Log in | Design Review Canvas" };

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
