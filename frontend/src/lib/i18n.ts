// The shared SeAT components provide Simplified Chinese as their source locale.
export function msg(text: string, ...values: unknown[]): string {
  return text.replace(/\{(\d+)\}/g, (placeholder, index: string) => {
    const position = Number(index);
    return position < values.length ? String(values[position] ?? "") : placeholder;
  });
}
