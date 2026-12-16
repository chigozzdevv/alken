import { ArrowRight } from 'lucide-react';
import { ButtonLink } from '@site/components/ui/button';
import { SystemDiagram } from '@site/components/diagrams';
import { links } from '@site/data/links';

const stats = [
  { value: '11', label: 'market adapters' },
  { value: '3', label: 'asset types' },
  { value: '2', label: 'mechanisms' },
  { value: '4', label: 'rounds a day' },
];

export function Hero() {
  return (
    <section>
      <div className="mx-auto max-w-6xl px-6 pt-14 pb-16 md:pt-20">
        <div className="mx-auto flex max-w-3xl flex-col items-center text-center">
          <p className="rounded-full border border-fd-border px-3 py-1 text-xs font-medium text-fd-muted-foreground">
            A Bittensor subnet
          </p>
          <h1 className="mt-6 font-display text-4xl leading-[1.08] font-semibold tracking-tight text-balance sm:text-6xl">
            Energy schedules, earned in the open
          </h1>
          <p className="mt-5 max-w-xl text-lg text-pretty text-fd-muted-foreground">
            Miners compete to schedule batteries, power plants and flexible loads. Validators score
            every schedule in money, against official market prices.
          </p>
          <div className="mt-8 flex flex-wrap justify-center gap-3">
            <ButtonLink href={links.docs}>
              Read the docs
              <ArrowRight className="size-4" />
            </ButtonLink>
            <ButtonLink href="/docs/how-it-works" variant="secondary">
              How a round works
            </ButtonLink>
          </div>
        </div>
        <dl className="mx-auto mt-14 grid max-w-3xl grid-cols-2 gap-px overflow-hidden rounded-2xl border border-fd-border bg-fd-border sm:grid-cols-4">
          {stats.map((stat) => (
            <div key={stat.label} className="bg-fd-background px-6 py-5 text-center">
              <dt className="sr-only">{stat.label}</dt>
              <dd className="font-display text-3xl font-semibold tracking-tight">{stat.value}</dd>
              <dd className="mt-1 text-sm text-fd-muted-foreground">{stat.label}</dd>
            </div>
          ))}
        </dl>
        <div className="mx-auto mt-6 max-w-4xl">
          <SystemDiagram />
        </div>
      </div>
    </section>
  );
}
