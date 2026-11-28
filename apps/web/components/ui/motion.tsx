"use client";

import { useEffect, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { motion } from "motion/react";

export function FadeRise({
  children,
  delay = 0,
  className = "",
}: {
  children: ReactNode;
  delay?: number;
  className?: string;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        duration: 0.36,
        delay,
        ease: [0.16, 1, 0.3, 1],
      }}
      className={className}
    >
      {children}
    </motion.div>
  );
}

/**
 * Interactive pointer-spotlight card (subtle crimson sheen on hover).
 * Underlying content stays fully visible and keyboard-reachable.
 */
export function SpotlightCard({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement | null>(null);

  function handleMove(event: PointerEvent<HTMLDivElement>) {
    const el = ref.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const x = ((event.clientX - rect.left) / Math.max(1, rect.width)) * 100;
    const y = ((event.clientY - rect.top) / Math.max(1, rect.height)) * 100;
    el.style.setProperty("--mouse-x", `${x.toFixed(1)}%`);
    el.style.setProperty("--mouse-y", `${y.toFixed(1)}%`);
  }

  return (
    <div
      ref={ref}
      onPointerMove={handleMove}
      className={`spotlight-card card-sheet card-sheet-hover ${className}`}
    >
      <div className="spotlight-layer" aria-hidden="true" />
      <div className="relative z-10 h-full">{children}</div>
    </div>
  );
}

/**
 * Restrained Vampire Noir ambient radial lighting backdrop (Spec §3 & §11).
 * Avoids heavy neon glow or loud floating blobs.
 */
export function AuroraBackdrop({ subtle = false }: { subtle?: boolean }) {
  return (
    <div
      aria-hidden="true"
      className={`pointer-events-none fixed inset-0 -z-10 overflow-hidden ${
        subtle ? "opacity-70" : "opacity-100"
      }`}
      style={{
        background:
          "radial-gradient(ellipse at 82% 8%, var(--ambient-top), transparent 45%), radial-gradient(circle at 12% 92%, var(--ambient-bottom), transparent 40%)",
      }}
    />
  );
}

/**
 * Smooth easing count-up metric for dashboard / admin stats.
 */
export function AnimatedNumber({ value }: { value: number }) {
  const [display, setDisplay] = useState(value);
  const prevRef = useRef(value);

  useEffect(() => {
    if (
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    ) {
      setDisplay(value);
      prevRef.current = value;
      return;
    }

    const from = prevRef.current;
    const to = value;
    prevRef.current = to;
    if (from === to) {
      setDisplay(to);
      return;
    }

    const duration = 380;
    const start = performance.now();
    let raf = 0;

    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      setDisplay(Math.round(from + (to - from) * eased));
      if (t < 1) raf = requestAnimationFrame(tick);
    };

    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value]);

  return <>{display}</>;
}
