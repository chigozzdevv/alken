'use client';

import { useEffect, useRef, useState } from 'react';
import { ArrowRight, ArrowUpRight, Pause, Play } from 'lucide-react';
import { audiences, network } from '@/lib/catalog';

function Audience({ playing }: { playing: boolean }) {
  const [index, setIndex] = useState(0);
  const [letters, setLetters] = useState(0);
  const [erasing, setErasing] = useState(false);
  const name = audiences[index].name;

  useEffect(() => {
    if (!playing) return;
    const complete = letters === name.length;
    const delay = erasing ? 30 : complete ? 2800 : 65;
    const timer = window.setTimeout(() => {
      if (erasing && letters === 1) {
        setIndex((current) => (current + 1) % audiences.length);
        setLetters(0);
        setErasing(false);
      } else if (complete && !erasing) {
        setErasing(true);
      } else {
        setLetters(letters + (erasing ? -1 : 1));
      }
    }, delay);
    return () => window.clearTimeout(timer);
  }, [playing, letters, erasing, name]);

  return (
    <span className={name.length > 17 ? 'long' : undefined} data-writing={playing}>
      {playing ? name.slice(0, letters) : name}
    </span>
  );
}

const headline = 'Energy Intelligence for ' + audiences.map((audience) => audience.name).join(', ');

export function Hero() {
  const video = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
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
        <div className="hero-text">
          <h1 aria-label={headline}>
            Energy Intelligence
            <br />
            <span className="audience">
              for <Audience playing={playing} />
            </span>
          </h1>
          <p>
            Alken turns electricity price forecasts into daily schedules that help you decide when to
            use, store and sell energy.
          </p>
          <div className="actions">
            <a className="btn white" href="/signup">
              Get started <ArrowRight size={17} />
            </a>
            <a className="network-link" href={network}>
              Explore the network <ArrowUpRight size={16} />
            </a>
          </div>
        </div>
        <button
          onClick={toggle}
          type="button"
          className="pause"
          aria-label={(playing ? 'Pause' : 'Play') + ' video and audience rotation'}
        >
          {playing ? <Pause size={14} fill="currentColor" /> : <Play size={14} fill="currentColor" />}
        </button>
      </div>
    </section>
  );
}
