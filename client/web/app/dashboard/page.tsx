'use client';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { useRead, type Usage, type Job } from '@/lib/customer';
import { useWorkspace, Waiting } from '@/features/workspace/shell';
import { MarketOverview } from '@/features/workspace/market-overview';
import { JobList } from '@/features/schedules/history';
import { PerformanceSummary } from '@/features/schedules/profit-comparison';
import '@/styles/overview.css';

export default function Overview() {
  const { canEdit } = useWorkspace();
  const usage = useRead<Usage>('billing/usage');
  const recent = useRead<Job[]>('jobs?limit=6');
  const active = usage.data?.active_assets;
  return (
    <>
      <div className="overview-grid">
        <MarketOverview initialMarket={recent.data?.[0]?.market} />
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
                  <dd>{Number(usage.data.registered_mw).toLocaleString('en-GB')} <span>MW</span></dd>
                </div>
              </dl>
              <Link className="text" href="/dashboard/assets">
                View equipment <ArrowRight size={15} />
              </Link>
            </>
          )}
          <div className="portfolio-outcome">
            <h2>Performance</h2>
            {recent.data?.some((job) => job.settlement === 'settled') ? (
              <>
                <p>Against baseline for the latest {recent.data.length} schedules</p>
                <PerformanceSummary compact rows={recent.data} />
              </>
            ) : (
              <p>See how your schedules compare with the baseline once prices are published.</p>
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
            {!!active && canEdit && (
              <Link className="text" href="/dashboard/schedules/new">Request schedule</Link>
            )}
            <Link className="text" href="/dashboard/schedules">
              All schedules <ArrowRight size={15} />
            </Link>
          </div>
        </div>
        {!recent.data ? (
          <Waiting error={recent.error} retry={recent.refresh} />
        ) : recent.data.length ? (
          <JobList rows={recent.data} />
        ) : (
          <p>
            {active === 0 && canEdit
              ? 'Register equipment in Assets to request your first schedule.'
              : 'No schedules yet.'}
          </p>
        )}
      </section>
    </>
  );
}
