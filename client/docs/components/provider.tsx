'use client';
import SearchDialog from '@site/components/search';
import { RootProvider } from 'fumadocs-ui/provider/next';
import Link from 'next/link';
import type { ComponentProps, ReactNode } from 'react';

function DocsLink({ href, prefetch, ...props }: ComponentProps<'a'> & { prefetch?: boolean }) {
  if (!href || href === '/') return <a href={href} {...props} />;
  return <Link href={href} prefetch={prefetch} {...props} />;
}

export function Provider({ children }: { children: ReactNode }) {
  return (
    <RootProvider
      theme={{ defaultTheme: 'dark' }}
      components={{ Link: DocsLink }}
      search={{ SearchDialog }}
    >
      {children}
    </RootProvider>
  );
}
