'use client';

import Link from 'next/link';
import { useEffect } from 'react';
import { ArrowRight, CalendarClock, BatteryCharging } from 'lucide-react';
import { marketName, marketTime, operatingDate, products } from '@/lib/catalog';
import { useRead, type Usage, type Job, type Asset } from '@/lib/customer';
import { useWorkspace, Waiting } from '@/features/workspace/shell';
import { MarketOverview } from '@/features/workspace/market-overview';
import { JobList, planStatus } from '@/features/schedules/history';
import { PerformanceSummary, type Summary } from '@/features/schedules/profit-comparison';
import '@/styles/overview.css';

function NextStep({ active, job }: { active: number; job?: Job | null }) {
  const { canEdit, markets } = useWorkspace();
  const zone = markets.find((m) => m.market === job?.market)?.timezone ?? 'UTC';
  const ready = job?.delivery === 'delivered';
  return (
    <section className="panel next-step">
      <div>
        {job ? (
          <>
            <small>
              <CalendarClock size={16} aria-hidden />
              {planStatus(job)} · {operatingDate(job.day)}
            </small>
            <h1>{job.asset_name}</h1>
            <p>
              {marketName(job.market)} · {products[job.mechanism]}
              {ready
                ? job.source === 'baseline'
                  ? ' · Baseline schedule'
                  : ' · Planner schedule'
                : ''}
            </p>
            {job.delivery === 'pending' && (
              <p>
                {canEdit && Date.parse(job.cutoff) > Date.now() && (
                  <>Edit until {marketTime(job.cutoff, zone)} · </>
                )}
                Schedule expected {marketTime(job.delivery_at, zone)}
              </p>
            )}
          </>
        ) : (
          <>
            <small>
              <BatteryCharging size={17} aria-hidden />
              {active ? 'Upcoming schedules' : 'Equipment setup'}
            </small>
            <h1>
              {!active
                ? canEdit
                  ? 'Register your first asset'
                  : 'No active assets'
                : canEdit
                  ? 'Plan your next operating day'
                  : 'No upcoming schedules'}
            </h1>
            <p>
              {!canEdit
                ? 'An editor or owner can register equipment and request schedules.'
                : active
                  ? 'Set a starting state and choose when you need a schedule.'
                  : 'Add a battery, renewable plant or flexible load to get a schedule for your equipment.'}
            </p>
          </>
        )}
      </div>
      {job ? (
        <Link className="btn" href={'/dashboard/schedules/' + job.job}>
          {ready ? 'View schedule' : 'View request'} <ArrowRight size={16} />
        </Link>
      ) : (
        canEdit && (
          <Link
            className="btn"
            href={active ? '/dashboard/schedules/new' : '/dashboard/assets/new'}
          >
            {active ? 'Request schedule' : 'Register equipment'} <ArrowRight size={16} />
          </Link>
        )
      )}
    </section>
  );
}

export default function Overview() {
  const { canEdit } = useWorkspace();
  const usage = useRead<Usage>('billing/usage');
  const next = useRead<{ schedule: Job | null }>('jobs/next');
  const recent = useRead<Job[]>('jobs?limit=6');
  const summary = useRead<Summary>('jobs/summary');
  const asset = useRead<Asset[]>('assets?limit=1&status=active');
  const active = usage.data?.active_assets;
  const focus = next.data?.schedule;
  const primary = focus ?? recent.data?.[0];
  const { refresh: updateNext } = next;
  const { refresh: updateRecent } = recent;
  const { refresh: updateSummary } = summary;
  useEffect(() => {
    function sync() {
      if (document.hidden) return;
      updateNext();
      updateRecent();
      updateSummary();
    }
    const timer = window.setInterval(sync, 60000);
    window.addEventListener('focus', sync);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', sync);
    };
  }, [updateNext, updateRecent, updateSummary]);
  return (
    <>
      {active != null && next.data ? (
        <NextStep active={active} job={focus} />
      ) : (
        <Waiting
          error={next.error || usage.error}
          retry={() => {
            next.refresh();
            usage.refresh();
          }}
        />
      )}
      <div className="overview-grid">
        <MarketOverview
          initialMarket={
            primary?.market ??
            (recent.data && !recent.data.length ? asset.data?.[0]?.market : undefined)
          }
          initialProduct={primary?.mechanism}
        />
        <section className="panel portfolio">
          <h2>Portfolio</h2>
          {!usage.data ? (
            <Waiting error={usage.error} retry={usage.refresh} />
          ) : (
            <>
              <dl>
                <div>
                  <dt>Active assets</dt>
                  <dd>{active}</dd>
                </div>
                <div>
                  <dt>Registered capacity</dt>
                  <dd>
                    {Number(usage.data.registered_mw).toLocaleString('en-GB')} <span>MW</span>
                  </dd>
                </div>
              </dl>
              <Link className="text" href="/dashboard/assets">
                View equipment <ArrowRight size={15} />
              </Link>
            </>
          )}
          <div className="portfolio-outcome">
            <h2>Performance</h2>
            {summary.data ? (
              summary.data.count > 0 ? (
                <>
                  <p>Modeled change from baseline · All time</p>
                  <PerformanceSummary compact summary={summary.data} />
                </>
              ) : (
                <p>
                  Compare your first schedule with the historical baseline after prices are
                  published.
                </p>
              )
            ) : (
              <Waiting error={summary.error} retry={summary.refresh} />
            )}
            <Link className="text" href="/dashboard/results">
              Review outcomes <ArrowRight size={15} />
            </Link>
          </div>
        </section>
      </div>
      <section className="panel activity">
        <div className="split">
          <h2>Recent schedules</h2>
          <div className="actions">
            {!!active && canEdit && focus && (
              <Link className="text" href="/dashboard/schedules/new">
                Request schedule
              </Link>
            )}
            <Link className="text" href="/dashboard/schedules">
              All schedules <ArrowRight size={15} />
            </Link>
          </div>
        </div>
        {!recent.data ? (
          <Waiting error={recent.error} retry={recent.refresh} />
        ) : (
          <JobList rows={recent.data} />
        )}
      </section>
    </>
  );
}
