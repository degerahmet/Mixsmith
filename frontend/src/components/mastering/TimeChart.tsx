import { type PointerEvent, useState } from "react";

import { formatTime } from "../../audio/format";
import { valueAt } from "./compare";

export interface TimeSeries {
  key: string;
  label: string;
  /** Sets the color and line style; see .mw-line in mastering.css. */
  tone: string;
  /** [seconds, value]; null breaks the line where nothing could be measured. */
  points: [number, number | null][];
}

interface TimeChartProps {
  title: string;
  unit: string;
  series: TimeSeries[];
  duration: number;
  min: number;
  max: number;
  ticks: number[];
  /** A limit to draw across the chart, such as the true peak ceiling. */
  limit?: { value: number; label: string };
  digits?: number;
}

const WIDTH = 640;
const HEIGHT = 170;
const PAD = { top: 10, right: 12, bottom: 22, left: 40 };
const plotW = WIDTH - PAD.left - PAD.right;
const plotH = HEIGHT - PAD.top - PAD.bottom;

function linePath(
  points: TimeSeries["points"],
  x: (t: number) => number,
  y: (v: number) => number,
) {
  let path = "";
  let open = false;
  for (const [time, value] of points) {
    if (value === null) {
      open = false;
      continue;
    }
    path += `${open ? "L" : "M"}${x(time).toFixed(1)} ${y(value).toFixed(1)}`;
    open = true;
  }
  return path;
}

/** Measured values over the track. Pointing at it reads every line at that moment. */
export function TimeChart({
  title,
  unit,
  series,
  duration,
  min,
  max,
  ticks,
  limit,
  digits = 1,
}: TimeChartProps) {
  const [cursor, setCursor] = useState<number | null>(null);
  const x = (seconds: number) =>
    PAD.left + (duration > 0 ? Math.min(1, Math.max(0, seconds / duration)) : 0) * plotW;
  const y = (value: number) =>
    PAD.top + ((max - Math.min(max, Math.max(min, value))) / (max - min)) * plotH;
  const format = (value: number | null) =>
    value === null ? "n/a" : `${value.toFixed(digits)} ${unit}`.trim();

  function point(event: PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const inside = ((event.clientX - box.left) / box.width) * WIDTH - PAD.left;
    setCursor(Math.min(1, Math.max(0, inside / plotW)) * duration);
  }

  const summary = series
    .map((s) => {
      const values = s.points.flatMap(([, value]) => (value === null ? [] : [value]));
      return values.length === 0
        ? `${s.label}: not measured`
        : `${s.label}: ${format(Math.min(...values))} to ${format(Math.max(...values))}`;
    })
    .join(". ");

  return (
    <figure className="mw-chart">
      <figcaption className="mw-chart-head">
        <span className="mw-chart-title">{title}</span>
        <span className="mw-legend">
          {series.map((s) => (
            <span key={s.key} className="mw-legend-item">
              <svg width="18" height="8" aria-hidden="true" data-tone={s.tone}>
                <line className="mw-line" x1="0" x2="18" y1="4" y2="4" />
              </svg>
              {s.label}
              {cursor !== null && <span className="tech">{format(valueAt(s.points, cursor))}</span>}
            </span>
          ))}
          {cursor !== null && <span className="tech">{formatTime(cursor, false)}</span>}
        </span>
      </figcaption>
      <svg
        className="mw-plot"
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={`${title}. ${summary}`}
        onPointerMove={point}
        onPointerLeave={() => setCursor(null)}
      >
        <g className="ms-spectrum-grid">
          {ticks.map((tick) => (
            <g key={tick}>
              <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(tick)} y2={y(tick)} />
              <text x={PAD.left - 6} y={y(tick) + 3} textAnchor="end">
                {tick}
              </text>
            </g>
          ))}
          {[0, 0.25, 0.5, 0.75, 1].map((part) => (
            <text
              key={part}
              x={PAD.left + part * plotW}
              y={HEIGHT - 6}
              textAnchor={part === 0 ? "start" : part === 1 ? "end" : "middle"}
            >
              {formatTime(part * duration, false)}
            </text>
          ))}
        </g>
        {limit && (
          <g className="mw-limit">
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(limit.value)} y2={y(limit.value)} />
            <text x={WIDTH - PAD.right} y={y(limit.value) - 4} textAnchor="end">
              {limit.label}
            </text>
          </g>
        )}
        {series.map((s) => (
          <path key={s.key} data-tone={s.tone} className="mw-line" d={linePath(s.points, x, y)} />
        ))}
        {cursor !== null && (
          <line
            className="mw-cursor"
            x1={x(cursor)}
            x2={x(cursor)}
            y1={PAD.top}
            y2={HEIGHT - PAD.bottom}
          />
        )}
      </svg>
    </figure>
  );
}
