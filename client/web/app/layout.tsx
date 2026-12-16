import type { Metadata, Viewport } from 'next';
import '@/styles/base.css';

export const viewport: Viewport = { themeColor: '#ffffff' };

export const metadata: Metadata = {
  title: { default: 'Alken · Energy Intelligence', template: '%s · Alken' },
  description:
    'Plan electricity use, battery charging and power sales across six wholesale electricity markets.',
  icons: { icon: '/network/assets/favicon.svg' },
  openGraph: {
    title: 'Alken · Energy Intelligence',
    description: 'Electricity schedules for batteries, renewable plants and flexible loads.',
    images: ['/videos/energy.jpg'],
  },
  metadataBase: new URL(process.env.ALKEN_WEB_ORIGIN || 'http://localhost:3000'),
  other: { 'page-type': 'software', 'site-kind': 'software' },
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" data-type="software" data-motion="live" data-buttons="solid" data-radius="soft">
      <head>
        <link rel="stylesheet" href="/motion/motion.css" />
      </head>
      <body>
        <a href="#main" className="skip">
          Skip to content
        </a>
        {children}
      </body>
    </html>
  );
}
