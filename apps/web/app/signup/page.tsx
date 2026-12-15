/**
 * Sign up (docs/ui-redesign-v3.md section 4). The form reads `?next=`, so it
 * renders inside a Suspense boundary.
 */
import type { Metadata } from "next";
import { Suspense } from "react";
import { SignupForm } from "./signup-form";

export const metadata: Metadata = { title: "Sign up | Design Review Canvas" };

export default function SignupPage() {
  return (
    <Suspense>
      <SignupForm />
    </Suspense>
  );
}
