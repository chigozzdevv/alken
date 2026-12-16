'use client';
import Link from 'next/link';
import { useRead, type Usage, type Job } from '@/lib/customer';
import { useWorkspace, Waiting } from '@/features/workspace/shell';
import { JobList } from '@/features/schedules/history';

export default function Overview() {
  const { canEdit } = useWorkspace();
  const { data, error, refresh } = useRead<Usage>('billing/usage');
  const recent = useRead<Job[]>('jobs?limit=6');
  return (
    <>
      <div className="split">
        <h1>Overview</h1>
        {canEdit && (
          <Link className="btn" href="/dashboard/assets/new">
            Add asset
          </Link>
        )}
      </div>
      {data ? (
        <div className="numbers">
          <div>
            Active assets<b>{data.active_assets}</b>
          </div>
          <div>
            Registered capacity<b>{data.registered_mw} MW</b>
          </div>
          <div>
            Amount due<b>{data.amount_due} · Free pilot</b>
          </div>
        </div>
      ) : (
        <Waiting error={error} retry={refresh} />
      )}
      <section className="panel stack">
        <div className="split">
          <h2>Operating schedules</h2>
          <Link className="text" href="/dashboard/schedules">
            All schedules →
          </Link>
        </div>
        {recent.data ? (
          <JobList rows={recent.data} />
        ) : (
          <Waiting error={recent.error} retry={recent.refresh} />
        )}
        {canEdit && data?.active_assets === 0 && (
          <p>
            Start with a battery, a flexible load or a renewable plant with storage. You can request a
            private schedule once you’ve registered the equipment.
          </p>
        )}
        {canEdit && !!data?.active_assets && (
          <Link className="text" href="/dashboard/schedules/new">
            Request a schedule →
          </Link>
        )}
      </section>
      <section className="panel stack">
        <h2>Market data</h2>
        <p>
          Check published prices before reviewing a schedule. The archive shows the operating intervals
          and the exact revision used.
        </p>
        <Link className="text" href="/dashboard/markets">
          Browse market prices →
        </Link>
      </section>
    </>
  );
}
