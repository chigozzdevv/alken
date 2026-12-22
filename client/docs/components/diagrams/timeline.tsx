import { cn } from '@site/lib/cn';

export type Milestone = {
  title: string;
  status: 'done' | 'now' | 'next';
  items: string[];
};

const phase = {
  done: { label: 'Available', dot: 'bg-diagram-cyan border-transparent' },
  now: { label: 'In progress', dot: 'bg-diagram-blue border-diagram-blue ring-4 ring-diagram-blue/15' },
  next: { label: 'Before mainnet', dot: 'bg-fd-background border-diagram-amber' },
};

export function Timeline({ milestones }: { milestones: Milestone[] }) {
  return (
    <ol className="not-prose relative my-8 ms-2 border-s border-fd-border">
      {milestones.map((m) => (
        <li key={m.title} className="relative ps-7 pb-8 last:pb-0">
          <span
            aria-hidden
            className={cn(
              'absolute -start-[6.5px] top-1.5 size-3 rounded-full border',
              phase[m.status].dot,
            )}
          />
          <p className="text-sm font-medium text-fd-muted-foreground">
            {phase[m.status].label}
          </p>
          <h3 className="mt-1 font-display text-base font-semibold text-fd-foreground">
            {m.title}
          </h3>
          <ul className="mt-2 space-y-1 text-sm leading-6 text-fd-muted-foreground">
            {m.items.map((item) => (
              <li key={item} className="flex gap-2">
                <span aria-hidden className="mt-2.5 size-1 shrink-0 rounded-full bg-fd-foreground/30" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ol>
  );
}
