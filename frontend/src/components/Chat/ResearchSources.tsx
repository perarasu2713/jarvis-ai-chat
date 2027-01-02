import type { ResearchSource } from '../../types';

/** The websites behind a researched answer, as quiet links under it. */
export function ResearchSources({ sources }: { sources: ResearchSource[] }) {
  if (!sources.length) return null;
  return (
    <section className="mt-6" aria-label="Sources">
      <h3 className="text-[13px] font-semibold mb-2" style={{ color: 'var(--color-text-secondary)' }}>
        Sources
      </h3>
      <ul className="grid gap-1.5 sm:grid-cols-2 list-none p-0 m-0">
        {sources.slice(0, 8).map((s) => (
          <li key={s.ref} className="min-w-0">
            <a
              href={s.url}
              target="_blank"
              rel="noopener noreferrer"
              className="block rounded-lg px-3 py-2 hover:underline underline-offset-2"
              style={{ border: '1px solid var(--color-border-subtle)', color: 'var(--color-text)' }}
              title={s.title}
            >
              <span className="block text-[13px] leading-snug truncate">{s.title || s.url}</span>
              {s.source && (
                <span className="block text-[11px] truncate" style={{ color: 'var(--color-text-tertiary)' }}>
                  {s.source}
                </span>
              )}
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}
