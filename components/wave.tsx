type Point = { sine: number; tri: number; sq: number };

const series = [
  { key: "sine" as const, label: "正弦", color: "#8dff9a" },
  { key: "tri" as const, label: "三角", color: "#f0c14a" },
  { key: "sq" as const, label: "方波", color: "#8eb6ff" },
];

export function Wave({ points }: { points: Point[] }) {
  if (points.length < 2) {
    return <p className="text-sm text-muted-foreground">串口里还没有 wave 行。</p>;
  }
  const width = 360;
  const height = 132;
  const pathFor = (key: "sine" | "tri" | "sq") =>
    points
      .map((point, index) => {
        const x = (index / (points.length - 1)) * (width - 8) + 4;
        const y = height / 2 - (point[key] / 100) * (height / 2 - 10);
        return `${index === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} className="h-32 w-full" role="img" aria-label="串口波形">
        <line x1="0" y1={height / 2} x2={width} y2={height / 2} stroke="currentColor" strokeOpacity="0.2" />
        {series.map((item) => (
          <path key={item.key} d={pathFor(item.key)} fill="none" stroke={item.color} strokeWidth="1.6" />
        ))}
      </svg>
      <div className="mt-1 flex gap-3 text-xs text-muted-foreground">
        {series.map((item) => (
          <span key={item.key} className="inline-flex items-center gap-1">
            <span className="inline-block size-2 rounded-full" style={{ background: item.color }} />
            {item.label}
          </span>
        ))}
      </div>
    </div>
  );
}
