import type { Metadata } from 'next';
import { Provider } from '@site/components/provider';
import { cn } from '@site/lib/cn';
import { inter, sora } from '@site/lib/fonts';
import '@site/styles/global.css';

export const metadata: Metadata = {
  title: { default: 'Alken', template: '%s · Alken' },
  description:
    'A Bittensor subnet where miners compete to schedule batteries, power plants and flexible loads, scored against real market prices.',
  icons: { icon: [{ url: '/favicon.svg', type: 'image/svg+xml' }] },
};

export default function Layout({ children }: LayoutProps<'/'>) {
  return (
    <html
      lang="en"
      className={cn(inter.variable, sora.variable, 'font-sans')}
      suppressHydrationWarning
    >
      <body className="flex min-h-screen flex-col">
        <Provider>{children}</Provider>
      </body>
    </html>
  );
}
