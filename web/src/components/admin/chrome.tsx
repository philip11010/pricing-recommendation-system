"use client";

/**
 * The furniture of the administration pages: the sidebar and the stat cards.
 *
 * **Why a sidebar at all**, on a product whose every other screen is one
 * column. The five sections here are five different questions about the same
 * service, read in no particular order and returned to: which model is being
 * used, what has been advised, who has registered, how the models scored.
 * That is what a sidebar is for. The mentor-facing screens each answer one
 * question, which is why none of them has one.
 *
 * **It is navigation, not tabs.** The buttons move between sections of one
 * page, so they are a `nav` with `aria-current="page"` on the chosen one,
 * marked by weight and a fill as well as by colour. A tablist would promise
 * arrow-key behaviour that this does not implement.
 *
 * At 900px and below the sidebar becomes a row of the same buttons above the
 * content, which scrolls sideways inside itself rather than widening the
 * page.
 */

import type { ReactNode } from "react";

export interface AdminSection {
  id: string;
  label: string;
}

/** The five sections, in the order the sidebar lists them. */
export const ADMIN_SECTIONS: AdminSection[] = [
  { id: "overview", label: "Overview" },
  { id: "usage", label: "Model usage" },
  { id: "outputs", label: "Outputs" },
  { id: "users", label: "Users" },
  { id: "models", label: "Models" },
];

export function AdminNav({
  current,
  onSelect,
}: {
  current: string;
  onSelect: (id: string) => void;
}) {
  return (
    <nav aria-label="Administration sections" className="wide:w-56 wide:flex-none">
      {/* One list, two layouts. A row that scrolls inside itself on a phone,
          and a column beside the content from 900px up. */}
      <ul className="-mx-4 flex gap-1.5 overflow-x-auto px-4 pb-1 wide:mx-0 wide:flex-col wide:gap-1 wide:overflow-visible wide:px-0 wide:pb-0">
        {ADMIN_SECTIONS.map((section) => {
          const chosen = section.id === current;
          return (
            <li key={section.id} className="flex-none wide:w-full">
              <button
                type="button"
                onClick={() => onSelect(section.id)}
                aria-current={chosen ? "page" : undefined}
                className={`inline-flex min-h-[44px] w-full items-center whitespace-nowrap rounded-field px-3.5 py-2.5 text-left transition-colors duration-[180ms] ease-entrance ${
                  chosen
                    ? "bg-accent-100 font-bold text-accent-800"
                    : "font-medium text-ink-700 hover:bg-surface-sunk"
                }`}
              >
                {section.label}
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/**
 * Whether a value is words rather than a figure.
 *
 * "Not measured yet" and "Not yet" are sentences the endpoints return in
 * place of a number they do not have, and a sentence set at the size of a
 * headline figure is a sentence that runs out of its card. Read as: a string
 * with no digit in it is prose. Everything the page actually measures carries
 * one, including "0 ms" and "0%", so nothing numeric is caught by this.
 */
function isTextValue(value: ReactNode): value is string {
  return typeof value === "string" && !/\d/.test(value);
}

/**
 * One figure with its label above it and an optional note under it.
 *
 * The same anatomy as the mentor-facing statistic card, kept here rather than
 * reused because this one takes a string value and sits in a denser grid, and
 * because the two then have different problems to solve: this one is read
 * several across a row, where the figures only tell a story if they line up.
 *
 * Three things keep them lined up and inside the card.
 *
 * **The label reserves two lines in every card**, whether it needs them or
 * not, so "Mentors" and "Accepted as advised" push their figures down by the
 * same amount and the row of figures reads as a row. Two lines rather than
 * one because at the width these sit at, most of these labels are two lines.
 *
 * **The label wraps and never overflows.** `break-words` is the backstop for
 * a single word longer than the card, which is what "Recommendations" was at
 * six cards across.
 *
 * **A value that is words is set at body size.** See `isTextValue`.
 *
 * The card fills the height of its grid row, so a row of them is a row of
 * equal boxes rather than a ragged edge.
 */
export function StatCard({
  label,
  value,
  note,
}: {
  label: string;
  value: ReactNode;
  note?: ReactNode;
}) {
  const words = isTextValue(value);
  return (
    <div className="flex h-full min-w-0 flex-col rounded-card border border-line bg-surface p-4 mid:p-5">
      {/* 2.6em is two lines of this type: its own line height is 1.3. */}
      <p className="min-h-[2.6em] break-words text-overline uppercase text-ink-500">
        {label}
      </p>
      <p
        className={
          words
            ? "mt-1 break-words text-body font-semibold leading-snug text-ink-700"
            : "tabular mt-1 break-words text-[1.5rem] font-bold leading-tight"
        }
      >
        {value}
      </p>
      {note ? <p className="mt-1 break-words text-small text-ink-500">{note}</p> : null}
    </div>
  );
}

/**
 * The row the summary figures sit in.
 *
 * As many cards across as fit at a readable width, rather than a fixed six:
 * the content column here is about 900px wide at any desktop size, and six
 * tracks in it left each card too narrow for its own label. `auto-fit` wraps
 * them onto a second row instead, down to one card across on a phone, and the
 * cards in a row share a height.
 */
export function StatRow({ children }: { children: ReactNode }) {
  return (
    <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(190px,1fr))]">
      {children}
    </div>
  );
}

/** The grid the charts sit in: one column on a tablet, two on a wide screen. */
export function ChartGrid({ children }: { children: ReactNode }) {
  return <div className="grid gap-5 xl:grid-cols-2">{children}</div>;
}

/** A heading above a group of charts, so a section reads as sections. */
export function SectionHeading({ title, lead }: { title: string; lead?: ReactNode }) {
  return (
    <div>
      <h2 className="text-h2 font-display">{title}</h2>
      {lead ? <p className="mt-2 max-w-prose text-ink-700">{lead}</p> : null}
    </div>
  );
}
