import type { BaseLayoutProps } from 'fumadocs-ui/layouts/shared';
import { House } from 'lucide-react';
import { Logo } from '@site/components/ui/logo';

export function baseOptions(): BaseLayoutProps {
  return {
    nav: {
      title: <Logo className="h-[22px]" />,
    },
    links: [
      {
        type: 'icon',
        text: 'Home',
        label: 'Alken home',
        url: '/',
        icon: <House />,
      },
    ],
  };
}
