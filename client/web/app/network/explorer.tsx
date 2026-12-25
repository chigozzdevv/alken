'use client';

import { ArrowUpRight } from 'lucide-react';
import { useEffect, useState } from 'react';
import { docs } from '@/lib/catalog';
import { fmt, time, readReport, type Snapshot } from './report';
import { Overview } from './overview';
import { Leaderboard } from './leaderboard';
import { Participants } from './participants';
import { Performance } from './performance';
import { Results } from './results';

const views = {
  coverage: 'Overview',
  performance: 'Performance',
  evaluations: 'Results',
  leaderboard: 'Leaderboard',
  participants: 'Participants',
};
type View = keyof typeof views;
const compact: Record<string, string> = {
  performance: 'Value',
  leaderboard: 'Ranks',
  participants: 'Nodes',
};

function useReport() {
  const [report, setReport] = useState<Snapshot>();
  const [failed, setFailed] = useState(false);
  const [revision, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    async function refresh() {
      try {
        const data = await readReport(
          AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
        );
        if (controller.signal.aborted) return;
        setReport((prev) => (prev && prev.updated > data.updated ? prev : data));
        setFailed(false);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }
    void refresh();
    const timer = window.setInterval(refresh, 60000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [revision]);
  return { report, failed, retry: () => retry((n) => n + 1) };
}

export function Explorer() {
  const { report, failed, retry } = useReport();
  const [view, setView] = useState<View>('coverage');
  const [scenario, setScenario] = useState<string | null>(null);
  useEffect(() => {
    function readLocation() {
      const hash = location.hash.slice(1);
      if (hash === 'main') return;
      const id = new URLSearchParams(location.search).get('scenario');
      setScenario(id);
      setView(id ? 'evaluations' : Object.hasOwn(views, hash) ? (hash as View) : 'coverage');
    }
    readLocation();
    window.addEventListener('hashchange', readLocation);
    window.addEventListener('popstate', readLocation);
    return () => {
      window.removeEventListener('hashchange', readLocation);
      window.removeEventListener('popstate', readLocation);
    };
  }, []);
  const delayed =
    report &&
    (Date.now() / 1000 - report.blockTime > 210 || Date.now() / 1000 - report.updated > 180);
  return (
    <>
      <div className="network-heading">
        <h1>Network</h1>
        <div className="chain">
          <span>Bittensor testnet · Subnet 713</span>
          {report && (
            <a
              href="/network/status.json"
              id="block"
              target="_blank"
              rel="noopener"
              title="View finalized chain snapshot"
              data-current={!failed && !delayed}
            >
              Block {fmt(report.height)} <ArrowUpRight size={15} aria-hidden />
            </a>
          )}
        </div>
      </div>
      <nav className="network-nav" aria-label="Network views">
        {Object.entries(views).map(([key, name]) => (
          <a
            aria-label={name}
            id={key}
            key={key}
            href={'/network#' + key}
            aria-current={view === key ? 'page' : undefined}
          >
            {compact[key] ? (
              <>
                <span className="wide-label">{name}</span>
                <span className="narrow-label">{compact[key]}</span>
              </>
            ) : (
              name
            )}
          </a>
        ))}
      </nav>
      <div id="fresh" role="status">
        {failed || delayed ? (
          <>
            {report
              ? `${failed ? 'Update unavailable' : 'Updates delayed'}. Last snapshot from ${time(report.blockTime * 1000)}.`
              : 'Network results unavailable.'}{' '}
            <button onClick={retry}>Retry</button>
          </>
        ) : !report ? (
          'Loading network results…'
        ) : null}
      </div>
      <div className="network-view">
        {report && (
          <>
            {view === 'coverage' && <Overview data={report} />}
            {view === 'performance' && <Performance data={report} />}
            {view === 'leaderboard' && <Leaderboard data={report} />}
            {view === 'evaluations' && <Results data={report} scenario={scenario} />}
            {view === 'participants' && <Participants data={report} />}
          </>
        )}
      </div>
      <div className="network-sources">
        <a href={docs + '/architecture/scoring'}>
          Scoring rules <ArrowUpRight size={15} aria-hidden />
        </a>
        <a href={docs + '/bittensor/operators#verify-a-network-snapshot'}>
          Verify a snapshot <ArrowUpRight size={15} aria-hidden />
        </a>
        <small>Contains BMRS data © Elexon Limited copyright and database right 2026.</small>
      </div>
    </>
  );
}
