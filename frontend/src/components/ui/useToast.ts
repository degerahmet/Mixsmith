import { createContext, useContext } from "react";

export type ToastTone = "info" | "success" | "warning" | "error";

export interface ToastInput {
  title: string;
  description?: string;
  tone?: ToastTone;
  /** Milliseconds; 0 keeps it until dismissed. */
  duration?: number;
}

export const ToastContext = createContext<((input: ToastInput) => void) | null>(null);

/** Show a toast: `const toast = useToast(); toast({ title: "Export ready", tone: "success" })`. */
export function useToast() {
  const show = useContext(ToastContext);
  if (!show) throw new Error("useToast needs <ToastProvider>");
  return show;
}
