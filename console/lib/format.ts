// Display formats of metrics (DEC-162). A metric may declare `format` in the model; results,
// evidence and the catalog carry it, and the console renders each value with it through
// Intl.NumberFormat. Formatting only changes how a number reads: the value the API returned
// is never rounded, converted or recomputed, and the CSV download keeps it as it came.
// Self-contained (no imports) so tests/test_metric_format_console.py runs it with Node.

/** `format` as the API states it (MetricFormat in spec.py): only the fields declared. */
export interface MetricFormat {
  type: "number" | "integer" | "percent" | "currency";
  /** ISO 4217 code; present for, and only for, `currency`. */
  currency?: string;
  /** Digits after the decimal point, 0 to 10. */
  decimals?: number;
}

/** The Intl.NumberFormat options for a format; `fallbackDigits` for a format without one. */
export function numberFormatOptions(
  format: MetricFormat | null | undefined,
  fallbackDigits = 2,
): Intl.NumberFormatOptions {
  const fixed = (digits: number) => ({ minimumFractionDigits: digits, maximumFractionDigits: digits });
  if (!format) return { maximumFractionDigits: fallbackDigits };
  switch (format.type) {
    case "integer":
      return { maximumFractionDigits: 0 };
    case "percent":
      return { style: "percent", ...(format.decimals === undefined ? { maximumFractionDigits: 1 } : fixed(format.decimals)) };
    case "currency":
      return {
        style: "currency",
        currency: format.currency ?? "USD",
        ...(format.decimals === undefined ? {} : fixed(format.decimals)),
      };
    default:
      return format.decimals === undefined ? { maximumFractionDigits: 2 } : fixed(format.decimals);
  }
}

/** A metric value as text in `locale`, with its declared format; "—" for null. */
export function formatMetricValue(
  value: number | null | undefined,
  format: MetricFormat | null | undefined,
  locale: string,
  fallbackDigits = 2,
): string {
  if (value === null || value === undefined) return "—";
  if (!Number.isFinite(value)) return String(value);
  try {
    return new Intl.NumberFormat(locale, numberFormatOptions(format, fallbackDigits)).format(value);
  } catch {
    // An unknown currency in an old browser: the number, never an error in the table.
    return new Intl.NumberFormat(locale, { maximumFractionDigits: fallbackDigits }).format(value);
  }
}

/** A short description of a format for the catalog, such as `currency BRL · 2 decimals`. */
export function describeFormat(format: MetricFormat | null | undefined): string {
  if (!format) return "";
  const parts: string[] = [format.type === "currency" && format.currency ? `currency ${format.currency}` : format.type];
  if (format.decimals !== undefined) parts.push(`${format.decimals} ${format.decimals === 1 ? "decimal" : "decimals"}`);
  return parts.join(" · ");
}
