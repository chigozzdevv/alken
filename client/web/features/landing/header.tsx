'use client';

import { Brand } from '@alken/ui/logo';
import { ArrowUpRight, Menu, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { docs, network } from '@/lib/catalog';

export function Logo() {
  return (
    <a href="/" className="logo" aria-label="Alken home">
      <Brand src="/network/assets/alken.svg" className="wordmark" />
    </a>
  );
}

export function Header({ overlay = false }: { overlay?: boolean }) {
  const toggle = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    if (!overlay) return;
    const update = () => setScrolled(window.scrollY > 8);
    update();
    window.addEventListener('scroll', update, { passive: true });
    return () => window.removeEventListener('scroll', update);
  }, [overlay]);

  return (
    <header
      className="nav topbar"
      data-overlay={overlay && !scrolled && !open}
      onKeyDown={(event) => {
        if (open && event.key === 'Escape') {
          setOpen(false);
          toggle.current?.focus();
        }
      }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <div className="wrap bar">
        <Logo />
        <button
          ref={toggle}
          className="menu"
          aria-label={open ? 'Close menu' : 'Open menu'}
          aria-expanded={open}
          aria-controls="primary"
          onClick={() => setOpen(!open)}
        >
          {open ? <X /> : <Menu />}
        </button>
        <nav id="primary" data-open={open} aria-label="Primary" onClick={() => setOpen(false)}>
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
        </nav>
        <a className="btn signup" href="/signup">
          Sign up
        </a>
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
