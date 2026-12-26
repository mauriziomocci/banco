// Refactoring for JavaScript and TypeScript with the compiler's own language service.
// Reads a request on stdin and answers with edits on stdout. It never writes files.
const fs = require("node:fs");
const path = require("node:path");

const request = JSON.parse(fs.readFileSync(0, "utf8"));
const ts = require(request.typescript);
const { root, files, action } = request;
const absolute = (name) => path.join(root, name);
const text = (name) => (fs.readFileSync(name, "utf8")).replace(/\r\n/g, "\n");
const target = absolute(request.path);

function options() {
  const found = ts.findConfigFile(path.dirname(target), ts.sys.fileExists);
  let compiler = {};
  if (found && found.startsWith(root)) {
    const raw = ts.readConfigFile(found, ts.sys.readFile).config ?? {};
    compiler = ts.parseJsonConfigFileContent(raw, { ...ts.sys, readDirectory: () => [] }, path.dirname(found)).options;
  }
  return { ...compiler, allowJs: true, noEmit: true, skipLibCheck: true, jsx: compiler.jsx ?? ts.JsxEmit.Preserve,
    module: compiler.module ?? ts.ModuleKind.ESNext, moduleResolution: compiler.moduleResolution ?? ts.ModuleResolutionKind.Bundler, target: compiler.target ?? ts.ScriptTarget.ESNext };
}
const settings = options();
const names = files.map(absolute);
const host = {
  getCompilationSettings: () => settings,
  getScriptFileNames: () => names,
  getScriptVersion: () => "1",
  getScriptSnapshot: (name) => fs.existsSync(name) ? ts.ScriptSnapshot.fromString(text(name)) : undefined,
  getCurrentDirectory: () => root,
  getDefaultLibFileName: (value) => ts.getDefaultLibFilePath(value),
  fileExists: ts.sys.fileExists, readFile: ts.sys.readFile, readDirectory: ts.sys.readDirectory,
  directoryExists: ts.sys.directoryExists, getDirectories: ts.sys.getDirectories, realpath: ts.sys.realpath,
};
const service = ts.createLanguageService(host);
const format = { ...ts.getDefaultFormatCodeSettings("\n"), indentSize: 2, tabSize: 2 };
const preferences = { allowRenameOfImportPath: false, quotePreference: "auto", allowTextChangesInNewFiles: true };
const relative = (name) => path.relative(root, name).split(path.sep).join("/");
const inside = (name) => { const rel = relative(name); return !rel.startsWith("..") && !rel.split("/").includes("node_modules"); };
const answer = (value) => { process.stdout.write(JSON.stringify(value)); };
const refuse = (message) => { answer({ error: message }); process.exit(0); };

const edits = (changes) => changes.filter((change) => inside(change.fileName)).flatMap((change) => change.textChanges.map((item) => ({
  path: relative(change.fileName), start: item.span.start, end: item.span.start + item.span.length, text: item.newText, create: change.isNewFile === true,
})));

function applicable(kinds, range, outermost) {
  for (const refactor of service.getApplicableRefactors(target, range, preferences, "invoked", undefined, true)) {
    // The last scope offered is the widest: a function of the module, not one nested in place.
    const list = outermost ? [...refactor.actions].reverse() : refactor.actions;
    const found = list.find((item) => !item.notApplicableReason && kinds.some((kind) => item.kind?.startsWith(kind) || item.name.startsWith(kind)));
    if (found) return [refactor.name, found.name];
  }
  return null;
}

function run(kinds, range, missing, interactive) {
  const found = applicable(kinds, range, kinds[0] === "refactor.extract.function");
  if (!found) refuse(missing);
  const result = service.getEditsForRefactor(target, format, range, found[0], found[1], preferences, interactive);
  if (!result || result.notApplicableReason) refuse(result?.notApplicableReason ?? missing);
  return result;
}

/** The compiler invents a name for what it extracts: put the user's one in its place. */
function named(result) {
  const list = edits(result.edits);
  if (result.renameLocation === undefined || !request.name) return list;
  let content = text(target);
  for (const item of list.filter((edit) => edit.path === request.path).sort((a, b) => b.start - a.start)) content = content.slice(0, item.start) + item.text + content.slice(item.end);
  const invented = /^[\w$]+/.exec(content.slice(result.renameLocation))?.[0];
  if (!invented) return list;
  const pattern = new RegExp(`(?<![\\w$])${invented.replace(/\$/g, "\\$")}(?![\\w$])`, "g");
  return list.map((item) => ({ ...item, text: item.text.replace(pattern, () => request.name) }));
}

const range = { pos: request.start, end: request.end };
const actions = {
  rename() {
    const info = service.getRenameInfo(target, request.start, preferences);
    if (!info.canRename) refuse("Questo nome non si può cambiare: viene da una libreria o non è un simbolo.");
    const found = service.findRenameLocations(target, request.start, false, false, { ...preferences, providePrefixAndSuffixTextForRename: true }) ?? [];
    return { old: info.displayName, edits: found.filter((item) => inside(item.fileName)).map((item) => ({
      path: relative(item.fileName), start: item.textSpan.start, end: item.textSpan.start + item.textSpan.length, text: `${item.prefixText ?? ""}${request.name}${item.suffixText ?? ""}`, create: false })) };
  },
  usages() {
    const found = service.getReferencesAtPosition(target, request.start) ?? [];
    return { usages: found.filter((item) => inside(item.fileName)).map((item) => ({ path: relative(item.fileName), start: item.textSpan.start })) };
  },
  extract_variable: () => ({ edits: named(run(["refactor.extract.constant"], range, "Seleziona un'espressione intera.")) }),
  extract_function: () => ({ edits: named(run(["refactor.extract.function"], range, "Seleziona istruzioni o espressioni intere.")) }),
  inline: () => ({ edits: edits(run(["refactor.inline"], { pos: request.start, end: request.start }, "Metti il cursore sul nome di una variabile locale con un solo valore.").edits) }),
  move() {
    const file = absolute(request.to);
    const source = service.getProgram().getSourceFile(target);
    const statement = source.statements.find((item) => item.getStart(source) <= request.start && request.start <= item.end);
    if (!statement) refuse("Metti il cursore su una funzione o una classe del modulo.");
    return { edits: edits(run(["refactor.move.file", "Move to file"], { pos: statement.getStart(source), end: statement.end }, "Si possono spostare solo dichiarazioni del modulo.", { targetFile: file }).edits) };
  },
  diagnostics() {
    const found = [...service.getSyntacticDiagnostics(target), ...service.getSemanticDiagnostics(target), ...service.getSuggestionDiagnostics(target).filter((item) => item.reportsUnnecessary)];
    const source = service.getProgram().getSourceFile(target);
    return { diagnostics: found.slice(0, 300).filter((item) => item.start !== undefined).map((item) => {
      const from = source.getLineAndCharacterOfPosition(item.start), to = source.getLineAndCharacterOfPosition(item.start + item.length);
      return { line: from.line + 1, column: from.character + 1, end_line: to.line + 1, end_column: to.character + 1, message: ts.flattenDiagnosticMessageText(item.messageText, "\n"), code: item.code, severity: item.category === ts.DiagnosticCategory.Error ? "error" : "warning", fix: null };
    }) };
  },
  imports: () => ({ edits: edits(service.organizeImports({ type: "file", fileName: target }, format, preferences)) }),
  move_file: () => ({ edits: edits(service.getEditsForFileRename(target, absolute(request.to), format, preferences)) }),
};
answer(actions[action]());
