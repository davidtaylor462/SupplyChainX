"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { DisruptionForm } from "@/components/DisruptionForm";
import { Shell } from "@/components/Shell";
import { post } from "@/lib/api";

function NewDisruption() {
  const router = useRouter();
  const [notice, setNotice] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  async function start(body: object) {
    const { run_id } = await post<{ run_id: string }>("/disruptions", body);
    router.push(`/runs/${run_id}`);
  }

  return (
    <>
      <h1>Report a delay</h1>
      <div className="columns">
        <section className="panel">
          <h2>Enter the details</h2>
          <DisruptionForm submitLabel="Analyze the delay" onSubmit={(d) => start({ disruption: d })} />
        </section>
        <section className="panel">
          <h2>Or paste the supplier&apos;s notice</h2>
          <label className="field">
            Notice text
            <textarea rows={8} maxLength={5000} value={notice} onChange={(e) => setNotice(e.target.value)} />
          </label>
          {problem && <p role="alert" className="bad">{problem}</p>}
          <button type="button" className="primary" disabled={!notice.trim()}
            onClick={() => start({ notice }).catch((e: Error) => setProblem(e.message))}>
            Read the notice
          </button>
          <p>You confirm what was read before anything is calculated.</p>
        </section>
      </div>
    </>
  );
}

export default function Page() {
  return <Shell>{() => <NewDisruption />}</Shell>;
}
