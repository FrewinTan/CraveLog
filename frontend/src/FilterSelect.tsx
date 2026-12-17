import { useEffect, useId, useRef, useState } from 'react';
import { Check, ChevronDown } from 'lucide-react';

export default function FilterSelect({
  label: fieldLabel,
  ariaLabel,
  value,
  options,
  onChange,
}: {
  label: string;
  ariaLabel?: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  const id = useId();
  const container = useRef<HTMLDivElement>(null);
  const typing = useRef({ text: '', time: 0 });
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const choices = options.map((option) => option.value);
  const label = (choice: string) =>
    options.find((option) => option.value === choice)?.label ?? choice;
  function show() {
    setActive(Math.max(0, choices.indexOf(value)));
    setOpen(true);
  }
  function select(index: number) {
    if (choices[index] === undefined) return;
    onChange(choices[index]);
    setOpen(false);
  }
  useEffect(() => {
    if (!open) return;
    function outside(event: PointerEvent) {
      if (!container.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  useEffect(() => {
    if (open)
      container.current
        ?.querySelector('[data-active=true]')
        ?.scrollIntoView({ block: 'nearest' });
  }, [active, open]);
  return (
    <div
      ref={container}
      className={`filter-select${open ? ' filter-open' : ''}`}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null))
          setOpen(false);
      }}
    >
      <button
        type='button'
        className='filter-trigger'
        disabled={choices.length === 0}
        role='combobox'
        aria-label={ariaLabel ?? fieldLabel}
        aria-expanded={open}
        aria-haspopup='listbox'
        aria-controls={id}
        aria-activedescendant={
          open ? `${id}-${Math.min(active, choices.length - 1)}` : undefined
        }
        onClick={() => (open ? setOpen(false) : show())}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault();
            setOpen(false);
            return;
          }
          if (event.key === 'Tab') {
            setOpen(false);
            return;
          }
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            if (!open) show();
            else
              setActive(
                (index) =>
                  (index +
                    (event.key === 'ArrowDown' ? 1 : -1) +
                    choices.length) %
                  choices.length
              );
          } else if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            if (open) select(Math.min(active, choices.length - 1));
            else show();
          } else if (open && (event.key === 'Home' || event.key === 'End')) {
            event.preventDefault();
            setActive(event.key === 'Home' ? 0 : choices.length - 1);
          } else if (
            event.key.length === 1 &&
            !event.ctrlKey &&
            !event.metaKey &&
            !event.altKey
          ) {
            event.preventDefault();
            const text =
              (Date.now() - typing.current.time < 700
                ? typing.current.text
                : '') + event.key.toLocaleLowerCase();
            typing.current = { text, time: Date.now() };
            const index = choices.findIndex((choice) =>
              label(choice).toLocaleLowerCase().startsWith(text)
            );
            if (index >= 0) {
              setActive(index);
              setOpen(true);
            }
          }
        }}
      >
        <span>
          <small>{fieldLabel}</small>
          <span>{label(value)}</span>
        </span>
        <ChevronDown size={15} aria-hidden='true' />
      </button>
      {open && (
        <ul
          className='filter-options'
          id={id}
          role='listbox'
          aria-label={fieldLabel}
        >
          {choices.map((choice, index) => (
            <li
              key={choice}
              id={`${id}-${index}`}
              role='option'
              aria-selected={value === choice}
              data-active={active === index}
              onMouseDown={(event) => event.preventDefault()}
              onPointerMove={() => setActive(index)}
              onClick={() => select(index)}
            >
              <span>{label(choice)}</span>
              {value === choice && <Check size={14} aria-hidden='true' />}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
