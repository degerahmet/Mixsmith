/**
 * Modal dialog: Radix handles focus trapping, Escape, and labelling; Motion animates the
 * backdrop and the panel in and out.
 */
import { AnimatePresence, motion } from "motion/react";
import { Dialog as DialogPrimitive } from "radix-ui";
import type { ReactNode } from "react";

import { dialog, overlay } from "../../design/motion";
import { IconButton } from "./Button";

interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  size?: "sm" | "md" | "lg";
  children: ReactNode;
  /** Sticky footer, usually the actions. */
  footer?: ReactNode;
}

export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  size = "md",
  children,
  footer,
}: DialogProps) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <AnimatePresence>
        {open && (
          <DialogPrimitive.Portal forceMount>
            <DialogPrimitive.Overlay asChild forceMount>
              <motion.div
                className="dialog-overlay"
                variants={overlay}
                initial="hidden"
                animate="visible"
                exit="exit"
              />
            </DialogPrimitive.Overlay>
            <div className="dialog-positioner">
              <DialogPrimitive.Content
                asChild
                forceMount
                {...(description ? {} : { "aria-describedby": undefined })}
              >
                <motion.div
                  className={`dialog dialog-${size}`}
                  variants={dialog}
                  initial="hidden"
                  animate="visible"
                  exit="exit"
                  data-lenis-prevent
                >
                  <header className="dialog-header">
                    <div className="stack-sm">
                      <DialogPrimitive.Title className="dialog-title">
                        {title}
                      </DialogPrimitive.Title>
                      {description && (
                        <DialogPrimitive.Description className="dialog-description">
                          {description}
                        </DialogPrimitive.Description>
                      )}
                    </div>
                    <DialogPrimitive.Close asChild>
                      <IconButton icon="x" label="Close" noTooltip />
                    </DialogPrimitive.Close>
                  </header>
                  <div className="dialog-body">{children}</div>
                  {footer && <footer className="dialog-footer">{footer}</footer>}
                </motion.div>
              </DialogPrimitive.Content>
            </div>
          </DialogPrimitive.Portal>
        )}
      </AnimatePresence>
    </DialogPrimitive.Root>
  );
}
