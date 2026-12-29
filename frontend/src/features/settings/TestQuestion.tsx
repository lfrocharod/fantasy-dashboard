import { useState } from "react";
import { useSearchParams } from "react-router";
import { $api, fetchClient } from "@/api/client";
import { relTime } from "@/shared/format";

const PRESSED = { yes: "Yes, all", no: "No" };

/** Try the phone message that asks about transfers, without waiting for a deadline. */
export function TestQuestion() {
  const [params] = useSearchParams();
  const demo = $api.useQuery("get", "/api/session", {}, { staleTime: 5 * 60_000 }).data?.demo;
  // the answer comes in from the phone, so it looks again when you come back here
  const q = $api.useQuery("get", "/api/settings/test-question", {}, { refetchOnWindowFocus: "always" });
  const [state, setState] = useState<"" | "busy" | "sent" | "failed">("");
  if (demo !== false) return null;

  async function send() {
    setState("busy");
    const ok = await fetchClient.POST("/api/settings/test-question").then((r) => r.response.ok, () => false);
    setState(ok ? "sent" : "failed");
    if (ok) void q.refetch();
  }

  const { sent, answer } = q.data ?? {};
  return (
    <div className="card space-y-3 p-4 text-sm">
      <div className="font-medium">Champions League question on your phone</div>
      <p className="text-[var(--muted)]">
        After each deadline your phone asks if you made the suggested transfers. Try it here: on the iPhone, press and
        hold the message to see its buttons.
      </p>
      <button type="button" className="btn" disabled={state === "busy"} onClick={() => void send()}>
        Send a test question
      </button>
      <p role="status">
        {state === "failed" ? "The message couldn't be sent. Try again later."
          : params.get("question") === "choose" ? "“Choose” opened this page, so that button works."
          : answer ? `Your answer arrived: “${PRESSED[answer]}”.`
          : sent ? `Sent ${relTime(sent)}. No answer yet.` : null}
      </p>
    </div>
  );
}
