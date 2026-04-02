import React from "react";

// Simple pass-through mock for framer-motion
const motion = new Proxy(
  {},
  {
    get(_target, prop: string) {
      // Return a simple forwardRef component that renders the HTML element
      return React.forwardRef(function MotionComponent(props: Record<string, unknown>, ref: React.Ref<Element>) {
        const {
          initial, animate, exit, variants, custom, whileHover, whileTap,
          whileInView, transition, layout, layoutId, onAnimationComplete,
          ...domProps
        } = props;
        return React.createElement(prop, { ...domProps, ref });
      });
    },
  }
);

const AnimatePresence = ({ children }: { children: React.ReactNode }) => <>{children}</>;

export { motion, AnimatePresence };
