import { Halo } from '../ui/Halo';

interface Props {
  phase: string;
}

/** Shown while Jarvis works on an answer: the halo breathes. */
export function StreamingDots({ phase }: Props) {
  return (
    <div className="flex items-center gap-3 py-1.5" role="status" aria-live="polite">
      <Halo size={26} active />
      <span className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
        {phase || 'Thinking…'}
      </span>
    </div>
  );
}
