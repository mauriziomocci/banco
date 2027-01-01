"""What a person sees and axe does not say: a text cut in the middle, a command out of the screen, a choice that does not stand out, a ring of the keyboard that fades."""

# A text may be cut only where it says so, with an ellipsis, or where its box scrolls.
# It may not come out of its own box, break a short word in the middle, squeeze its icon, or hide a command behind a scroll to the side.
# A box that scrolls must be tall enough to show a line of what is inside.
CUT = """() => {
  const out = [], pen = document.createElement('canvas').getContext('2d');
  const shown = (e) => e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) && !e.closest('.cm-editor, .xterm, .said, option, svg');
  const modal = document.querySelector('dialog[open]');
  for (const e of (modal ?? document).querySelectorAll('svg[viewBox]')) {
    const r = e.getBoundingClientRect(), v = e.viewBox.baseVal;
    if (r.height && v.width === v.height && r.width < 12 && e.checkVisibility({ checkVisibilityCSS: true })) out.push(`icon by ${(e.parentElement.textContent || e.parentElement.ariaLabel || '').slice(0, 30)} [squeezed]`);
  }
  for (const e of (modal ?? document).querySelectorAll('*')) {
    if (!shown(e)) continue;
    const style = getComputedStyle(e);
    if (e.matches('select')) {
      pen.font = style.font;
      const room = e.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight), text = e.selectedOptions[0]?.text ?? '';
      if (pen.measureText(text).width > room + 1 && (style.textOverflow !== 'ellipsis' || room < 60)) out.push(`${text} (${Math.round(room)} px)`);
      continue;
    }
    if (/auto|scroll/.test(style.overflowY) && e.clientHeight < 24 && e.scrollHeight > e.clientHeight + 1) out.push(`${e.className || e.tagName} [${e.clientHeight} px to scroll in]`);
    const texts = [...e.childNodes].filter((n) => n.nodeType === 3 && n.data.trim());
    if (!texts.length && !e.matches('button, a, input, textarea')) continue;
    const range = document.createRange();
    const r = texts.length ? (range.setStartBefore(texts[0]), range.setEndAfter(texts.at(-1)), range.getBoundingClientRect()) : e.getBoundingClientRect();
    if (!r.width) continue;
    const name = (texts.map((n) => n.data).join(' ').trim() || e.getAttribute('aria-label') || e.id || e.className).slice(0, 40);
    const own = e.getBoundingClientRect();
    if (texts.length && style.display !== 'inline' && style.overflowX === 'visible' && (r.right > own.right + 1 || r.left < own.left - 1)) { out.push(`${name} [out of its box]`); continue; }
    if (texts.length && name.length <= 20 && new Set([...range.getClientRects()].map((l) => Math.round(l.top))).size > name.split(/[\\s\\-\\/._]+/).length) { out.push(`${name} [broken word]`); continue; }
    let free = { x: false, y: false };
    for (let p = e; p; p = p.parentElement) {
      const s = getComputedStyle(p), b = p.getBoundingClientRect(), root = p === document.documentElement;
      const box = root ? { left: 0, top: 0, right: innerWidth, bottom: innerHeight } : { left: b.left, top: b.top, right: b.right, bottom: b.bottom };
      const x = root || s.overflowX !== 'visible', y = root || s.overflowY !== 'visible';
      if (x && !free.x && s.textOverflow === 'ellipsis' && r.right > box.right + 1 && box.right - r.left > 40) break;
      if (/auto|scroll/.test(s.overflowX) && p.scrollWidth > p.clientWidth + 1) { if (e.matches('button') && r.right > b.right + 1 && !p.matches('.file-tabs, .tabs')) { out.push(`${name} [behind a scroll]`); break; } free.x = true; }
      if (/auto|scroll/.test(s.overflowY) && p.scrollHeight > p.clientHeight + 1) free.y = true;
      if ((x && !free.x && (r.right > box.right + 1 || r.left < box.left - 1)) || (y && !free.y && (r.bottom > box.bottom + 2 || r.top < box.top - 2))) { out.push(`${name} [${p.className || p.tagName}]`); break; }
      if (s.position === 'fixed') break;
    }
  }
  return [...new Set(out)];
}"""

# Colours as they are painted, one over the other, and the contrast of two of them.
COLOURS = """
  const pen = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const px = (...all) => { pen.clearRect(0, 0, 1, 1); for (const x of all) { pen.fillStyle = x; pen.fillRect(0, 0, 1, 1); } return [...pen.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const light = (v) => { const [r, g, b] = v.map((x) => { x /= 255; return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const contrast = (one, other) => { const [a, b] = [light(one), light(other)]; return (Math.max(a, b) + .05) / (Math.min(a, b) + .05); };
  const under = (e) => { const all = []; for (let n = e; n; n = n.parentElement) all.unshift(getComputedStyle(n).backgroundColor); return all; };
"""

