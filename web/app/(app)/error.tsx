"use client";
export default function PageError({ reset }: { error: Error; reset: () => void }) {
  return <div className="page"><h1>This page stopped working</h1><p>Your data is safe. Try again, and tell your administrator if it keeps happening.</p><p><button className="btn primary" onClick={reset}>Try again</button></p></div>;
}
