import { readFileSync } from 'node:fs';
import { geoPath } from 'd3-geo';
import { regions } from '@/lib/catalog';
import { Coverage } from './coverage';
import { globeProjection, grid, view, type Atlas } from './globe-geometry';

const flags = Object.fromEntries(
  [...new Set(regions.map((region) => region.flag))].map((flag) => [
    flag,
    'data:image/svg+xml;base64,' + readFileSync('public/coverage/' + flag + '.svg', 'base64'),
  ]),
);

function firstView() {
  const atlas: Atlas = JSON.parse(readFileSync('public/coverage/earth.json', 'utf8'));
  const projection = globeProjection(view(0), 500);
  const [cx, cy] = projection.translate();
  const path = geoPath(projection).digits(0);
  return (
    <div className="globe-preview" aria-hidden="true">
      <svg viewBox="-500 -500 1000 1000" fill="none" strokeWidth=".8">
        <defs>
          <radialGradient id="globe-halo">
            <stop offset=".87" stopColor="#b4c3d339" />
            <stop offset="1" stopColor="#a5b5c600" />
          </radialGradient>
          <radialGradient id="globe-light" fx="66%" fy="13.5%">
            <stop stopColor="#e7efff22" />
            <stop offset=".5" stopColor="#090a0c0d" />
            <stop offset=".92" stopColor="#020304b3" />
            <stop offset=".99" stopColor="#9fb5c820" />
            <stop offset="1" stopColor="#d4e0f590" />
          </radialGradient>
          <radialGradient id="globe-region" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="70">
            <stop stopColor="#fff" />
            <stop offset=".45" stopColor="#edf4fcbc" />
            <stop offset="1" stopColor="#edf4fc24" />
          </radialGradient>
        </defs>
        <circle cx={cx} cy={cy} r="570" fill="url(#globe-halo)" />
        <circle cx={cx} cy={cy} r="500" fill="#111418" stroke="#d4e0f587" />
        <path d={path(grid)!} stroke="#e4eaf023" />
        <path d={path(atlas.land)!} fill="#44484c" stroke="#b0bac2" />
        <path d={path(atlas.borders)!} stroke="#1014188c" />
        <circle cx={cx} cy={cy} r="500" fill="url(#globe-light)" />
        <path
          className="preview-region"
          d={path(atlas.regions[regions[0].id])!}
          fill="url(#globe-region)"
          stroke="#edf4fc99"
        />
        <path d={path(atlas.lakes)!} fill="#14171a" />
      </svg>
    </div>
  );
}

const preview = firstView();

export function CoverageSection() {
  return <Coverage flags={flags}>{preview}</Coverage>;
}
