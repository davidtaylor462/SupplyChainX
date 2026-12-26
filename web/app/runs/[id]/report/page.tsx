"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { Shell } from "@/components/Shell";
import { get } from "@/lib/api";

function Report({ id }: { id: string }) {
  const [text, setText] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    get<{ report: string }>(`/runs/${id}/report`)
      .then((r) => setText(r.report), (e: Error) => setProblem(e.message));
  }, [id]);

  return (
    <>
      <p><Link href={`/runs/${id}`}>Back to the run</Link></p>
      <article className="panel report">
        <h1>Disruption report</h1>
        {problem && <p role="alert" className="bad">{problem}</p>}
        {text?.split(/\n{2,}/).map((block, index) => {
          const heading = block.match(/^#+ (.*)/);
          if (!heading) return <p key={index}>{block}</p>;
          const rest = block.slice(heading[0].length).trim();
          return <section key={index}><h2>{heading[1]}</h2>{rest && <p>{rest}</p>}</section>;
        })}
      </article>
    </>
  );
}

export default function Page() {
  const { id } = useParams<{ id: string }>();
  return <Shell>{() => <Report id={id} />}</Shell>;
}
