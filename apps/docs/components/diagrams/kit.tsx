import type { ReactNode } from 'react';
import { cn } from '@site/lib/cn';

type Point = readonly [number, number];
type Tone = 'default' | 'accent' | 'muted';

const boxTone: Record<Tone, string> = {
  default: 'fill-fd-card stroke-fd-foreground/15',
  accent: 'fill-alken-green/10 stroke-alken-green',
  muted: 'fill-fd-background stroke-fd-foreground/15 [stroke-dasharray:4_3]',
};

export function Figure({
  label,
  width,
  height,
  maxWidth = 760,
  children,
}: {
  label: string;
  width: number;
  height: number;
  maxWidth?: number;
  children: ReactNode;
}) {
  return (
    <figure className="not-prose my-8 overflow-x-auto rounded-xl border border-fd-border px-4 py-6 sm:px-6">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={label}
        className="mx-auto block h-auto w-full min-w-[520px] text-fd-foreground/45"
        style={{ maxWidth }}
      >
        <defs>
          <marker
            id="alken-arrow"
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M0 1 L9 5 L0 9 Z" fill="currentColor" />
          </marker>
        </defs>
        {children}
      </svg>
    </figure>
  );
}

export function Box({
  x,
  y,
  w,
  h = 44,
  label,
  tone = 'default',
  size = 13,
}: {
  x: number;
  y: number;
  w: number;
  h?: number;
  label: string;
  tone?: Tone;
  size?: number;
}) {
  return (
    <g>
      <rect
        x={x}
        y={y}
        width={w}
        height={h}
        rx={10}
        strokeWidth={1}
        className={boxTone[tone]}
      />
      <text
        x={x + w / 2}
        y={y + h / 2}
        textAnchor="middle"
        dominantBaseline="central"
        fontSize={size}
        className="fill-fd-foreground font-medium"
      >
        {label}
      </text>
    </g>
  );
}

export function Group({
  x,
  y,
  w,
  h,
  label,
}: {
  x: number;
  y: number;
  w: number;
  h: number;
  label?: string;
}) {
  return (
    <g>
      <rect
        x={x}
        y={y}
        width={w}
        height={h}
        rx={14}
        fill="none"
        strokeWidth={1}
        strokeDasharray="4 4"
        className="stroke-fd-foreground/20"
      />
      {label && (
        <text
          x={x + 14}
          y={y + 18}
          fontSize={11}
          className="fill-fd-muted-foreground font-medium tracking-wide uppercase"
        >
          {label}
        </text>
      )}
    </g>
  );
}

export function Edge({
  points,
  label,
  at,
  anchor = 'middle',
  dashed,
  both,
  accent,
  arrow = true,
}: {
  points: readonly Point[];
  label?: string;
  at?: Point;
  anchor?: 'start' | 'middle' | 'end';
  dashed?: boolean;
  both?: boolean;
  accent?: boolean;
  arrow?: boolean;
}) {
  const d = points.map(([px, py], i) => `${i ? 'L' : 'M'}${px} ${py}`).join(' ');
  const [lx, ly] = at ?? midpoint(points);
  return (
    <g className={cn(accent && 'text-alken-green')}>
      <path
        d={d}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.25}
        strokeLinejoin="round"
        strokeDasharray={dashed ? '4 4' : undefined}
        markerEnd={arrow ? 'url(#alken-arrow)' : undefined}
        markerStart={both ? 'url(#alken-arrow)' : undefined}
      />
      {label && <Label x={lx} y={ly} anchor={anchor} text={label} />}
    </g>
  );
}

export function Label({
  x,
  y,
  text,
  anchor = 'middle',
  size = 11.5,
  strong,
}: {
  x: number;
  y: number;
  text: string;
  anchor?: 'start' | 'middle' | 'end';
  size?: number;
  strong?: boolean;
}) {
  return (
    <text
      x={x}
      y={y}
      textAnchor={anchor}
      dominantBaseline="central"
      fontSize={size}
      strokeWidth={5}
      strokeLinejoin="round"
      paintOrder="stroke"
      className={cn(
        'stroke-fd-background',
        strong
          ? 'fill-fd-foreground font-medium'
          : 'fill-fd-muted-foreground',
      )}
    >
      {text}
    </text>
  );
}

function midpoint(points: readonly Point[]): Point {
  let best: [Point, Point] = [points[0], points[1]];
  let length = -1;
  for (let i = 1; i < points.length; i++) {
    const [a, b] = [points[i - 1], points[i]];
    const l = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (l > length) {
      length = l;
      best = [a, b];
    }
  }
  const [[ax, ay], [bx, by]] = best;
  return [(ax + bx) / 2, (ay + by) / 2 - (ay === by ? 11 : 0)];
}
