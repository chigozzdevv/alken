import { Brand } from '@alken/ui/logo';
import { cn } from '@site/lib/cn';

export function Logo({ className }: { className?: string }) {
  return (
    <Brand
      src="/alken.svg"
      className={cn('inline-block h-6 w-auto fill-alken-ink dark:fill-white', className)}
      mark="dark:fill-alken-green"
    />
  );
}
