"use client";

import { useEffect, useRef } from "react";

export default function CyanCursor() {
  const dotRef = useRef<HTMLDivElement>(null);
  const glowRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const dot = dotRef.current;
    const glow = glowRef.current;
    if (!dot || !glow) return;

    let mouseX = -100;
    let mouseY = -100;
    let glowX = -100;
    let glowY = -100;

    const onMove = (e: MouseEvent) => {
      mouseX = e.clientX;
      mouseY = e.clientY;
      dot.style.transform = `translate(${mouseX}px, ${mouseY}px)`;
    };

    const onEnter = () => {
      dot.style.opacity = "1";
      glow.style.opacity = "1";
    };

    const onLeave = () => {
      dot.style.opacity = "0";
      glow.style.opacity = "0";
    };

    // Smooth trailing glow
    let raf: number;
    const animate = () => {
      glowX += (mouseX - glowX) * 0.15;
      glowY += (mouseY - glowY) * 0.15;
      glow.style.transform = `translate(${glowX}px, ${glowY}px)`;
      raf = requestAnimationFrame(animate);
    };
    raf = requestAnimationFrame(animate);

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseenter", onEnter);
    document.addEventListener("mouseleave", onLeave);

    return () => {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseenter", onEnter);
      document.removeEventListener("mouseleave", onLeave);
      cancelAnimationFrame(raf);
    };
  }, []);

  const shared: React.CSSProperties = {
    position: "fixed",
    top: 0,
    left: 0,
    pointerEvents: "none",
    zIndex: 99999,
    willChange: "transform",
  };

  return (
    <>
      {/* Outer glow — trails slightly behind */}
      <div
        ref={glowRef}
        style={{
          ...shared,
          width: 28,
          height: 28,
          marginLeft: -14,
          marginTop: -14,
          borderRadius: "50%",
          background: "radial-gradient(circle, rgba(6,182,212,0.35) 0%, rgba(6,182,212,0) 70%)",
          opacity: 0,
          transition: "opacity 0.3s ease",
        }}
      />
      {/* Inner dot — snaps to cursor */}
      <div
        ref={dotRef}
        style={{
          ...shared,
          width: 10,
          height: 10,
          marginLeft: -5,
          marginTop: -5,
          borderRadius: "50%",
          background: "#22D3EE",
          boxShadow: "0 0 6px 2px rgba(34,211,238,0.5), 0 0 12px 4px rgba(6,182,212,0.25)",
          opacity: 0,
          transition: "opacity 0.3s ease",
        }}
      />
    </>
  );
}
