// Downloads of an explorer answer (DEC-94): the rows as CSV and the evidence envelope as JSON.
// Both are built in the browser from the response the page already has, so a download holds
// nothing the API did not return. The helpers here are pure, apart from `saveFile`, and import
// nothing, so `tests/test_console_download.py` runs them with Node as they are.

/** A byte order mark, so spreadsheet programs read the CSV as UTF-8 (accents intact). */
export const BOM = "\ufeff";

/** A plain decimal number written as text, such as `-12.5` or `1e-7`: safe to leave as it is. */
const PLAIN_NUMBER = /^-?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;

/**
 * A text cell made safe from CSV formula injection: a spreadsheet would run a cell starting
 * with `=`, `+`, `-`, `@`, a tab, a carriage return or a line feed as a formula, so such a cell gets a
 * leading single quote. A plain negative number (`-3.5`) is a number, not a formula, and stays.
 */
export function neutralizeFormula(text: string): string {
  if (/^[=+\-@\t\r\n]/.test(text) && !PLAIN_NUMBER.test(text)) return `'${text}`;
  return text;
}

/** One CSV field (RFC 4180): quoted when it holds a comma, a quote, CR or LF; quotes doubled. */
export function csvField(text: string): string {
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/**
 * A value as a CSV cell. Numbers and booleans are written as they are (a negative number
 * keeps its sign); null is empty; objects are JSON; every text goes through
 * `neutralizeFormula`.
 */
export function csvCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : csvField(neutralizeFormula(String(value)));
  if (typeof value === "bigint") return String(value);
  if (typeof value === "boolean") return value ? "true" : "false";
  const text = typeof value === "object" ? JSON.stringify(value) : String(value);
  return csvField(neutralizeFormula(text));
}

export interface CsvColumn {
  /** The key of the value in each row. */
  name: string;
  /** The header shown for the column. */
  label: string;
}

/** The rows as a CSV document: a BOM, a header row, then one line per row, CRLF-terminated. */
export function toCsv(columns: CsvColumn[], rows: Record<string, unknown>[]): string {
  const lines = [columns.map((c) => csvField(neutralizeFormula(c.label))).join(",")];
  for (const row of rows) lines.push(columns.map((c) => csvCell(row[c.name])).join(","));
  return `${BOM}${lines.join("\r\n")}\r\n`;
}

/** A file name part: letters, digits, `.`, `_` and `-` only, without leading dots, at most 60. */
export function safeNamePart(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9._-]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^[-.]+|[-.]+$/g, "")
    .slice(0, 60)
    .replace(/[-.]+$/g, "");
}

/**
 * The download's file name: `cosmos-<metrics>-<query id>[-<suffix>].<extension>`, each part
 * sanitized, and parts that end up empty left out.
 */
export function downloadName(
  metrics: string[],
  queryId: string | null | undefined,
  extension: "csv" | "json",
  suffix?: string,
): string {
  const parts = ["cosmos", safeNamePart(metrics.join("+")), safeNamePart(queryId ?? ""), suffix ? safeNamePart(suffix) : ""];
  return `${parts.filter(Boolean).join("-")}.${extension}`;
}

/** The evidence envelope as a pretty-printed JSON document. */
export function evidenceJson(evidence: unknown): string {
  return `${JSON.stringify(evidence, null, 2)}\n`;
}

/** Saves `content` as a file through a temporary object URL, revoked right after. Browser only. */
export function saveFile(content: string, name: string, type: string): void {
  const url = URL.createObjectURL(new Blob([content], { type }));
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    // Revoke after the click has been handled, so the download has started.
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}
