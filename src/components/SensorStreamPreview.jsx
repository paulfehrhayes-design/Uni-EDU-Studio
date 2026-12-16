import React, { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { createPortal } from 'react-dom';

const PREVIEW_INTERVAL_MS = 600;
const MIN_CHART_RANGE = 0.1;

function SensorSparkline({ title, samples, readValue, unit = '' }) {
  const values = samples.map(readValue).filter(Number.isFinite);
  if (!values.length) {
    return (
      <div className="rounded-lg border border-slate-700 bg-slate-900 p-2 text-xs text-slate-400">
        {title}: waiting for samples
      </div>
    );
  }
  const minimum = Math.min(...values);
  const maximum = Math.max(...values);
  const range = Math.max(maximum - minimum, MIN_CHART_RANGE);
  const center = (minimum + maximum) / 2;
  const points = values.map((value, index) => {
    const x = values.length < 2 ? 0 : (index / (values.length - 1)) * 100;
    const y = 17 - ((value - center) / range) * 26;
    return `${x},${y}`;
  }).join(' ');
  const latest = values[values.length - 1];
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-900 p-2">
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="text-slate-300">{title}</span>
        <span className="font-mono text-cyan-300">{latest.toFixed(3)}{unit}</span>
      </div>
      <svg viewBox="0 0 100 34" className="mt-1 h-12 w-full" role="img" aria-label={`${title} recent history`}>
        <polyline points={points} fill="none" stroke="#22d3ee" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      </svg>
    </div>
  );
}

function drawLidar(canvas, payload) {
  if (!canvas || !payload?.points) return;
  const context = canvas.getContext('2d');
  const { width, height } = canvas;
  context.fillStyle = '#07111f';
  context.fillRect(0, 0, width, height);
  const range = 6;
  const scale = Math.min(width, height) / (range * 2);
  const cx = width / 2;
  const cy = height / 2;
  context.strokeStyle = '#26384f';
  context.lineWidth = 1;
  for (let meter = -range; meter <= range; meter += 1) {
    context.beginPath();
    context.moveTo(cx + meter * scale, 0);
    context.lineTo(cx + meter * scale, height);
    context.stroke();
    context.beginPath();
    context.moveTo(0, cy + meter * scale);
    context.lineTo(width, cy + meter * scale);
    context.stroke();
  }
  context.strokeStyle = '#64748b';
  context.beginPath();
  context.moveTo(cx, 0);
  context.lineTo(cx, height);
  context.stroke();
  context.beginPath();
  context.moveTo(0, cy);
  context.lineTo(width, cy);
  context.stroke();
  for (const [x, y, z] of payload.points) {
    const px = cx + y * scale;
    const py = cy - x * scale;
    if (px < 0 || px >= width || py < 0 || py >= height) continue;
    const intensity = Math.max(0, Math.min(1, (z + 1) / 3));
    context.fillStyle = `rgb(${Math.round(40 + intensity * 180)}, ${Math.round(220 - intensity * 100)}, 255)`;
    context.fillRect(px, py, 2, 2);
  }
  context.fillStyle = '#f8fafc';
  context.beginPath();
  context.arc(cx, cy, 4, 0, Math.PI * 2);
  context.fill();
}

