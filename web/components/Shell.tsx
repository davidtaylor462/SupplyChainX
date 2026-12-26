"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { get, session, signOut, type Role } from "@/lib/api";

/** Header, sign-in guard and the fake-mode banner around every signed-in page. */
export function Shell({ children }: { children: (role: Role) => React.ReactNode }) {
  const router = useRouter();
  const [role, setRole] = useState<Role | null>(null);
  const [scripted, setScripted] = useState(false);

  useEffect(() => {
    const current = session();
    if (!current) router.replace("/login");
    else setRole(current.role);
    get<{ llm_mode: string }>("/meta").then((meta) => setScripted(meta.llm_mode === "fake"), () => {});
  }, [router]);

  if (!role) return null;
  return (
    <>
      <header className="bar">
        <Link href="/" className="brand">SupplyChainX</Link>
        <nav>
          <Link href="/">Overview</Link>
          {role !== "viewer" && <Link href="/disruptions/new">Report a delay</Link>}
          <button type="button" onClick={signOut}>Sign out ({role})</button>
        </nav>
      </header>
      {scripted && (
        <p className="banner">Fake mode: these are scripted agent responses, not a language model.</p>
      )}
      <main>{children(role)}</main>
    </>
  );
}
