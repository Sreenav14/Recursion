import { type KeyboardEvent, type ReactNode, useEffect, useId, useRef, useState } from "react";
import type { LucideIcon } from "lucide-react";

interface TabsProps<T extends string> {
  tabs: { id: T; label: string; icon?: LucideIcon; count?: number; countLabel?: readonly [string, string] }[];
  active: T;
  onChange: (id: T) => void;
  children: ReactNode;
  label?: string;
  appearance?: "studio";
  manualActivation?: boolean;
}

export function Tabs<T extends string>({ tabs, active, onChange, children, label = "Sections", appearance, manualActivation = false }: TabsProps<T>) {
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  const previous = useRef(active);
  useEffect(() => {
    // In-panel navigation can unmount the focused link. Leave tab keys and dialogs alone.
    if (manualActivation && previous.current !== active && document.activeElement === document.body) {
      panel.current?.focus({ preventScroll: true });
    }
    previous.current = active;
  }, [active, manualActivation]);
  const [focused, setFocused] = useState<T>();
  const onKey = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let next = index;
    if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
    else if (event.key === "ArrowLeft") next = (index + tabs.length - 1) % tabs.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = tabs.length - 1;
    else return;
    const tab = tabs[next];
    if (!tab) return;
    event.preventDefault();
    if (!manualActivation) onChange(tab.id);
    document.getElementById(`${id}-tab-${tab.id}`)?.focus();
  };
  return (
    <div className="min-w-0">
      <div role="tablist" aria-label={label}
        onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setFocused(undefined); }}
        className={`flex min-w-0 gap-1 overflow-x-auto overflow-y-hidden border-b border-line ${appearance === "studio" ? "studio-tabs" : ""}`}>
        {tabs.map((tab, index) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={`${id}-tab-${tab.id}`}
            aria-controls={`${id}-panel`}
            aria-selected={active === tab.id}
            tabIndex={(manualActivation ? focused ?? active : active) === tab.id ? 0 : -1}
            onFocus={manualActivation ? () => setFocused(tab.id) : undefined}
            onClick={() => onChange(tab.id)}
            onKeyDown={(event) => onKey(event, index)}
            aria-label={tab.label}
            aria-describedby={tab.count !== undefined && tab.count > 0 ? `${id}-count-${tab.id}` : undefined}
            className={`shrink-0 border-b-2 px-3 py-2 text-[13px] font-medium focus-visible:outline-offset-[-2px] ${
              active === tab.id
                ? "border-brand text-ink"
                : "border-transparent text-muted hover:text-ink"
            }`}
          >
            {tab.icon && <tab.icon size={15} aria-hidden />}
            {tab.label}
            {tab.count !== undefined && tab.count > 0 && <span id={`${id}-count-${tab.id}`} className="text-xs text-muted" aria-hidden>{tab.count}{tab.countLabel && <span className="sr-only"> {tab.countLabel[tab.count === 1 ? 0 : 1]}</span>}</span>}
          </button>
        ))}
      </div>
      <div ref={panel} role="tabpanel" id={`${id}-panel`} aria-labelledby={`${id}-tab-${active}`} tabIndex={0} className="min-w-0 pt-5">
        {children}
      </div>
    </div>
  );
}
