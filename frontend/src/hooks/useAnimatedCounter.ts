"use client";

import { useEffect, useState } from "react";

export function useAnimatedCounter(target: number, duration = 800, decimals = 0): string {
  const [current, setCurrent] = useState(0);

  useEffect(() => {
    const start = performance.now();
    const from = 0;

    function tick(now: number) {
      const elapsed = now - start;
      const progress = Math.min(elapsed / duration, 1);
      // cubic-bezier easing approximation
      const eased = 1 - Math.pow(1 - progress, 3);
      setCurrent(from + (target - from) * eased);
      if (progress < 1) requestAnimationFrame(tick);
    }

    requestAnimationFrame(tick);
  }, [target, duration]);

  return current.toFixed(decimals);
}
