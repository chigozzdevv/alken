import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { geoGraticule, geoOrthographic, geoPath, type GeoGeometryObjects } from 'd3-geo';
import { Plus } from 'lucide-react';
import { regions } from '@/lib/catalog';

type Atlas = {
  land: GeoGeometryObjects;
  lakes: GeoGeometryObjects;
  borders: GeoGeometryObjects;
  regions: Record<string, GeoGeometryObjects>;
};

const grid = geoGraticule().step([15, 15])();

function view(index: number) {
  const { longitude, latitude } = regions[index];
  return { longitude, latitude, zoom: 1 - index / (regions.length - 1) };
}

function draw(
  canvas: HTMLCanvasElement,
  atlas: Atlas,
  camera: ReturnType<typeof view>,
  active: (typeof regions)[number],
) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const { clientWidth: w, clientHeight: h } = canvas;
  if (!w || !h) return;
  const ratio = Math.min(window.devicePixelRatio, 2);
  if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
    canvas.width = Math.round(w * ratio);
    canvas.height = Math.round(h * ratio);
  }
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const { longitude, latitude, zoom } = camera;
  const r = Math.min(w * (0.405 + zoom * 0.11), h * (0.4 + zoom * 0.22));
  const projection = geoOrthographic()
    .scale(r)
    .rotate([5 + 7 * zoom - longitude, 11 * zoom - latitude])
    .translate([0, 0]);
  const [dx, dy] = projection([longitude, latitude])!;
  const x = w * 0.5 - dx;
  const y = h * 0.5 - dy;
  projection.translate([x, y]);
  const path = geoPath(projection, ctx);

  const halo = ctx.createRadialGradient(x, y, r - 1, x, y, r * 1.14);
  halo.addColorStop(0, '#b4c3d339');
  halo.addColorStop(0.16, '#a5b5c614');
  halo.addColorStop(1, '#a5b5c600');
  ctx.fillStyle = halo;
  ctx.fillRect(0, 0, w, h);

  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.fillStyle = '#111418';
  ctx.fill();
  ctx.strokeStyle = '#d4e0f587';
  ctx.lineWidth = 1;
  ctx.stroke();

  ctx.beginPath();
  path(grid);
  ctx.strokeStyle = '#e4eaf023';
  ctx.lineWidth = 0.65;
  ctx.stroke();

  ctx.beginPath();
  path(atlas.land);
  ctx.fillStyle = '#44484c';
  ctx.fill();
  ctx.strokeStyle = '#b0bac2';
  ctx.lineWidth = 0.75;
  ctx.stroke();

  ctx.beginPath();
  path(atlas.borders);
  ctx.strokeStyle = '#1014188c';
  ctx.stroke();

  const light = ctx.createRadialGradient(x + r * 0.32, y - r * 0.73, 0, x, y, r);
  light.addColorStop(0, '#e7efff22');
  light.addColorStop(0.5, '#090a0c0d');
  light.addColorStop(0.92, '#020304b3');
  light.addColorStop(0.99, '#9fb5c820');
  light.addColorStop(1, '#d4e0f590');
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.fillStyle = light;
  ctx.fill();

  const [px, py] = projection([active.longitude, active.latitude])!;
  const highlight = ctx.createRadialGradient(px, py, 0, px, py, Math.max(22, r * 0.14));
  highlight.addColorStop(0, '#ffffff');
  highlight.addColorStop(0.45, '#edf4fcbc');
  highlight.addColorStop(1, '#edf4fc24');
  ctx.beginPath();
  path(atlas.regions[active.id]);
  ctx.fillStyle = highlight;
  ctx.fill();
  ctx.strokeStyle = '#edf4fc99';
  ctx.lineWidth = 0.85;
  ctx.stroke();

  ctx.beginPath();
  path(atlas.lakes);
  ctx.fillStyle = '#14171a';
  ctx.fill();
}

export function MarketGlobe({ index }: { index: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const camera = useRef(view(index));
  const [atlas, setAtlas] = useState<Atlas>();
  const [unavailable, setUnavailable] = useState(false);
  const region = regions[index];

  useEffect(() => {
    const controller = new AbortController();
    fetch('/coverage/earth.json', { signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error('Map unavailable');
        return response.json();
      })
      .then(setAtlas)
      .catch(() => {
        if (!controller.signal.aborted) setUnavailable(true);
      });
    return () => controller.abort();
  }, []);

  useLayoutEffect(() => {
    if (!atlas) return;
    const element = canvas.current!;
    const earth = atlas;
    const start = camera.current;
    const end = view(index);
    const delta = ((end.longitude - start.longitude + 540) % 360) - 180;
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const duration =
      delta === 0 && start.latitude === end.latitude ? 0 : Math.min(850, 390 + Math.abs(delta) * 4);
    const begin = performance.now();
    let frame = 0;

    function paint() {
      draw(element, earth, camera.current, region);
    }

    function rotate(now: number) {
      const t = !duration || reduced.matches ? 1 : Math.min(1, (now - begin) / duration);
      const k = t * t * (3 - 2 * t);
      camera.current = {
        longitude: ((start.longitude + delta * k + 540) % 360) - 180,
        latitude: start.latitude + (end.latitude - start.latitude) * k,
        zoom: start.zoom + (end.zoom - start.zoom) * k,
      };
      paint();
      element.dataset.moving = String(t < 1);
      if (t < 1) frame = requestAnimationFrame(rotate);
    }

    rotate(begin);
    const observer = new ResizeObserver(() => {
      if (element.dataset.moving !== 'true') paint();
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [atlas, index, region]);

  return (
    <div className="market-globe">
      <canvas ref={canvas} aria-hidden="true" />
      {atlas && (
        <div className="map-point">
          <details className="map-label" key={region.id}>
            <summary aria-label={`${region.code} market details, ${region.country}`}>
              <img src={'/coverage/' + region.flag + '.svg'} alt="" />
              {region.code}
              <Plus size={15} aria-hidden="true" />
            </summary>
            <div className="map-details">
              <strong>{region.priceArea ?? region.location}</strong>
              <span>{region.hourly ? 'Day-ahead and real-time' : 'Real-time'}</span>
              <span>{region.id === 'gb' ? 30 : 5}-minute intervals</span>
            </div>
          </details>
        </div>
      )}
      {unavailable && <span>Map unavailable</span>}
    </div>
  );
}
