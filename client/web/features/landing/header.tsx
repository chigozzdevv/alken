'use client';

import { Brand } from '@alken/ui/logo';
import { ArrowUpRight, Menu, X } from 'lucide-react';
import { useState } from 'react';
import { docs, network } from '@/lib/catalog';

export function Logo() {
  return (
    <a href="/" className="logo" aria-label="Alken home">
      <Brand src="/network/assets/alken.svg" className="wordmark" />
    </a>
  );
}

export function Header({ overlay = false }: { overlay?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <header
      className={overlay ? 'nav topbar overlay' : 'nav topbar'}
      onKeyDown={(event) => {
        if (event.key === 'Escape') setOpen(false);
      }}
    >
      <div className="wrap bar">
        <Logo />
        <button
          className="menu"
          aria-label={open ? 'Close menu' : 'Open menu'}
          aria-expanded={open}
          aria-controls="primary"
          onClick={() => setOpen(!open)}
        >
          {open ? <X /> : <Menu />}
        </button>
        <nav id="primary" data-open={open} onClick={() => setOpen(false)} aria-label="Primary">
          <a href="/#markets">Markets</a>
          <a href="/solutions">Solutions</a>
          <a href={network}>Network</a>
          <a href="/about">About</a>
          <a href={docs}>
            Docs <ArrowUpRight size={15} />
          </a>
          <a className="login" href="/login">
            Log in
          </a>
          <a className="btn white" href="/signup">
            Sign up <ArrowUpRight size={17} />
          </a>
        </nav>
      </div>
    </header>
  );
}

export function Footer({ children }: { children?: React.ReactNode }) {
  return (
    <footer className="foot closing">
      <div className="wrap">
        {children}
        <nav aria-label="Footer">
          <Logo />
          <a href="/#markets">Markets</a>
          <a href="/solutions">Solutions</a>
          <a href={network}>Network</a>
          <a href={docs}>Documentation</a>
          <a href="/about">About</a>
          <a href="/login">Log in</a>
        </nav>
      </div>
    </footer>
  );
}
