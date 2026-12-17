'use client';

import { useEffect, useState } from 'react';
import Script from 'next/script';
import { ArrowRight } from 'lucide-react';
import { Hero } from '@/features/landing/hero';
import { Header, Footer } from '@/features/landing/header';
import { Coverage } from '@/features/landing/coverage';
import { Solutions } from '@/features/landing/solutions';
import { HowItWorks } from '@/features/landing/how-it-works';
import { network } from '@/lib/catalog';
import { Evidence, type Evaluation } from '@/features/landing/evaluation';
import { Figures } from '@/features/landing/figures';
import '@/styles/landing.css';

export default function Home() {
  const [evaluations, setEvaluations] = useState<Evaluation[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    async function retrieve() {
      try {
        const response = await fetch('/network/status.json', {
          cache: 'no-store',
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
        });
        if (!response.ok) throw new Error('Snapshot unavailable');
        const data = await response.json();
        if (data.netuid !== 713 || !Array.isArray(data.evaluations)) {
          throw new Error('Invalid snapshot');
        }
        setEvaluations(data.evaluations);
      } catch {
        if (!controller.signal.aborted) setEvaluations([]);
      }
    }
    void retrieve();
    const timer = setInterval(retrieve, 60000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, []);
  return (
    <>
      <Header overlay />
      <main id="main">
        <Hero />
        <Coverage />
        <Solutions />
        <HowItWorks />
      </main>
      <Footer>
        <div id="competition" className="how">
          <div className="proof">
            <div>
              <h2>How schedules compete</h2>
              <p>
                Miners submit schedules before prices are known. Validators check equipment limits
                and compare each plan with a historical baseline once the market publishes prices.
              </p>

              <div className="actions">
                <a className="btn white" href={network + '#evaluations'}>
                  Inspect results <ArrowRight size={18} />
                </a>
                <a className="btn glass" href="/solutions">
                  Explore solutions
                </a>
              </div>
            </div>
            <Evidence rows={evaluations} />
          </div>
          <Figures />
        </div>
      </Footer>
      <Script type="module" src="/motion/motion.js" />
      <Script type="module" src="/moments/moments.js" />
    </>
  );
}
