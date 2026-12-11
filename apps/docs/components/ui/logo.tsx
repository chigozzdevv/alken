import { cn } from '@site/lib/cn';

const bars = [
  { x: 0, y: 12, h: 12 },
  { x: 8, y: 6, h: 18 },
  { x: 16, y: 0, h: 24 },
];

export function Mark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 22 24"
      aria-hidden
      className={cn('size-6 fill-alken-ink dark:fill-alken-green', className)}
    >
      {bars.map((bar) => (
        <rect key={bar.x} x={bar.x} y={bar.y} width="6" height={bar.h} rx="1.5" />
      ))}
    </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <span
      role="img"
      aria-label="Alken"
      className={cn('inline-flex h-6 items-center gap-2', className)}
    >
      <Mark className="h-full w-auto" />
      <span className="font-display text-[1.15em] leading-none font-semibold tracking-tight">
        Alken
      </span>
    </span>
  );
}
