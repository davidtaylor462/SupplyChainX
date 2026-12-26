"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { signIn } from "@/lib/api";

export default function Login() {
  const router = useRouter();
  const [problem, setProblem] = useState<string | null>(null);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      await signIn(String(form.get("username")), String(form.get("password")));
      router.push("/");
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "Sign-in failed.");
    }
  }

  return (
    <main>
      <form onSubmit={submit} className="panel narrow">
        <h2>Sign in to SupplyChainX</h2>
        <label className="field">Username<input name="username" autoComplete="username" required /></label>
        <label className="field">
          Password<input name="password" type="password" autoComplete="current-password" required />
        </label>
        {problem && <p role="alert" className="bad">{problem}</p>}
        <button type="submit" className="primary">Sign in</button>
      </form>
    </main>
  );
}
