'use client';

import { useEffect, useRef, useState } from 'react';
import { ArrowRight, ArrowUpRight, Pause, Play } from 'lucide-react';
import { audiences, network, shortDate } from '@/lib/catalog';
import type { Evaluation } from './evaluation';

export type Snapshot = {
  netuid: number;
  evaluations: Evaluation[];
  updated: number;
  blockTime: number;
  height: number;
  scores: { matched: number; due: number; markets: Record<string, number> };
};

export function Hero({ data }: { data: Snapshot | null | undefined }) {
  const video = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [which, setWhich] = useState(0);
  useEffect(() => {
    const film = video.current!;
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => {
      if (reduced.matches) film.pause();
      else void film.play().catch(() => setPlaying(false));
    };
    update();
    reduced.addEventListener('change', update);
    return () => reduced.removeEventListener('change', update);
  }, []);
  useEffect(() => {
    if (!playing) return;
    const tick = setInterval(() => setWhich((i) => (i + 1) % audiences.length), 4200);
    return () => clearInterval(tick);
  }, [playing]);
  function toggle() {
    const film = video.current!;
    if (playing) film.pause();
    else void film.play().catch(() => setPlaying(false));
  }
  return (
    <section className="hero" data-enter>
      <video
        ref={video}
        src="/videos/energy.mp4"
        poster="/videos/energy.jpg"
        muted
        playsInline
        loop
        preload="metadata"
        aria-hidden="true"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
      />
      <div className="wrap hero-wrap">
        <div className="hero-inner">
          <div className="hero-text">
            <h1>
              Energy Intelligence
              <br />
              <span className={audiences[which].name.length > 17 ? 'audience long' : 'audience'}>
                for <span key={which}>{audiences[which].name}</span>
              </span>
            </h1>
            <p>
              Alken turns electricity price forecasts into daily schedules that help you decide when to
              use, store and sell energy.
            </p>
            <div className="actions">
              <a className="btn white" href="/signup">
                Get started <ArrowRight size={19} />
              </a>
              <a className="btn glass" href={network}>
                Explore the network <ArrowUpRight size={18} />
              </a>
            </div>
          </div>
          <button
            onClick={toggle}
            type="button"
            className="pause"
            aria-label={(playing ? 'Pause' : 'Play') + ' video and audience rotation'}
          >
            {playing ? <Pause size={16} fill="currentColor" /> : <Play size={16} fill="currentColor" />}
          </button>
        </div>
        <div className="strip">
          <a href={network} className="chain">
            <i
              data-current={
                !!data &&
                Math.abs(Date.now() / 1000 - data.updated) < 180 &&
                Math.abs(Date.now() / 1000 - data.blockTime) < 210
              }
            />
            Bittensor testnet · SN {data?.netuid ?? 713}
          </a>
          {data ? (
            <>
              <span className="block">
                Finalized block <b>{data.height.toLocaleString('en-US')}</b>
              </span>
              <span className="matched">
                Matched scenarios{' '}
                <b>
                  {data.scores.matched} / {data.scores.due} due
                </b>
              </span>
              <time dateTime={new Date(data.updated * 1000).toISOString()}>
                {shortDate(new Date(data.updated * 1000).toISOString())}
              </time>
            </>
          ) : (
            <span className="block">
              {data === undefined ? 'Checking the latest block…' : 'Snapshot unavailable'}
            </span>
          )}
          <a href={network + '#leaderboard'}>
            Leaderboard <ArrowUpRight size={17} />
          </a>
        </div>
      </div>
    </section>
  );
}
