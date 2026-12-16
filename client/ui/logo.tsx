type Props = { src: string; className?: string; mark?: string };

export function Brand({ src, className, mark }: Props) {
  return (
    <svg viewBox="0 0 356 100" role="img" aria-label="Alken" className={className}>
      <use href={src + '#pylon'} className={mark} />
      <use href={src + '#letters'} />
    </svg>
  );
}
