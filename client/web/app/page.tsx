import Script from 'next/script';
import { Hero } from '@/features/landing/hero';
import { Header } from '@/features/landing/header';
import { Footer, GetStarted } from '@/features/landing/footer';
import { Faq } from '@/features/landing/faq';
import { CoverageSection } from '@/features/landing/coverage-section';
import { Solutions } from '@/features/landing/solutions';
import { HowItWorks } from '@/features/landing/how-it-works';
import { NetworkPerformance } from '@/features/landing/network-performance';
import { readPerformance } from '@/features/landing/performance';
import '@/styles/landing.css';

export const revalidate = 60;

async function initialPerformance() {
  if (process.env.ALKEN_HOSTING === '1') return undefined;
  try {
    const response = await fetch(`${process.env.ALKEN_NETWORK_ORIGIN}/status.json`, {
      next: { revalidate },
      signal: AbortSignal.timeout(5000),
    });
    if (response.ok) return readPerformance(await response.json());
  } catch {
    return undefined;
  }
}

export default async function Home() {
  const performance = await initialPerformance();
  return (
    <>
      <Header overlay />
      <main id="main">
        <Hero />
        <CoverageSection />
        <Solutions />
        <HowItWorks />
        <NetworkPerformance initial={performance} />
        <Faq />
      </main>
      <Footer>
        <GetStarted />
      </Footer>
      <Script type="module" src="/motion/motion.js" />
    </>
  );
}
