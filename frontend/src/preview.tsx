import { t } from "./i18n";
import { useEffect, useRef, useState } from "react";

/** How a file can be looked at: "media" has only a preview, "text" has code and preview. */
export function previewKind(path: string): "media" | "text" | null {
  if (/\.(pdf|png|jpe?g|gif|webp|ico|docx)$/i.test(path)) return "media";
  return /\.(md|markdown|mmd|mermaid|svg|csv|tsv)$/i.test(path) ? "text" : null;
}

export const mediaUrl = (taskId: number, path: string) => `/api/tasks/${taskId}/media/?path=${encodeURIComponent(path)}`;

let drawn = 0;
async function drawDiagram(source: string, dark: boolean): Promise<string> {
  const { default: mermaid } = await import("mermaid");
  mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "default", fontFamily: "Inter Tight Variable, sans-serif" });
  const id = `diagram-${++drawn}`;
  try {
    // A picture without a name is skipped by who listens to the page.
    return (await mermaid.render(id, source)).svg.replace("<svg ", (tag) => `${tag}aria-label="${t("Diagram")}" `);
  } finally {
    document.getElementById(`d${id}`)?.remove();
  }
}

const resolve = (from: string, link: string) => {
  const parts = link.startsWith("/") ? [] : from.split("/").slice(0, -1);
  for (const part of link.split("/")) {
    if (part === "..") parts.pop();
    else if (part && part !== ".") parts.push(part);
  }
  return parts.join("/");
};

/** Sanitized HTML with local images, project links and diagrams in place. */
function Page({ html, taskId, path, dark, onOpen }: { html: string; taskId: number; path: string; dark: boolean; onOpen: (path: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    void import("dompurify").then(async ({ default: purify }) => {
      const page = document.createElement("div");
      page.innerHTML = purify.sanitize(html, { FORBID_TAGS: ["style", "form", "input", "iframe"], FORBID_ATTR: ["style"] });
      page.querySelectorAll("img").forEach((image) => {
        const source = image.getAttribute("src") ?? "";
        if (!image.hasAttribute("alt")) image.alt = source.startsWith("data:") ? "" : source.split("/").pop()!;
        if (source && !/^(data:|https?:)/.test(source)) image.src = mediaUrl(taskId, resolve(path, decodeURI(source)));
      });
      page.querySelectorAll("a").forEach((link) => { if (/^https?:/.test(link.getAttribute("href") ?? "")) { link.target = "_blank"; link.rel = "noreferrer"; } });
      for (const code of page.querySelectorAll("code.language-mermaid")) {
        const figure = document.createElement("figure");
        figure.dataset.source = code.textContent ?? "";
        try { figure.innerHTML = await drawDiagram(code.textContent ?? "", dark); } catch (error) { figure.className = "warn"; figure.textContent = t("Invalid diagram: {0}", (error as Error).message); }
        code.parentElement!.replaceWith(figure);
      }
      if (live && box.current) box.current.replaceChildren(...page.childNodes);
    });
    return () => { live = false; };
  }, [html, taskId, path, dark]);
  return <div className="page" ref={box} onClick={(event) => {
    const href = (event.target as HTMLElement).closest("a")?.getAttribute("href") ?? "";
    if (!href || /^https?:/.test(href)) return;
    event.preventDefault();
    if (href.startsWith("#")) box.current?.querySelector(`[id="${CSS.escape(href.slice(1))}"]`)?.scrollIntoView();
    else if (!/^[a-z]+:/i.test(href)) onOpen(resolve(path, href.split("#")[0]));
  }} />;
}

export function Diagram({ source, dark }: { source: string; dark: boolean }) {
  const [svg, setSvg] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => void drawDiagram(source, dark).then((text) => { if (live) { setSvg(text); setError(""); } }, (reason: Error) => { if (live) setError(reason.message); }), 250);
    return () => { live = false; clearTimeout(timer); };
  }, [source, dark]);
  // Mermaid sanitizes its own output in strict mode.
  return <>{error && <pre className="bad">{error}</pre>}<div className="page"><figure data-source={source} dangerouslySetInnerHTML={{ __html: svg }} /></div></>;
}