function drawCamera(canvas, frame) {
  if (!canvas || !frame?.data) return;
  const { width, height, step, encoding, bigEndian } = frame;
  const source = new DataView(frame.data);
  const pixels = new Uint8ClampedArray(width * height * 4);
  const bytesPerPixel = {
    rgb8: 3, bgr8: 3, rgba8: 4, bgra8: 4, mono8: 1,
    '16uc1': 2, mono16: 2, '32fc1': 4,
  }[encoding];
  if (!bytesPerPixel || step < width * bytesPerPixel || source.byteLength !== step * height) return;
  for (let row = 0; row < height; row += 1) {
    for (let column = 0; column < width; column += 1) {
      const sourceIndex = row * step + column * bytesPerPixel;
      const targetIndex = (row * width + column) * 4;
      let red;
      let green;
      let blue;
      if (encoding === 'rgb8' || encoding === 'rgba8') {
        red = source.getUint8(sourceIndex);
        green = source.getUint8(sourceIndex + 1);
        blue = source.getUint8(sourceIndex + 2);
      } else if (encoding === 'bgr8' || encoding === 'bgra8') {
        blue = source.getUint8(sourceIndex);
        green = source.getUint8(sourceIndex + 1);
        red = source.getUint8(sourceIndex + 2);
      } else if (encoding === 'mono8') {
        red = green = blue = source.getUint8(sourceIndex);
      } else {
        const depth = encoding === '32fc1'
          ? source.getFloat32(sourceIndex, !bigEndian)
          : source.getUint16(sourceIndex, !bigEndian) / 1000;
        const shade = Number.isFinite(depth) && depth > 0
          ? Math.round(255 * (1 - Math.min(depth / 5, 1)))
          : 0;
        red = green = blue = shade;
      }
      pixels[targetIndex] = red;
      pixels[targetIndex + 1] = green;
      pixels[targetIndex + 2] = blue;
      pixels[targetIndex + 3] = 255;
    }
  }
  canvas.width = width;
  canvas.height = height;
  canvas.getContext('2d').putImageData(new ImageData(pixels, width, height), 0, 0);
}

function telemetrySamples(telemetry) {
  return {
    imu: telemetry?.imu?.samples || [],
    odometry: (telemetry?.odometry || []).flatMap((series, seriesIndex) =>
      (series.frames || [])
        .filter((frame) => frame.samples?.length)
        .map((frame) => ({
          frame_id: frame.frame_id,
          source: frame.samples[0].source || 'unknown',
          seriesIndex,
          samples: frame.samples,
        })),
    ),
  };
}

