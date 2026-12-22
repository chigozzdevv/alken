'use client';

import Link from 'next/link';
import { useEffect } from 'react';
import {
  ArrowRight,
  ArrowUpRight,
  CalendarDays,
  Plus,
  Battery,
  Sun,
  Factory,
  ChevronRight,
} from 'lucide-react';
import { marketName, marketTime, money, operatingDate, products, templates } from '@/lib/catalog';
import { useRead, type Usage, type Job, type Asset } from '@/lib/customer';
import { useWorkspace, Waiting } from '@/features/workspace/shell';
import { MarketOverview } from '@/features/workspace/market-overview';
import { JobList } from '@/features/schedules/history';
import { modeledOutcome } from '@/features/schedules/profit-comparison';
import { gainInCents } from '@/features/schedules/performance';
import '@/styles/overview.css';

function NextStep({ active, job }: { active: number; job?: Job | null }) {
  const { canEdit } = useWorkspace();
  const ready = job?.delivery === 'delivered';
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const editable = job && canEdit && Date.parse(job.cutoff) > Date.now();
  return (
    <section className="next-step">
      <div>
        {job ? (
          <>
            <div className="plan-meta">
              <span className="plan-state">{ready ? 'Schedule ready' : 'Request received'}</span>
              <time dateTime={job.day}>{operatingDate(job.day)}</time>
            </div>
            <h1>{job.asset_name}</h1>
            <p>
              {marketName(job.market)} · {products[job.mechanism]}
              {ready &&
                (job.source === 'baseline' ? ' · Baseline schedule' : ' · Planner schedule')}
            </p>
            {!ready && (
              <p className="plan-deadline">
                {editable ? 'Edit until ' : 'Plan expected '}
                <time dateTime={editable ? job.cutoff : job.delivery_at}>
                  {marketTime(editable ? job.cutoff : job.delivery_at, local)}
                </time>
              </p>
            )}
          </>
        ) : (
          <>
            <h1>
              {!canEdit
                ? 'No upcoming schedules'
                : active
                  ? 'Plan your next operating day'
                  : 'Add your first asset'}
            </h1>
            {canEdit && !active && <p>Set its operating limits to request a private schedule.</p>}
          </>
        )}
      </div>
      <div className="actions">
        {job && (
          <Link className="btn" href={'/dashboard/schedules/' + job.job}>
            {ready ? 'View schedule' : 'View request'} <ArrowRight size={16} aria-hidden />
          </Link>
        )}
        {canEdit && (!!active || !job) && (
          <Link
            className={job ? 'btn secondary' : 'btn'}
            href={active ? '/dashboard/schedules/new' : '/dashboard/assets/new'}
            scroll={active ? undefined : false}
            aria-haspopup={active ? undefined : 'dialog'}
          >
            <Plus size={16} aria-hidden /> {active ? 'Request schedule' : 'Register asset'}
          </Link>
        )}
      </div>
    </section>
  );
}

function LatestResult({ job }: { job: Job }) {
  const { label, amount } = modeledOutcome(job);
  const change = gainInCents(job);
  return (
    <section className="latest-result">
      <div className="split">
        <h2>Latest result</h2>
        <Link className="text" href="/dashboard/results">
          View results <ArrowUpRight size={15} aria-hidden />
        </Link>
      </div>
      <p>
        {job.asset_name} · {operatingDate(job.day)}
      </p>
      <dl>
        <dt>{label}</dt>
        <dd>{amount}</dd>
      </dl>
      {job.source === 'baseline' ? (
        <p>{job.baseline_requested ? 'Baseline schedule' : 'Baseline fallback'}</p>
      ) : (
        change != null && (
          <p>
            {change === 0
              ? 'Same as baseline'
              : money(Math.abs(change) / 100, job.currency) +
                (change > 0 ? ' above baseline' : ' below baseline')}
          </p>
        )
      )}
    </section>
  );
}

const equipment = { storage: Battery, producer: Sun, consumer: Factory };

function Portfolio({ usage }: { usage: Usage }) {
  const { canEdit, markets } = useWorkspace();
  const available = new Set(markets.flatMap((market) => market.templates));
  return (
    <section className="portfolio">
      <div className="split">
        <h2>Portfolio</h2>
        <Link className="text" href="/dashboard/assets">
          View assets <ArrowUpRight size={15} aria-hidden />
        </Link>
      </div>
      {usage.active_assets === 0 ? (
        <div className="portfolio-empty">
          <p>{canEdit ? 'Choose equipment to add' : 'Supported equipment'}</p>
          <ul className="supported-assets">
            {Array.from(available, (kind) => {
              const Icon = equipment[kind];
              const label = (
                <>
                  <Icon aria-hidden />
                  {templates[kind]}
                </>
              );
              return (
                <li key={kind}>
                  {canEdit ? (
                    <Link
                      aria-haspopup="dialog"
                      scroll={false}
                      href={'/dashboard/assets/new?equipment=' + kind}
                    >
                      {label}
                      <ChevronRight aria-hidden />
                    </Link>
                  ) : (
                    <span>{label}</span>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      ) : (
        <dl>
          <div>
            <dt>Active assets</dt>
            <dd>{usage.active_assets}</dd>
          </div>
          <div>
            <dt>Capacity</dt>
            <dd>
              {Number(usage.registered_mw).toLocaleString('en-GB')} <span>MW</span>
            </dd>
          </div>
        </dl>
      )}
    </section>
  );
}

export default function Overview() {
  const usage = useRead<Usage>('billing/usage');
  const next = useRead<{ schedule: Job | null }>('jobs/next');
  const recent = useRead<Job[]>('jobs?limit=6');
  const focus = next.data?.schedule;
  const primary = focus ?? recent.data?.[0];
  const asset = useRead<Asset[]>(recent.data && !primary ? 'assets?limit=1&status=active' : null);
  const history = recent.data?.filter((job) => job.job !== focus?.job);
  const latest = recent.data?.find((job) => job.settlement === 'settled');
  const { refresh: updateNext } = next;
  const { refresh: updateRecent } = recent;
  const { refresh: updateUsage } = usage;
  useEffect(() => {
    function sync() {
      if (document.hidden) return;
      updateNext();
      updateRecent();
      updateUsage();
    }
    const timer = window.setInterval(sync, 60000);
    window.addEventListener('focus', sync);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', sync);
    };
  }, [updateNext, updateRecent, updateUsage]);
  if (!usage.data || !next.data) {
    return (
      <Waiting
        error={next.error || usage.error}
        retry={() => {
          updateNext();
          updateUsage();
        }}
      />
    );
  }
  return (
    <div className="overview">
      <NextStep active={usage.data.active_assets} job={focus} />
      <div className="overview-grid">
        <div className="overview-facts">
          {latest && <LatestResult job={latest} />}
          <Portfolio usage={usage.data} />
        </div>
        <MarketOverview
          initialMarket={primary?.market ?? asset.data?.[0]?.market}
          initialProduct={primary?.mechanism}
        />
      </div>
      {!history ? (
        <Waiting error={recent.error} retry={recent.refresh} />
      ) : (
        history.length > 0 && (
          <section className="activity">
            <div className="split">
              <h2>Recent schedules</h2>
              <Link className="text" href="/dashboard/schedules">
                <CalendarDays size={16} aria-hidden />
                All schedules
              </Link>
            </div>
            <JobList rows={history} />
          </section>
        )
      )}
    </div>
  );
}
