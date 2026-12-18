import { HelpCircle, X } from "lucide-react";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";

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
  const [openAbove, setOpenAbove] = useState(false);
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

    document.addEventListener("mousedown", handleMouseDown);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleMouseDown);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  const handleToggle = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    if (!open && rootRef.current) {
      const rect = rootRef.current.getBoundingClientRect();
      setOpenAbove(window.innerHeight - rect.bottom < 190 && rect.top > 190);
    }
    setOpen((prev) => !prev);
  };

  const alignClass =
    align === "left"
      ? "left-0"
      : align === "right"
        ? "right-0"
        : "left-1/2 -translate-x-1/2";

  const positionClass = openAbove ? "bottom-full mb-2" : "top-full mt-2";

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

      {open && (
        <span
          id={titleId}
          role="dialog"
          aria-label={title}
          onClick={(e) => e.stopPropagation()}
          className={`absolute z-40 block w-64 max-w-[calc(100vw-2rem)] rounded-xl border border-stone-200 bg-white p-3 text-left text-xs font-normal normal-case tracking-normal leading-relaxed text-stone-700 shadow-lg sm:w-72 ${positionClass} ${alignClass}`}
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