function Pdf({ url }: { url: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [state, setState] = useState(t("Opening the PDF…"));
  useEffect(() => {
    let live = true;
    let stop = () => {};
    void (async () => {
      const [pdf, worker] = await Promise.all([import("pdfjs-dist"), import("pdfjs-dist/build/pdf.worker.min.mjs?url")]);
      pdf.GlobalWorkerOptions.workerSrc = worker.default;
      const task = pdf.getDocument({ url, useWasm: false });
      stop = () => void task.destroy();
      const book = await task.promise;
      if (!live) return;
      setState(book.numPages === 1 ? t("1 page") : t("{0} pages", book.numPages));
      const width = Math.min(box.current!.clientWidth - 24, 900);
      const draw = async (canvas: HTMLCanvasElement, number: number) => {
        const page = await book.getPage(number);
        const viewport = page.getViewport({ scale: (width / page.getViewport({ scale: 1 }).width) * devicePixelRatio });
        canvas.width = viewport.width;
        canvas.height = viewport.height;
        canvas.style.aspectRatio = `${viewport.width} / ${viewport.height}`;
        await page.render({ canvas, viewport }).promise;
      };
      // Pages are drawn when they come close to the view: long manuals stay light.
      const observer = new IntersectionObserver((entries) => entries.forEach((entry) => {
        if (entry.isIntersecting) { observer.unobserve(entry.target); void draw(entry.target as HTMLCanvasElement, Number((entry.target as HTMLElement).dataset.page)); }
      }), { root: box.current, rootMargin: "800px" });
      const first = (await book.getPage(1)).getViewport({ scale: 1 });
      for (let number = 1; number <= book.numPages; number++) {
        const canvas = document.createElement("canvas");
        canvas.dataset.page = String(number);
        canvas.style.width = `${width}px`;
        canvas.style.aspectRatio = `${first.width} / ${first.height}`;
        box.current!.append(canvas);
        observer.observe(canvas);
      }
      const old = stop;
      stop = () => { observer.disconnect(); old(); };
    })().catch((error: Error) => { if (live) setState(t("Cannot open the PDF: {0}", error.message)); });
    return () => { live = false; stop(); box.current?.replaceChildren(); };
  }, [url]);
  return <><p className="muted info">{state}</p><div className="pdf" ref={box} /></>;
}

function Word({ url, ...rest }: { url: string; taskId: number; path: string; dark: boolean; onOpen: (path: string) => void }) {
  const [html, setHtml] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    void (async () => {
      const [mammoth, file] = await Promise.all([import("mammoth"), fetch(url)]);
      setHtml((await mammoth.convertToHtml({ arrayBuffer: await file.arrayBuffer() })).value);
    })().catch((reason: Error) => setError(reason.message));
  }, [url]);
  return error ? <pre className="bad">{error}</pre> : <Page html={html} {...rest} />;
}

function Csv({ text, tabs }: { text: string; tabs: boolean }) {
  const rows: string[][] = [[""]];
  const separator = tabs ? "\t" : (text.split("\n")[0].match(/;/g)?.length ?? 0) > (text.split("\n")[0].match(/,/g)?.length ?? 0) ? ";" : ",";
  let quoted = false;
  for (let i = 0; i < text.length && rows.length <= 500; i++) {
    const char = text[i];
    const row = rows[rows.length - 1];
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') { row[row.length - 1] += '"'; i++; } else if (char === '"') quoted = false; else row[row.length - 1] += char;
    } else if (char === '"') quoted = true;
    else if (char === separator) row.push("");
    else if (char === "\n") rows.push([""]);
    else if (char !== "\r") row[row.length - 1] += char;
  }
  const [head, ...body] = rows.filter((row) => row.length > 1 || row[0]);
  if (!head) return <p className="empty">{t("Empty file")}</p>;
  return <div className="page"><table><thead><tr>{head.map((cell, i) => <th key={i}>{cell}</th>)}</tr></thead><tbody>{body.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody></table>
    {rows.length > 500 && <p className="muted">{t("First 500 lines")}</p>}</div>;
}

export function Markdown({ text, ...rest }: { text: string; taskId: number; path: string; dark: boolean; onOpen: (path: string) => void }) {
  const [html, setHtml] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => void import("marked").then(({ marked }) => setHtml(marked.parse(text, { gfm: true, async: false }))), 200);
    return () => clearTimeout(timer);
  }, [text]);
  return <Page html={html} {...rest} />;
}

/** Print only the preview: from there the browser saves a PDF. */
async function print(source: HTMLElement, title: string) {
  const sheet = document.createElement("div");
  sheet.id = "print";
  sheet.append(...[...source.querySelectorAll(".page")].map((page) => page.cloneNode(true)));
  // On paper diagrams use the light theme, whatever the screen shows.
  for (const figure of sheet.querySelectorAll<HTMLElement>("figure[data-source]")) figure.innerHTML = await drawDiagram(figure.dataset.source!, false).catch(() => figure.innerHTML);
  document.body.append(sheet);
  const old = document.title;
  document.title = title;
  window.addEventListener("afterprint", () => { sheet.remove(); document.title = old; }, { once: true });
  window.print();
}

export function Preview({ taskId, path, text, version, dark, onOpen }: { taskId: number; path: string; text: string; version: string; dark: boolean; onOpen: (path: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const url = `${mediaUrl(taskId, path)}&v=${version}`;
  const common = { taskId, path, dark, onOpen };
  const name = path.split("/").pop()!;
  const isDiagram = /\.(mmd|mermaid)$/i.test(path);
  const saveSvg = () => {
    const svg = box.current?.querySelector("svg");
    if (!svg) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([svg.outerHTML], { type: "image/svg+xml" }));
    link.download = name.replace(/\.\w+$/, ".svg");
    link.click();
    URL.revokeObjectURL(link.href);
  };
  return (
    <div className="preview" ref={box}>
      {!/\.(pdf|svg|png|jpe?g|gif|webp|ico)$/i.test(path) && <div className="row preview-tools">{isDiagram && <button className="text" onClick={saveSvg}>{t("Download SVG")}</button>}<button className="text" onClick={() => void print(box.current!, name.replace(/\.\w+$/, ""))}>{t("Export PDF")}</button></div>}
      {/\.pdf$/i.test(path) ? <Pdf url={url} /> : /\.docx$/i.test(path) ? <Word url={url} {...common} /> : isDiagram ? <Diagram source={text} dark={dark} />
        : /\.(csv|tsv)$/i.test(path) ? <Csv text={text} tabs={/\.tsv$/i.test(path)} /> : previewKind(path) === "text" && !/\.svg$/i.test(path) ? <Markdown text={text} {...common} />
          : <div className="picture"><img src={url} alt={name} /></div>}
    </div>
  );
}
