"use client";

import { motion, type Variants } from "framer-motion";
import type { ReactNode, CSSProperties } from "react";

/* ═══════════════════════════════════════════════════════════
   Stagger Container — wraps children so they cascade in
   ═══════════════════════════════════════════════════════════ */
const staggerContainer: Variants = {
  hidden: {},
  visible: {
    transition: {
      staggerChildren: 0.07,
      delayChildren: 0.02,
    },
  },
};

export function StaggerContainer({
  children,
  className = "",
  style,
}: {
  children: ReactNode;
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <motion.div
      variants={staggerContainer}
      initial="hidden"
      animate="visible"
      className={className}
      style={style}
    >
      {children}
    </motion.div>
  );
}

/* ═══════════════════════════════════════════════════════════
   PageStagger — drop-in <div> replacement that auto-
   stagger-fades every direct child on mount / key change.
   Wraps children in motion.div with cascade timing.
   ═══════════════════════════════════════════════════════════ */
const pageStaggerVariants: Variants = {
  hidden: {},
  visible: {
    transition: {
      staggerChildren: 0.08,
      delayChildren: 0.04,
    },
  },
};

const pageChildVariant: Variants = {
  hidden: { opacity: 0, y: 22, filter: "blur(6px)" },
  visible: {
    opacity: 1,
    y: 0,
    filter: "blur(0px)",
    transition: { duration: 0.5, ease: [0.22, 1, 0.36, 1] },
  },
};

export function PageStagger({
  children,
  className = "",
  style,
}: {
  children: ReactNode;
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <motion.div
      variants={pageStaggerVariants}
      initial="hidden"
      animate="visible"
      className={className}
      style={style}
    >
      {Array.isArray(children)
        ? children.map((child, i) =>
            child ? (
              <motion.div key={i} variants={pageChildVariant}>
                {child}
              </motion.div>
            ) : null
          )
        : <motion.div variants={pageChildVariant}>{children}</motion.div>
      }
    </motion.div>
  );
}

/* ═══════════════════════════════════════════════════════════
   FadeIn — individual element that fades + slides up
   ═══════════════════════════════════════════════════════════ */
const fadeUpVariant: Variants = {
  hidden: { opacity: 0, y: 18, filter: "blur(6px)" },
  visible: {
    opacity: 1,
    y: 0,
    filter: "blur(0px)",
    transition: { duration: 0.45, ease: [0.25, 0.46, 0.45, 0.94] },
  },
};

const fadeScaleVariant: Variants = {
  hidden: { opacity: 0, scale: 0.96, filter: "blur(4px)" },
  visible: {
    opacity: 1,
    scale: 1,
    filter: "blur(0px)",
    transition: { duration: 0.4, ease: [0.25, 0.46, 0.45, 0.94] },
  },
};

const fadeSlideRightVariant: Variants = {
  hidden: { opacity: 0, x: -20 },
  visible: {
    opacity: 1,
    x: 0,
    transition: { duration: 0.4, ease: [0.25, 0.46, 0.45, 0.94] },
  },
};

const variantMap = {
  up: fadeUpVariant,
  scale: fadeScaleVariant,
  right: fadeSlideRightVariant,
};

export function FadeIn({
  children,
  variant = "up",
  className = "",
  style,
  delay = 0,
}: {
  children: ReactNode;
  variant?: "up" | "scale" | "right";
  className?: string;
  style?: CSSProperties;
  delay?: number;
}) {
  const v = variantMap[variant];
  return (
    <motion.div
      variants={v}
      initial="hidden"
      animate="visible"
      transition={{ delay }}
      className={className}
      style={style}
    >
      {children}
    </motion.div>
  );
}

/* ═══════════════════════════════════════════════════════════
   FadeInChild — must be inside a StaggerContainer
   (uses parent variants, no own initial/animate)
   ═══════════════════════════════════════════════════════════ */
export function FadeInChild({
  children,
  variant = "up",
  className = "",
  style,
}: {
  children: ReactNode;
  variant?: "up" | "scale" | "right";
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <motion.div variants={variantMap[variant]} className={className} style={style}>
      {children}
    </motion.div>
  );
}
