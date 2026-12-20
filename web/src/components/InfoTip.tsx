import { HelpCircle, X } from "lucide-react";
import { type CSSProperties, type ReactNode, useEffect, useId, useRef, useState } from "react";

export interface InfoTipProps {
  title: string;
  children: ReactNode;
  ariaLabel?: string;
  tone?: "light" | "dark";
  align?: "left" | "right" | "center";
}

export function InfoTip({
  title,
  children,
  ariaLabel,
  tone = "light",
  align = "center",
}: InfoTipProps) {
  const [open, setOpen] = useState(false);
  const [popoverStyle, setPopoverStyle] = useState<CSSProperties | null>(null);
  const rootRef = useRef<HTMLSpanElement | null>(null);
  const titleId = useId();

  useEffect(() => {
    if (!open) return;

    const handleMouseDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };

    const handleViewportChange = () => {
      setOpen(false);
    };

    document.addEventListener("mousedown", handleMouseDown);
    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("scroll", handleViewportChange, { capture: true, passive: true });
    window.addEventListener("resize", handleViewportChange, { passive: true });
    return () => {
      document.removeEventListener("mousedown", handleMouseDown);
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("scroll", handleViewportChange, { capture: true });
      window.removeEventListener("resize", handleViewportChange);
    };
  }, [open]);

  const handleToggle = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    if (!open && rootRef.current) {
      const rect = rootRef.current.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const width = Math.min(288, vw - 32);
      const idealLeft =
        align === "left"
          ? rect.left
          : align === "right"
            ? rect.right - width
            : rect.left + rect.width / 2 - width / 2;
      const left = Math.max(16, Math.min(idealLeft, vw - width - 16));
      const openAbove = vh - rect.bottom < 190 && rect.top > 190;
      const style: CSSProperties = {
        width: `${width}px`,
        left: `${left}px`,
        ...(openAbove ? { bottom: `${vh - rect.top + 8}px` } : { top: `${rect.bottom + 8}px` }),
      };
      setPopoverStyle(style);
    }
    setOpen((prev) => !prev);
  };

  const buttonToneClass =
    tone === "dark"
      ? "text-teal-100/80 hover:bg-white/15 hover:text-white focus-visible:ring-white/80"
      : "text-stone-400 hover:bg-stone-200/70 hover:text-[#0F5C58] focus-visible:ring-[#0F5C58]";

  return (
    <span ref={rootRef} className="relative inline-flex items-center align-middle">
      <button
        type="button"
        aria-expanded={open}
        aria-label={ariaLabel ?? `Explicar: ${title}`}
        aria-controls={open ? titleId : undefined}
        onClick={handleToggle}
        className={`inline-flex h-5 w-5 items-center justify-center rounded-full transition focus-visible:ring-2 focus-visible:outline-none ${buttonToneClass}`}
      >
        <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
      </button>

      {open && popoverStyle && (
        <span
          id={titleId}
          role="dialog"
          aria-label={title}
          onClick={(e) => e.stopPropagation()}
          style={popoverStyle}
          className="fixed z-50 block rounded-xl border border-stone-200 bg-white p-3 text-left text-xs font-normal normal-case tracking-normal leading-relaxed text-stone-700 shadow-lg"
        >
          <span className="mb-1 flex items-start justify-between gap-2">
            <span className="font-semibold text-stone-900">{title}</span>
            <button
              type="button"
              aria-label="Fechar explicação"
              onClick={() => setOpen(false)}
              className="rounded p-0.5 text-stone-400 transition hover:bg-stone-100 hover:text-stone-700"
            >
              <X className="h-3 w-3" aria-hidden="true" />
            </button>
          </span>
          <span className="block text-stone-600">{children}</span>
        </span>
      )}
    </span>
  );
}
