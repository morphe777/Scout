import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useI18n } from "@/i18n";

// [3] in the text becomes a link to the source 3. No HTML nor image of the text is ever rendered.
export function Report({ text, onSource }: { text: string; onSource: (n: number) => void }) {
  const { t } = useI18n();
  const linked = text.replace(/\[(\d+)\](?!\()/g, "[$1](#source-$1)");
  return (
    <div className="prose-scout">
      <Markdown
        remarkPlugins={[remarkGfm]}
        disallowedElements={["img"]}
        components={{
          a: ({ href, children }) => {
            const n = /^#source-(\d+)$/.exec(href ?? "")?.[1];
            if (n) return <Cite n={Number(n)} onSource={onSource} label={t("source.see", { n })} />;
            return (
              <a href={href} target="_blank" rel="noreferrer noopener" className="link">
                {children}
              </a>
            );
          },
          table: ({ children }) => (
            <div className="table-wrap">
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {linked}
      </Markdown>
    </div>
  );
}

export function Cite({
  n,
  onSource,
  label,
}: {
  n: number;
  onSource: (n: number) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={() => onSource(n)}
      className="focus-ring touch relative mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded bg-info-soft px-1 pointer-coarse:mx-1 pointer-coarse:h-6 pointer-coarse:min-w-7 align-[1px] text-xs font-medium text-info no-underline hover:underline"
    >
      {n}
    </button>
  );
}
