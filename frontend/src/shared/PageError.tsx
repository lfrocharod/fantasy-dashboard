import { useEffect } from "react";
import { useRouteError } from "react-router";
import { EmptyState } from "./ui";

/** Shown in place of a page that crashed. The menu around it stays. */
export function PageError() {
  const error = useRouteError();
  useEffect(() => console.error(error), [error]);
  return (
    <EmptyState
      title="This page couldn't be shown"
      hint={
        <>
          <p>Your data is safe, and the other pages still work.</p>
          <button className="btn mt-4" onClick={() => window.location.reload()}>
            Try again
          </button>
          <p className="mt-4 break-words font-mono text-xs">{error instanceof Error ? error.message : String(error)}</p>
        </>
      }
    />
  );
}
