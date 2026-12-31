"""What the walkthroughs of the board share: a page on the project, its calls, and the measures of what is on screen."""
import os
import sys
from pathlib import Path

URL = os.environ.get('E2E_URL', 'http://localhost:8799/')
SAMPLE = Path(os.environ.get('E2E_SAMPLE', '/tmp/banco-e2e/ticketing-api'))
OUT = Path(os.environ.get('E2E_OUT', '/tmp/banco-e2e-out'))
AXE = os.environ.get('AXE', '')
failed = []


def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ') + name + (f' ({seen})' if seen != '' else ''), flush=True)
    if not ok: failed.append(name)


def done():
    if not AXE: print('axe was not run: set AXE to axe.min.js')
    print('failed:', failed)
    sys.exit(bool(failed))


CALL = """async ([path, method, body]) => {
  const { csrf } = await (await fetch('/api/auth/')).json();
  const headers = { 'Content-Type': 'application/json', 'X-CSRFToken': csrf };
  const said = await fetch('/api/' + path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const text = await said.text();
  if (!said.ok) throw new Error(path + ' ' + said.status + ' ' + text);
  return text ? JSON.parse(text) : null;
}"""
# Texts cut or out of their box, targets too small, and a page that moves sideways.
MEASURE = """(at) => {
  const bad = [], root = document.querySelector(at), least = matchMedia('(pointer: coarse)').matches ? 44 : 24;
  if (document.documentElement.scrollWidth > innerWidth) bad.push('the page scrolls sideways');
  for (const e of root.querySelectorAll('h2, h3, .card, button, select, dd, p')) {
    const hidden = getComputedStyle(e).overflowY === 'hidden' && e.scrollHeight > e.clientHeight + 1;
    if (e.checkVisibility() && !e.matches('.said') && (e.scrollWidth > e.clientWidth + 1 || hidden)) bad.push('cut: ' + e.textContent.slice(0, 40));
  }
  const pen = document.createElement('canvas').getContext('2d');
  for (const e of root.querySelectorAll('input[placeholder]')) {
    const { font, paddingLeft, paddingRight } = getComputedStyle(e);
    pen.font = font;
    if (e.checkVisibility() && pen.measureText(e.placeholder).width > e.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight)) bad.push('cut: ' + e.placeholder);
  }
  for (const e of root.querySelectorAll('button, input, select')) {
    const { width, height } = (e.matches('[type=checkbox]') && e.closest('label') || e).getBoundingClientRect(); // Its label is pressed too.
    if (e.checkVisibility() && Math.min(width, height) < least) bad.push('small: ' + (e.textContent || e.placeholder || e.getAttribute('aria-label')));
  }
  return bad;
}"""
RULES = """async (at) => {
  const { violations } = await axe.run(at, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa', 'best-practice'] });
  return violations.map((v) => v.id + ': ' + v.nodes[0].html.slice(0, 160));
}"""

# How well the ring of the keyboard is seen on a control: its contrast with what is under it, whatever fades it. Without a ring, 1.
RING_CONTRAST = """(e) => {
  const pen = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const px = (...all) => { pen.clearRect(0, 0, 1, 1); for (const one of all) { pen.fillStyle = one; pen.fillRect(0, 0, 1, 1); } return [...pen.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const under = []; let left = getComputedStyle(e).opacity;
  for (let n = e.parentElement; n; n = n.parentElement) { under.unshift(getComputedStyle(n).backgroundColor); left *= getComputedStyle(n).opacity; }
  const { outlineStyle, outlineColor } = getComputedStyle(e), back = px(...under), ring = px(outlineColor).map((v, at) => v * left + back[at] * (1 - left));
  if (outlineStyle === 'none' || e !== document.activeElement) return 1;
  const light = (all) => { const [r, g, b] = all.map((v) => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
  const [a, b] = [light(back), light(ring)];
  return Math.round((Math.max(a, b) + .05) / (Math.min(a, b) + .05) * 100) / 100;
}"""


def sound(page, name, root='.backlog'):
    """Nothing cut, small or sideways, and nothing that axe finds, as the page is now."""
    bad = page.evaluate(MEASURE, root)
    check(f'{name}: nothing cut, small or sideways', not bad, bad or '')
    if AXE:
        page.evaluate(Path(AXE).read_text())
        found = page.evaluate(RULES, root)
        check(f'{name}: axe', not found, found or '')


def start(pw):
    """A page signed in, in Italian, on the project; what goes wrong in its console; its calls; the key of the project."""
    page = pw.chromium.launch().new_page(viewport={'width': 1440, 'height': 900})
    page.context.add_cookies([{'name': 'banco_language', 'value': 'it', 'url': URL}])
    page.set_default_timeout(10000)
    noise = []
    page.on('console', lambda m: m.type == 'error' and noise.append(f"{m.text} {m.location.get('url', '')}"))
    page.on('pageerror', lambda e: noise.append(str(e)))
    call = lambda path, method='GET', body=None: page.evaluate(CALL, [path, method, body])
    page.goto(URL)
    page.fill('#username', 'dev')
    page.fill('#password', 'correct-horse-9')
    page.click('text=Entra')
    page.locator('.welcome button').first.wait_for()
    noise.clear()
    project = call('projects/', 'POST', {'path': str(SAMPLE)})['id']
    page.reload()
    return page, noise, call, project
