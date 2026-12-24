/**
 * The halo: Jarvis's mark. A ring in the halo gradient with a soft core.
 * `active` makes it turn and breathe (only while Jarvis is working).
 */
export function Halo({
  size = 28,
  active = false,
  ring,
  title,
}: {
  size?: number;
  active?: boolean;
  ring?: number;
  title?: string;
}) {
  const ringWidth = ring ?? Math.max(2, Math.round(size / 9));
  const core = Math.round(size * 0.34);
  return (
    <span
      className={`halo-wrap${active ? ' is-active' : ''}`}
      style={{ width: size, height: size }}
      role={title ? 'img' : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
    >
      <span
        className="halo"
        style={{ width: size, height: size, ['--halo-ring' as string]: `${ringWidth}px` }}
      />
      <span className="halo-core" style={{ width: core, height: core }} />
    </span>
  );
}
