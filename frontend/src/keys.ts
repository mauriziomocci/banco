/** Shortcuts are written once, with the symbols of the Mac, and shown as the keyboard of the reader has them. */
export const MAC = /Mac|iPhone|iPad/.test(navigator.platform);

// PyCharm writes them in this order. Outside the Mac, Command is Ctrl.
const NAMES: [string, string][] = [["⌃", "Ctrl"], ["⌘", "Ctrl"], ["⌥", "Alt"], ["⇧", "Shift"]];

export function keys(symbols: string): string {
  if (MAC) return symbols;
  if (symbols === "⇧⇧") return "Shift Shift";
  const held = NAMES.filter(([symbol]) => symbols.includes(symbol)).map(([, name]) => name);
  const key = symbols.replace(/[⌃⌘⌥⇧]/g, "").replace("↩", "Enter");
  return [...new Set(held), key].join("+");
}
