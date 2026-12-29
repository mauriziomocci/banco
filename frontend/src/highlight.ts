import { yamlLanguage } from "@codemirror/lang-yaml";
import { HighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { tags as t } from "@lezer/highlight";

// The values are in style.css, one set for each theme: a kind of word keeps its colour in every language.
const words = HighlightStyle.define([
  { tag: [t.keyword, t.bool, t.null, t.atom, t.self, t.tagName, t.modifier, t.operatorKeyword], color: "var(--c-keyword)" },
  { tag: [t.string, t.special(t.string), t.regexp, t.character, t.attributeValue], color: "var(--c-string)" },
  { tag: [t.comment, t.docComment], color: "var(--c-comment)", fontStyle: "italic" },
  { tag: [t.number, t.unit, t.color], color: "var(--c-number)" },
  { tag: [t.function(t.definition(t.variableName)), t.function(t.definition(t.propertyName)), t.definition(t.className), t.typeName], color: "var(--c-name)" },
  { tag: [t.propertyName, t.attributeName], color: "var(--c-property)" },
  { tag: [t.meta, t.labelName, t.escape, t.special(t.brace)], color: "var(--c-meta)" },
  { tag: t.heading, color: "var(--c-property)", fontStyle: "italic", fontWeight: "600" },
  { tag: [t.link, t.url], color: "var(--c-name)", textDecoration: "underline" },
  { tag: t.monospace, class: "inline-code" },
  { tag: t.processingInstruction, color: "var(--c-keyword)" },
  { tag: t.emphasis, fontStyle: "italic" }, { tag: t.strong, fontWeight: "700" }, { tag: t.strikethrough, textDecoration: "line-through" },
  { tag: t.invalid, color: "var(--red)" },
]);
// In YAML the names lead, and the values are plain.
const names = HighlightStyle.define([{ tag: t.definition(t.propertyName), color: "var(--c-keyword)" }], { scope: yamlLanguage });

export const codeColours = [syntaxHighlighting(names), syntaxHighlighting(words)];