# What is chosen or pressed has a mark of its own, that is read against its own ground: 3 to 1.
FAINT = """() => {""" + COLOURS + """  return [...document.querySelectorAll('[aria-current], [aria-pressed="true"], [aria-selected="true"]')].filter((e) => e.checkVisibility() && !e.closest('.cm-editor, .path')).flatMap((control) => {
    const e = control.closest('.tab, .shell-tabs > div') ?? control; // The line of a tab goes from its name to its cross.
    const s = getComputedStyle(e), grounds = under(e), marks = [s.boxShadow.match(/^(rgb[^)]*\\)|color[^)]*\\)|oklch[^)]*\\))/)?.[1], ...['Top', 'Left', 'Bottom'].filter((side) => parseFloat(s[`border${side}Width`])).map((side) => s[`border${side}Color`])].filter(Boolean);
    const best = Math.max(0, ...marks.map((m) => contrast(px(...grounds), px(...grounds, m))));
    return best >= 3 ? [] : [`${(e.getAttribute('aria-label') || e.textContent).trim().slice(0, 30)} ${best.toFixed(2)}`];
  });
}"""

# The parts of a dialog, one under the other, are at least 8 pixels apart.
TIGHT = """() => {
  const parts = [...document.querySelectorAll('dialog[open] > *')].filter((e) => e.checkVisibility()).map((e) => [e, e.getBoundingClientRect()]).filter(([, r]) => r.width > 1);
  return parts.slice(1).flatMap(([e, r], i) => r.top - parts[i][1].bottom < 8 ? [`${parts[i][0].tagName} ${e.tagName}.${e.className} ${Math.round(r.top - parts[i][1].bottom)}`] : []);
}"""

# The button that undoes a change is whole, and on no line of code.
UNDO = """() => [...document.querySelectorAll('.editor .revert')].filter((e) => e.checkVisibility()).flatMap((e) => {
  const r = e.getBoundingClientRect(), y = r.top + r.height / 2, seen = (x) => document.elementFromPoint(x, y) === e;
  const hides = [...document.querySelectorAll('.editor .cm-line')].filter((line) => { const l = line.getBoundingClientRect(); return l.height && l.top < r.bottom - 1 && l.bottom > r.top + 1; });
  return [...seen(r.left + 3) && seen(r.right - 3) ? [] : ['cut'], ...hides.map((line) => `on ${line.textContent.slice(0, 20)}`)];
})"""

# A warning is read next to its commands, not under them.
COVERED = """() => [...document.querySelectorAll('.notice > .grow')].filter((e) => e.checkVisibility()).flatMap((e) => {
  const range = document.createRange(); range.selectNodeContents(e);
  const seen = (x, y) => e.contains(document.elementFromPoint(x, y));
  const lines = [...range.getClientRects()].filter((line) => line.width > 4);
  return lines.some((line) => [line.left + 2, line.left + line.width / 2, line.right - 2].some((x) => !seen(x, line.top + line.height / 2))) ? [e.textContent.slice(0, 40)] : []; })"""

# What asks for a yes hides nothing: no text of it is cut or scrolls in a box of its own, and the button that grants it comes after the last line. Only the one that refuses may stay at hand.
HIDDEN = """(card) => {
  const boxes = [card, ...card.querySelectorAll('*')].filter((e) => !e.matches('input') && getComputedStyle(e).overflow !== 'visible');
  const out = boxes.filter((e) => e.scrollHeight > e.clientHeight + 1 || e.scrollWidth > e.clientWidth + 1).map((e) => `${e.tagName} shows ${e.clientWidth}x${e.clientHeight} of ${e.scrollWidth}x${e.scrollHeight}`);
  const text = document.createRange(); text.setStart(card, 0); text.setEndBefore(card.querySelector(':scope > .row'));
  const grants = [...card.querySelectorAll('button')].filter((button) => !button.closest('.at-hand'));
  if (!grants.length || grants.some((button) => text.getBoundingClientRect().bottom > button.getBoundingClientRect().top)) out.push('the button comes before the last line');
  return out;
}"""

# The ring of the keyboard, on the ground it is drawn on: inside its control, or around it. What fades the control fades it too. Without a ring, 1.
RING_CONTRAST = """(e) => {""" + COLOURS + """
  const { outlineStyle, outlineColor, outlineOffset } = getComputedStyle(e);
  if (e !== document.activeElement || outlineStyle === 'none') return 1;
  let left = 1; for (let n = e; n; n = n.parentElement) left *= getComputedStyle(n).opacity;
  const ground = under(parseFloat(outlineOffset) < 0 ? e : e.parentElement), back = px(...ground);
  return Math.round(contrast(back, px(...ground, outlineColor).map((v, at) => v * left + back[at] * (1 - left))) * 100) / 100;
}"""

# How much is left of a colour of a control, whether it is the colour that fades or all of it.
LEFT = """(e, what) => { const { opacity, [what ?? 'color']: colour } = getComputedStyle(e); return Math.round(opacity * (colour.match(/[\\d.]+/g)[3] ?? 1) * 100) / 100; }"""
