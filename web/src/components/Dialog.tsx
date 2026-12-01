import { useEffect, useRef, useId, useState, type ReactNode } from "react";
import { reducedMotion } from "../lib/presence";
import { X } from "lucide-react";
export function Dialog({
  title,
  onClose,
  children,
}: Readonly<{
  title: string;
  onClose: () => void;
  children: ReactNode;
}>) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [closing, setClosing] = useState(false);
  // Close and Escape play the way out first; the caller's own closes (after an action) are immediate.
  const close = () => {
    if (closing) return;
    setClosing(true);
    setTimeout(onClose, reducedMotion() ? 0 : 200);
  };
  useEffect(() => {
    const previous = document.activeElement as HTMLElement;
    ref.current?.showModal();
    return () => {
      previous?.focus();
    };
  }, []);
  return (
    <dialog
      aria-labelledby={titleId}
      ref={ref}
      onCancel={(event) => (event.preventDefault(), close())}
      className="glass modal"
      data-closing={closing || undefined}
    >
      <div className="section-heading">
        <h2 id={titleId}>{title}</h2>
        <button
          type="button"
          className="icon-button"
          aria-label="Close dialog"
          onClick={close}
        >
          <X size={20} />
        </button>
      </div>
      {children}
    </dialog>
  );
}
