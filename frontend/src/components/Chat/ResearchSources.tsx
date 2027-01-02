import type { ResearchSource } from '../../types';

/** The websites a researched answer cites, numbered like the marks in the text. */
export function ResearchSources({ sources }: { sources: ResearchSource[] }) {
  if (!sources.length) return null;
  return (
    <section className="mt-5" aria-label="Sources">
      <h3 className="text-[13px] font-semibold mb-2" style={{ color: 'var(--color-text-secondary)' }}>
        Sources
      </h3>
      <ol className="grid gap-1.5 sm:grid-cols-2 list-none p-0 m-0">
        {sources.map((s) => (
          <li key={s.ref} className="min-w-0">
            <a
              href={s.url}
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-baseline gap-2 rounded-lg px-2.5 py-2 hover:underline underline-offset-2"
              style={{ border: '1px solid var(--color-border-subtle)', color: 'var(--color-text)' }}
              title={s.title}
            >
              <span className="text-[11px] tabular-nums shrink-0" style={{ color: 'var(--color-text-tertiary)' }}>
                {s.ref}
              </span>
              <span className="min-w-0">
                <span className="block text-[13px] leading-snug truncate">{s.title || s.url}</span>
                {s.source && (
                  <span className="block text-[11px] truncate" style={{ color: 'var(--color-text-tertiary)' }}>
                    {s.source}
                  </span>
                )}
              </span>
            </a>
          </li>
        ))}
      </ol>
    </section>
  );
}
