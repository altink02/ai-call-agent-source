"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

/**
 * Home's single "Open agent test" shortcut (V2 §3).
 *
 * Remembers the agent the owner last worked on (`aca.lastAgentId`, written by
 * the agent workspace) and deep-links straight to its Voice & Test section.
 * Never picks an arbitrary first published agent when a remembered selection
 * exists; falls back published-first only when nothing was ever opened.
 */
export function OpenAgentTest({
  agents,
  label,
}: {
  agents: Array<{ id: string; name: string; status: string }>;
  label: string;
}) {
  const [href, setHref] = useState<string | null>(null);
  const [agentName, setAgentName] = useState<string | null>(null);

  useEffect(() => {
    let last: string | null = null;
    try {
      last = localStorage.getItem("aca.lastAgentId");
    } catch {
      last = null;
    }
    const remembered = last ? agents.find((a) => a.id === last) : undefined;
    const target = remembered ?? agents.find((a) => a.status === "published") ?? agents[0];
    if (target) {
      setHref(`/agents/${target.id}?section=voice_test`);
      setAgentName(target.name);
    } else {
      setHref("/agents");
      setAgentName(null);
    }
  }, [agents]);

  if (!href) {
    return (
      <span className="inline-flex items-center rounded-md bg-accent/60 px-4 py-2 text-sm font-medium text-white">
        {label}
      </span>
    );
  }

  return (
    <Link
      href={href}
      className="inline-flex items-center gap-2 rounded-md bg-accent px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90"
      data-testid="open-agent-test"
    >
      {label}
      {agentName ? <span className="opacity-80">· {agentName}</span> : null}
    </Link>
  );
}
