'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useState, type ReactNode } from 'react';
import { AssetDialog } from './asset-dialog';

export function useAssetRoute() {
  const path = usePathname();
  const match = /^\/dashboard\/assets\/([\w-]+)(\/edit)?$/.exec(path);
  const add = match?.[1] === 'new';
  return { path, id: add ? undefined : match?.[1], open: add || !!match?.[2] };
}

export function AssetOverlay() {
  const { path, id, open } = useAssetRoute();
  const [entry] = useState(path);
  return open ? <AssetDialog key={path} assetId={id} intercepted={path !== entry} /> : null;
}

export function AssetDialogLink({
  children,
  className,
  href,
}: {
  children: ReactNode;
  className?: string;
  href: string;
}) {
  return (
    <Link
      href={href}
      className={className}
      aria-haspopup="dialog"
      prefetch={false}
      onNavigate={(event) => {
        event.preventDefault();
        window.history.pushState(null, '', href);
      }}
    >
      {children}
    </Link>
  );
}
