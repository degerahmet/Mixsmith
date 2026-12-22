/**
 * Toast notifications: brief, polite messages that stack in a corner and leave on their
 * own. Use them to confirm something finished ("Export ready"); show errors that need
 * action next to the control that failed instead.
 */
import { AnimatePresence, motion } from "motion/react";
import { type ReactNode, useCallback, useMemo, useRef, useState } from "react";

import { toast as toastVariants } from "../../design/motion";
import { Icon, type IconName } from "./Icon";
import { ToastContext, type ToastInput, type ToastTone } from "./useToast";

interface ToastItem extends Required<Omit<ToastInput, "description">> {
  id: number;
  description?: string;
}

const TONE_ICONS: Record<ToastTone, IconName> = {
  info: "info",
  success: "check-circle",
  warning: "alert",
  error: "error",
};

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => {
    setItems((current) => current.filter((item) => item.id !== id));
  }, []);

  const show = useCallback(
    ({ title, description, tone = "info", duration = 4500 }: ToastInput) => {
      const id = nextId.current++;
      setItems((current) => [...current.slice(-3), { id, title, description, tone, duration }]);
      if (duration > 0) window.setTimeout(() => dismiss(id), duration);
    },
    [dismiss],
  );

  const value = useMemo(() => show, [show]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="toasts" aria-live="polite" aria-relevant="additions">
        <AnimatePresence initial={false}>
          {items.map((item) => (
            <motion.div
              key={item.id}
              layout
              className={`toast toast-${item.tone}`}
              role={item.tone === "error" ? "alert" : "status"}
              variants={toastVariants}
              initial="hidden"
              animate="visible"
              exit="exit"
            >
              <Icon name={TONE_ICONS[item.tone]} size={18} className="toast-icon" />
              <div className="toast-text">
                <p className="toast-title">{item.title}</p>
                {item.description && <p className="toast-description">{item.description}</p>}
              </div>
              <button
                type="button"
                className="toast-close"
                aria-label="Dismiss notification"
                onClick={() => dismiss(item.id)}
              >
                <Icon name="x" size={14} />
              </button>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </ToastContext.Provider>
  );
}
