import { geoGraticule, geoOrthographic, type GeoGeometryObjects } from 'd3-geo';
import { regions } from '@/lib/catalog';

export type Atlas = {
  land: GeoGeometryObjects;
  lakes: GeoGeometryObjects;
  borders: GeoGeometryObjects;
  regions: Record<string, GeoGeometryObjects>;
};

export const grid = geoGraticule().step([15, 15])();

export function view(index: number) {
  const { longitude, latitude } = regions[index];
  return { longitude, latitude, zoom: 1 - index / (regions.length - 1) };
}

export function globeProjection(camera: ReturnType<typeof view>, radius: number, cx = 0, cy = 0) {
  const { longitude, latitude, zoom } = camera;
  const projection = geoOrthographic()
    .scale(radius)
    .rotate([5 + 7 * zoom - longitude, 11 * zoom - latitude])
    .translate([0, 0]);
  const [dx, dy] = projection([longitude, latitude])!;
  return projection.translate([cx - dx, cy - dy]);
}
