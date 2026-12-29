/** Writes the licences of the packages that can be in the built page. The list comes from the lock and not from the bundle: a package can hold
 *  others already packed inside, as jszip does, and the bundle does not know. The optional ones are programs of a system, never in the page. */
import { readdirSync, readFileSync, writeFileSync } from "node:fs";

const HERE = new URL("./", import.meta.url);
const PAGE = new URL("../workbench/web/licenses.md", HERE);
const LEGAL = /^(licen[sc]e|copying|notice|third[-_]party)/i;
/** The programs that pdf.js packs in its worker. Its fonts and tables have licences too, and are not in the page. */
const INSIDE = { "pdfjs-dist": ["JBIG2", "OPENJPEG", "PDFJS_JBIG2", "PDFJS_OPENJPEG", "PDFJS_QCMS", "QCMS"].map((name) => `wasm/LICENSE_${name}`) };

/** Every legal text of a package. Without a file, the section of its README. */
function legalTexts(name, folder) {
  const files = [...readdirSync(folder).filter((file) => LEGAL.test(file)).sort(), ...INSIDE[name] ?? []];
  if (files.length) return files.map((file) => readFileSync(new URL(file, folder), "utf8").trim());
  const section = readFileSync(new URL("README.md", folder), "utf8").split(/^## Licen[sc]e$/m)[1];
  if (!section) throw new Error(`No licence in ${folder.pathname}`);
  return [section.trim()];
}

const { packages } = JSON.parse(readFileSync(new URL("package-lock.json", HERE), "utf8"));
const listed = new Map();
for (const [path, { version, license, dev, optional, devOptional }] of Object.entries(packages)) {
  if (!path || dev || optional || devOptional) continue;
  const name = path.split("node_modules/").pop();
  const title = `${name} - ${version}`;
  const texts = legalTexts(name, new URL(`${path}/`, HERE)).join("\n\n---\n\n");
  listed.set(title, `## ${title} (${license})\n\n${texts}\n`);
}
writeFileSync(PAGE, `# Licences of the packages the page of Banco depends on\n\n${[...listed.keys()].sort().map((key) => listed.get(key)).join("\n")}`);
