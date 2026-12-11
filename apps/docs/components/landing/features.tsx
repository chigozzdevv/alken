import { BatteryCharging, Factory, Lock, Scale, SunMedium, Timer } from 'lucide-react';

const features = [
  {
    icon: BatteryCharging,
    title: 'Storage',
    text: 'When to charge, discharge or wait, for batteries from 1 to 100 MW.',
  },
  {
    icon: SunMedium,
    title: 'Producers',
    text: 'When a solar or wind plant with a battery should sell, store or curtail.',
  },
  {
    icon: Factory,
    title: 'Flexible loads',
    text: 'When data centers, factories and crypto miners should cut back, within their energy needs.',
  },
  {
    icon: Scale,
    title: 'Scored in money',
    text: 'Profit on official prices, measured from a baseline to the best schedule possible in hindsight.',
  },
  {
    icon: Lock,
    title: 'Sealed before the deadline',
    text: 'Miners commit a hash on chain, then reveal after the deadline. Nobody can copy.',
  },
  {
    icon: Timer,
    title: 'Day-ahead and real-time',
    text: 'Two mechanisms, at each market’s own 5-, 15-, 30- or 60-minute intervals.',
  },
];

export function Features() {
  return (
    <section>
      <div className="mx-auto max-w-6xl px-6 pt-8 pb-24">
        <div className="max-w-2xl">
          <h2 className="font-display text-3xl font-semibold tracking-tight sm:text-4xl">
            Every flexible asset, one competition
          </h2>
        </div>
        <div className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {features.map(({ icon: Icon, title, text }) => (
            <div
              key={title}
              className="rounded-2xl border border-fd-border p-6 transition-colors hover:border-fd-foreground/20"
            >
              <Icon className="size-5 text-fd-foreground dark:text-alken-green" strokeWidth={1.75} />
              <h3 className="mt-4 font-medium">{title}</h3>
              <p className="mt-2 text-sm leading-6 text-fd-muted-foreground">{text}</p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
