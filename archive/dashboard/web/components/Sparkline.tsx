// Minimal dependency-free SVG line chart for value-over-time.
export function Sparkline({
  points,
  width = 640,
  height = 180,
}: {
  points: { date: string; total: number }[];
  width?: number;
  height?: number;
}) {
  if (points.length === 0) return <p className="text-sm text-gray-500">No data yet.</p>;
  const values = points.map((p) => p.total);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  const stepX = points.length > 1 ? width / (points.length - 1) : 0;
  const path = points
    .map((p, i) => {
      const x = i * stepX;
      const y = height - ((p.total - min) / range) * (height - 20) - 10;
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <svg width={width} height={height} className="w-full">
      <path d={path} fill="none" stroke="#111827" strokeWidth={2} />
    </svg>
  );
}
