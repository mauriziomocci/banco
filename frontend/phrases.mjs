/** Fails the build when a phrase for people is outside t(), or a translation loses a value of its phrase. */
import { readdirSync, readFileSync } from "node:fs";
import { parseSync } from "vite";

const SOURCE = new URL("./src/", import.meta.url);
const SHOWN = new Set(["title", "aria-label", "placeholder", "alt", "label", "text", "hint", "closing"]);
const HIDDEN = new Set(["className", "class", "style", "id", "href", "src", "key", "d", "viewBox", "transform"]);
const PROSE = /(?:[A-Za-zÀ-ÿ]{2,}[,;:.!?]?|\d|\{\}) +\(?[a-zà-ÿ]/;
const WORD = /[A-Za-zÀ-ÿ]{2,}/;
// Names, commands and code: the same in every language.
const NEUTRAL = new Set([
  "Banco", "Git", "git", "stash", "NULL", "Pull", "Push", "Log", "ms", "YAML", "ticketing-api:dev", "{} {} {} {} {} ({} ms) {}",
  "UPDATE {} SET {} = {} WHERE {};", "Content-Type: application/json", "manage.py runserver --noreload 0.0.0.0:8000",
  "docker compose -p banco-{} -f {} exec {} sh", "docker exec -it banco-{} sh", "git checkout --theirs -- {} && git add -- {}", "(prefers-color-scheme: dark)", "revert hidden", "not fully merged",
  ".menu button:not(:disabled)", ".under dialog[open]", ".side dialog[open]", "input, textarea, select", "Inter Tight Variable, sans-serif",
]);
const problems = [];

function phrases(file) {
  const code = readFileSync(new URL(file, SOURCE), "utf8");
  const report = (node, text) => {
    const found = text.replace(/\s+/g, " ").trim();
    if (!NEUTRAL.has(found)) problems.push(`src/${file}:${code.slice(0, node.start).split("\n").length} ${JSON.stringify(found.slice(0, 90))}`);
  };
  const visit = (node, shown) => {
    if (Array.isArray(node)) return node.forEach((child) => visit(child, shown));
    if (!node || typeof node.type !== "string") return;
    if (node.type === "ImportDeclaration" || node.type.startsWith("TS")) return;
    if (node.type === "CallExpression" && node.callee.name === "t") return node.arguments.slice(1).forEach((value) => visit(value, true));
    if (node.type === "JSXText") { if (WORD.test(node.value)) report(node, node.value); return; }
    if (node.type === "JSXAttribute") { if (!HIDDEN.has(node.name.name)) visit(node.value, SHOWN.has(node.name.name) || node.name.name === "action"); return; }
    if (node.type === "JSXElement" || node.type === "JSXFragment") {
      visit(node.openingElement, false);
      return node.children.forEach((child) => visit(child, true));
    }
    if (node.type === "Property") { if (node.key.type === "Identifier" && HIDDEN.has(node.key.name)) return; return visit(node.value, SHOWN.has(node.key.name)); }
    if (node.type === "Literal" && typeof node.value === "string" && (shown ? WORD : PROSE).test(node.value)) report(node, node.value);
    if (node.type === "BinaryExpression" && node.operator !== "+") return; // a comparison is not shown
    if (node.type === "TemplateLiteral") {
      const text = node.quasis.map((part) => part.value.cooked).join("{}");
      if ((shown ? WORD : PROSE).test(text)) report(node, text);
      return visit(node.expressions, false);
    }
    const inside = shown && ["ConditionalExpression", "LogicalExpression", "JSXExpressionContainer", "BinaryExpression", "ParenthesizedExpression"].includes(node.type);
    for (const [name, child] of Object.entries(node)) if (child && typeof child === "object" && name !== "test") visit(child, inside);
    if (node.test) visit(node.test, false);
  };
  visit(parseSync(file, code).program, false);
}

for (const file of readdirSync(SOURCE)) if (/\.tsx?$/.test(file)) phrases(file);

const values = (text) => [...text.matchAll(/\{\d\}/g)].map(String).sort().join();
for (const name of ["it", "fr", "es", "de"]) {
  const { default: catalogue } = await import(new URL(`./src/languages/${name}.ts`, import.meta.url));
  for (const [phrase, text] of Object.entries(catalogue)) {
    if (values(phrase) !== values(text) || !text.trim()) problems.push(`${name}: ${JSON.stringify(phrase)} -> ${JSON.stringify(text)}`);
  }
}

if (problems.length) { console.error(problems.join("\n")); process.exit(1); }
