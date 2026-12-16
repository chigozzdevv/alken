import { cn } from '@site/lib/cn';

export function Logo({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 356 100"
      role="img"
      aria-label="Alken"
      className={cn('inline-block h-6 w-auto fill-alken-ink dark:fill-white', className)}
    >
      <use href="/alken.svg#pylon" className="dark:fill-alken-green" />
      <use href="/alken.svg#letters" />
    </svg>
  );
}
