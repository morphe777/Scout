import { Fragment } from "react";

// Translations may hold **bold** and `code`: rendered without HTML injection.
export function Rich({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return (
    <>
      {parts.map((p, i) => {
        const key = `${i}-${p}`;
        if (p.startsWith("**")) return <strong key={key}>{p.slice(2, -2)}</strong>;
        if (p.startsWith("`"))
          return (
            <code key={key} className="rounded bg-muted px-1 text-xs">
              {p.slice(1, -1)}
            </code>
          );
        return <Fragment key={key}>{p}</Fragment>;
      })}
    </>
  );
}