export default function SensorStreamPreview({ target, token, onClose }) {
  const [payload, setPayload] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const canvasRef = useRef(null);
  const active = Boolean(target);
  const kind = target?.kind;

  useEffect(() => {
    if (!active) return undefined;
    let cancelled = false;
    let busy = false;
    const load = async () => {
      if (busy) return;
      busy = true;
      try {
        const headers = { Authorization: `Bearer ${token}` };
        let nextPayload;
        if (kind === 'camera') {
          const response = await fetch(
            `/api/sensors/camera/frame?topic=${encodeURIComponent(target.topic)}`,
            { headers, cache: 'no-store' },
          );
          if (!response.ok) {
            const body = await response.json().catch(() => ({}));
            throw new Error(body.detail || `Camera preview failed (${response.status}).`);
          }
          nextPayload = {
            data: await response.arrayBuffer(),
            width: Number(response.headers.get('X-Camera-Width')),
            height: Number(response.headers.get('X-Camera-Height')),
            step: Number(response.headers.get('X-Camera-Step')),
            encoding: response.headers.get('X-Camera-Encoding'),
            bigEndian: response.headers.get('X-Camera-Big-Endian') === '1',
            frameId: response.headers.get('X-Camera-Frame-Id'),
            ageMs: Number(response.headers.get('X-Camera-Receive-Age-Ms')),
          };
        } else {
          const url = kind === 'lidar'
            ? `/api/sensors/lidar/preview?source_id=${encodeURIComponent(target.sourceId)}`
            : '/api/sensors/telemetry';
          const response = await fetch(url, { headers, cache: 'no-store' });
          const body = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(body.detail || `Sensor preview failed (${response.status}).`);
          nextPayload = body;
        }
        if (!cancelled) {
          setPayload(nextPayload);
          setError('');
          setLoading(false);
        }
      } catch (requestError) {
        if (!cancelled) {
          setError(requestError.message || 'Sensor preview is unavailable.');
          setLoading(false);
        }
      } finally {
        busy = false;
      }
    };
    setPayload(null);
    setError('');
    setLoading(true);
    load();
    const timer = window.setInterval(load, PREVIEW_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [active, kind, target?.sourceId, target?.topic, token]);

  useEffect(() => {
    if (kind === 'lidar') drawLidar(canvasRef.current, payload);
    if (kind === 'camera') drawCamera(canvasRef.current, payload);
  }, [kind, payload]);

  useEffect(() => {
    if (!active) return undefined;
    const closeOnEscape = (event) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [active, onClose]);

  if (!active) return null;
  const histories = kind === 'telemetry' ? telemetrySamples(payload) : null;
  const imu = histories?.imu || [];
  const odometry = histories?.odometry || [];
  return createPortal(
    <div className="fixed inset-0 z-[120] flex items-center justify-center bg-slate-950/80 p-3" role="dialog" aria-modal="true" aria-label={target.title}>
      <div className="max-h-[94vh] w-full max-w-5xl overflow-y-auto rounded-2xl border border-slate-700 bg-slate-950 p-4 text-slate-100 shadow-2xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold">{target.title}</h2>
            {target.topic && <p className="mt-1 break-all text-xs text-slate-400">{target.topic}</p>}
            {target.sourceId && (
              <p className="mt-1 text-xs text-slate-400">
                Source {target.sourceId}
                {payload?.base_frame === true
                  ? ' · base-frame top view'
                  : ' · sensor-frame preview only; not robot-aligned'}
              </p>
            )}
          </div>
          <button type="button" onClick={onClose} className="rounded-lg p-2 text-slate-300 hover:bg-slate-800" aria-label="Close sensor preview">
            <X size={18} />
          </button>
        </div>
        <p className="mt-2 text-xs text-slate-400" role="status" aria-live="polite">
          {error || (loading ? 'Waiting for sensor data…' : 'Live, transient preview. Frames and telemetry are not recorded.')}
        </p>
        {kind === 'lidar' && (
          <div className="mt-3 rounded-xl border border-slate-800 bg-slate-900 p-2">
            <canvas ref={canvasRef} width={640} height={480} className="h-[min(60vh,480px)] w-full" aria-label="MID-360 point cloud preview" />
            <p className="px-2 pb-1 text-[10px] text-slate-400">
              {payload?.points?.length ?? 0} displayed points · {payload?.frame_id || 'waiting for frame'} · {payload?.base_frame === true ? 'base aligned' : 'sensor frame; distance unavailable until TF is valid'} · receive age {payload?.receive_age_ms ?? '—'} ms
            </p>
          </div>
        )}
        {kind === 'camera' && (
          <div className="mt-3 flex min-h-48 items-center justify-center rounded-xl border border-slate-800 bg-black p-2">
            <canvas ref={canvasRef} className="max-h-[65vh] max-w-full object-contain" aria-label="Camera image preview" />
          </div>
        )}
        {kind === 'telemetry' && (
          <div className="mt-3 space-y-3">
            <section>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-cyan-300">IMU history · radians, radians/s, m/s²</h3>
              {imu.length ? (
                <div className="grid gap-2 sm:grid-cols-3">
                  {['rpy', 'gyroscope', 'accelerometer'].flatMap((field) =>
                    [0, 1, 2].map((axis) => (
                      <SensorSparkline
                        key={`${field}-${axis}`}
                        title={`${field} ${['x', 'y', 'z'][axis]}`}
                        samples={imu}
                        readValue={(sample) => sample.imu_state?.[field]?.[axis]}
                      />
                    )),
                  )}
                </div>
              ) : <p className="text-xs text-slate-400">{payload?.imu?.reason || 'No fresh IMU history.'}</p>}
            </section>
            <div className="space-y-3">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-cyan-300">Odometry history · meters and radians</h3>
              {odometry.length ? odometry.map((series) => (
                <section key={`${series.seriesIndex}-${series.frame_id}`}>
                  <h4 className="mb-2 text-xs text-slate-400">
                    {series.frame_id} · {series.source}
                    {odometry.length > 1 ? ` · stream ${series.seriesIndex + 1}` : ''}
                  </h4>
                  <div className="grid gap-2 sm:grid-cols-3">
                    {['x', 'y', 'yaw_rad'].map((field) => (
                      <SensorSparkline
                        key={field}
                        title={field}
                        samples={series.samples}
                        readValue={(sample) => sample[field]}
                      />
                    ))}
                  </div>
                </section>
              )) : <p className="text-xs text-slate-400">Waiting for fresh odometry/localization samples.</p>}
            </div>
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
}
