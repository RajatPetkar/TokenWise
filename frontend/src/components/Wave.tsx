import { useEffect, useRef } from "react";

// Draw a folded ribbon from individual points, at the display's pixel density.
export function Wave({ light }: { light: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current!,
      ctx = canvas.getContext("2d")!;
    const scale = Math.min(devicePixelRatio, 3);
    canvas.width = 650 * scale;
    canvas.height = 156 * scale;
    ctx.scale(scale, scale);
    ctx.fillStyle = light ? "#06876d" : "#61f8cb";
    for (let row = 0; row < 36; row++) {
      const t = row / 35;
      for (let i = 0; i < 180; i++) {
        const u = i / 179;
        const x = u * 650;
        const fade = Math.pow(Math.sin(Math.PI * u), 1.6);
        const y =
          82 +
          fade *
            (Math.sin(11 * u - 1.1 + 3.5 * t) * (40 - 12 * t) +
              Math.cos(19 * u - 1.8 * t) * 13 +
              30 * (t - 0.5));
        ctx.globalAlpha =
          fade * (0.18 + 0.8 * Math.pow(1 - t, 2) + 0.36 * t ** 6);
        ctx.beginPath();
        ctx.arc(x, y, 1.05 - 0.37 * t, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }, [light]);
  return <canvas aria-hidden className="wave" ref={ref} />;
}
