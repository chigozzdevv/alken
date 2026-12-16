type Props = { src: string; className?: string };

export function Brand({ src, className }: Props) {
  return (
    <svg viewBox="0 0 356 100" role="img" aria-label="Alken" className={className}>
      <use href={src + '#pylon'} />
      <use href={src + '#letters'} />
    </svg>
  );
}
