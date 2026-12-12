"use client";
import { useId, type ReactNode } from "react";

export function OpsTabs({
  label,
  items,
  active,
  onSelect,
  children,
}: {
  label: string;
  items: { id: string; label: string }[];
  active: string;
  onSelect: (id: string) => void;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <>
      <div className="mo-tabs" role="tablist" aria-label={label}>
        {items.map((item, index) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            id={id + "-tab-" + item.id}
            aria-selected={item.id === active}
            aria-controls={id + "-panel"}
            tabIndex={item.id === active ? 0 : -1}
            onClick={() => onSelect(item.id)}
            onKeyDown={(event) => {
              const next = {
                ArrowRight: (index + 1) % items.length,
                ArrowLeft: (index + items.length - 1) % items.length,
                Home: 0,
                End: items.length - 1,
              }[event.key];
              if (next === undefined) return;
              event.preventDefault();
              onSelect(items[next].id);
              document.getElementById(id + "-tab-" + items[next].id)?.focus();
            }}
          >
            {item.label}
          </button>
        ))}
      </div>
      <div
        className="mo-tab-panel"
        role="tabpanel"
        id={id + "-panel"}
        aria-labelledby={id + "-tab-" + active}
      >
        {children}
      </div>
    </>
  );
}
