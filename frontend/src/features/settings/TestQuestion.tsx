import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { $api, fetchClient } from "@/api/client";
import { Answered } from "@/features/ucl/Question";
import { relTime } from "@/shared/format";

/** Try the phone message that asks about transfers, without waiting for a deadline. */
export function TestQuestion() {
  const [params] = useSearchParams();
  const demo = $api.useQuery("get", "/api/session", {}, { staleTime: 5 * 60_000 }).data?.demo;
  // the answer comes in from the phone, also while this page stays in view: it asks often
  // for two minutes, then once a minute, until it's there. A hidden page doesn't ask.
  const q = $api.useQuery("get", "/api/settings/test-question", {}, {
    refetchOnWindowFocus: "always",
    refetchInterval: ({ state: { data } }) =>
      !data?.sent || data.result ? false : Date.now() - Date.parse(data.sent) < 120_000 ? 4_000 : 60_000,
  });
  const [state, setState] = useState<"" | "busy" | "sent" | "failed">("");
  const opened = params.get("question"); // from the phone: its Choose button, or the message after an answer
  const card = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (opened && demo === false) card.current?.scrollIntoView({ block: "center" });
  }, [opened, demo]);
  if (demo !== false) return null;

  async function send() {
    setState("busy");
    const ok = await fetchClient.POST("/api/settings/test-question").then((r) => r.response.ok, () => false);
    setState(ok ? "sent" : "failed");
    if (ok) void q.refetch();
  }

  const { sent, result } = q.data ?? {};
  return (
    <>
    <div ref={card} className="card space-y-3 p-4 text-sm">
      <div className="font-medium">Champions League question on your phone</div>
      <p className="text-[var(--muted)]">
        After each deadline your phone asks if you made the suggested transfers. Try it here: on the iPhone, press and
        hold the message to see its buttons. After Yes or No, a second message says what was saved.
      </p>
      <button type="button" className="btn" disabled={state === "busy"} onClick={() => void send()}>
        Send a test question
      </button>
      <div role="status" className="space-y-1">
        {opened === "choose" && <p>“Choose” works: it opened this page.</p>}
        {state === "failed" ? <p>The message couldn&apos;t be sent. Try again later.</p>
          : result ? <p>{result}.</p>
          : sent ? <p>Sent {relTime(sent)}. No answer yet.</p> : null}
      </div>
    </div>
    <Answered />
    </>
  );
}
