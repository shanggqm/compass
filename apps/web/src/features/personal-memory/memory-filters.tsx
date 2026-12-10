import {
  useId,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
  type RefObject,
} from "react";
import { Popover } from "radix-ui";
import { Check, Search, SlidersHorizontal, X } from "lucide-react";
import { Modal } from "@/components/ui/dialog";
import { UiButton } from "@/components/ui/button";
import { memoryTagLabel, memoryTypes } from "@/contracts/memory";

export const emptyFilters = { kind: "", source: "", tag: "" };
export type MemoryFilters = typeof emptyFilters;
const sources: Record<string, string> = {
  explicit: "我主动交代",
  implicit: "对话自动提炼",
  manual_ui: "手动添加",
};
const types: Record<string, string> = memoryTypes;

function FilterChoices({
  label,
  value,
  options,
  onChange,
  children,
  selectedInput,
}: {
  label: string;
  value: string;
  children?: ReactNode;
  selectedInput?: RefObject<HTMLInputElement | null>;
  options: [string, string][];
  onChange: (value: string) => void;
}) {
  const name = useId();
  return (
    <fieldset className="memory-choices">
      <legend>{label}</legend>
      {children}
      <div className="memory-choice-grid">
        {options.map(([key, text]) => (
          <label className="memory-choice" key={key}>
            <input
              type="radio"
              ref={value === key ? selectedInput : undefined}
              name={name}
              value={key}
              checked={value === key}
              onChange={() => onChange(key)}
            />
            <span>
              {value === key && <Check size={13} aria-hidden="true" />}
              {text}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

const compactQuery = "(max-width: 640px)";
function subscribeCompact(notify: () => void) {
  const media = window.matchMedia(compactQuery);
  media.addEventListener("change", notify);
  return () => media.removeEventListener("change", notify);
}
function FilterMenu({
  value,
  tags,
  onChange,
}: {
  value: MemoryFilters;
  tags: string[];
  onChange: (filters: MemoryFilters) => void;
}) {
  const compact = useSyncExternalStore(
    subscribeCompact,
    () => window.matchMedia(compactQuery).matches,
    () => false,
  );
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(value);
  const [tagSearch, setTagSearch] = useState("");
  const trigger = useRef<HTMLButtonElement>(null);
  const initialFocus = useRef<HTMLInputElement>(null);
  const count = Object.values(value).filter(Boolean).length;
  const availableTags = draft.tag && !tags.includes(draft.tag) ? [draft.tag, ...tags] : tags;
  const visibleTags = availableTags.filter((tag) =>
    tag.toLocaleLowerCase().includes(tagSearch.trim().toLocaleLowerCase()),
  );
  const heading = useId();
  function changeOpen(next: boolean) {
    if (next) {
      setDraft(value);
      setTagSearch("");
    }
    setOpen(next);
  }
  const button = (
    <button
      type="button"
      ref={trigger}
      className="memory-filter-trigger"
      aria-label={count ? `筛选，已选 ${count} 项` : "筛选"}
      aria-haspopup="dialog"
      aria-expanded={open}
      data-active={count > 0}
      onClick={compact ? () => changeOpen(true) : undefined}
    >
      <SlidersHorizontal size={16} aria-hidden="true" />
      筛选
      {count > 0 && (
        <span className="memory-filter-count" aria-hidden="true">
          {count}
        </span>
      )}
    </button>
  );
  const fields = (
    <div className="memory-filter-fields">
      <FilterChoices
        label="记忆类型"
        selectedInput={initialFocus}
        value={draft.kind}
        options={[["", "全部类型"], ...Object.entries(types)]}
        onChange={(kind) => setDraft({ ...draft, kind })}
      />
      <FilterChoices
        label="来源"
        value={draft.source}
        options={[["", "全部来源"], ...Object.entries(sources)]}
        onChange={(source) => setDraft({ ...draft, source })}
      />
      {availableTags.length > 0 && (
        <div className="memory-tag-options">
          <FilterChoices
            label="标签"
            value={draft.tag}
            options={[
              ["", "全部标签"],
              ...visibleTags.map((tag): [string, string] => [tag, "#" + memoryTagLabel(tag)]),
            ]}
            onChange={(tag) => setDraft({ ...draft, tag })}
          >
            {availableTags.length > 8 && (
              <input
                className="memory-tag-search"
                type="search"
                value={tagSearch}
                onChange={(e) => setTagSearch(e.target.value)}
                aria-label="查找标签"
                placeholder="查找标签"
              />
            )}
          </FilterChoices>
          {visibleTags.length === 0 && <p className="memory-hint">没有匹配的标签</p>}
        </div>
      )}
    </div>
  );
  const footer = (
    <div className="memory-filter-footer">
      <button
        type="button"
        className="memory-text-button"
        disabled={!Object.values(draft).some(Boolean)}
        onClick={() => {
          setDraft(emptyFilters);
          setTagSearch("");
        }}
      >
        重置
      </button>
      <UiButton variant="quiet" onClick={() => changeOpen(false)}>
        取消
      </UiButton>
      <UiButton
        onClick={() => {
          onChange(draft);
          changeOpen(false);
        }}
      >
        应用筛选
      </UiButton>
    </div>
  );
  if (compact)
    return (
      <>
        {button}
        {open && (
          <Modal
            open
            title="筛选记忆"
            onClose={() => changeOpen(false)}
            initialFocus={initialFocus}
            returnFocus={() => trigger.current}
            footer={footer}
          >
            {fields}
          </Modal>
        )}
      </>
    );
  return (
    <Popover.Root open={open} onOpenChange={changeOpen}>
      <Popover.Trigger asChild>{button}</Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={8}
          collisionPadding={12}
          className="memory-filter-popover"
          aria-labelledby={heading}
        >
          <h3 id={heading}>筛选记忆</h3>
          {fields}
          {footer}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

export function MemoryToolbar({
  group,
  onGroup,
  search,
  searchInput,
  onSearch,
  onComposition,
  filters,
  onFilters,
  tags,
  onClear,
}: {
  group: string;
  onGroup: (group: string) => void;
  search: string;
  searchInput: RefObject<HTMLInputElement | null>;
  onComposition: (composing: boolean) => void;
  onSearch: (text: string) => void;
  filters: MemoryFilters;
  onFilters: (filters: MemoryFilters) => void;
  tags: string[];
  onClear: () => void;
}) {
  const chips = [
    { key: "kind" as const, label: "类型", text: types[filters.kind] },
    { key: "source" as const, label: "来源", text: sources[filters.source] },
    { key: "tag" as const, label: "标签", text: memoryTagLabel(filters.tag) },
  ].filter((chip) => chip.text);
  return (
    <>
      <div className="memory-toolbar">
        <div className="memory-segments" role="group" aria-label="有效状态">
          {[
            ["active", "生效中"],
            ["expired", "已过期"],
          ].map(([v, t]) => (
            <button type="button" key={v} aria-pressed={v === group} onClick={() => onGroup(v)}>
              {t}
            </button>
          ))}
        </div>
        <div className="memory-search-tools">
          <div className="memory-search">
            <Search size={16} aria-hidden="true" />
            <input
              ref={searchInput}
              type="search"
              aria-label="搜索记忆"
              placeholder="搜索记忆内容或标签"
              value={search}
              maxLength={500}
              onChange={(e) => onSearch(e.target.value)}
              onCompositionStart={() => onComposition(true)}
              onCompositionEnd={(e) => {
                onSearch(e.currentTarget.value);
                onComposition(false);
              }}
            />
            {search && (
              <button
                type="button"
                aria-label="清空搜索"
                onClick={() => {
                  onSearch("");
                  searchInput.current?.focus();
                }}
              >
                <X size={14} aria-hidden="true" />
              </button>
            )}
          </div>
          <FilterMenu value={filters} tags={tags} onChange={onFilters} />
        </div>
      </div>
      {chips.length > 0 && (
        <div className="memory-applied" role="group" aria-label="已应用的筛选">
          {chips.map(({ key, label, text }) => (
            <button
              key={key}
              type="button"
              className="memory-filter-chip"
              aria-label={`移除${label}筛选，${text}`}
              onClick={() => {
                onFilters({ ...filters, [key]: "" });
                searchInput.current?.focus();
              }}
            >
              <span>{label}</span>
              <b>{text}</b>
              <X size={12} aria-hidden="true" />
            </button>
          ))}
          <button type="button" className="memory-text-button" onClick={onClear}>
            清除全部
          </button>
        </div>
      )}
    </>
  );
}
