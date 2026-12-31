/** Banco's own icon set: 16 px strokes, one path each. */
const PATHS = {
  files: "M2 4.5h4l1.5 1.5H14v7H2z",
  tag: "M2 2.500h5.500L14 9l-5 5-7-6.500zM5 5.500h.01",
  commit: "M8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM1.5 8h4M10.5 8h4",
  tasks: "M2 4l1.2 1.2L5.5 3M2 8.500l1.200 1.200L5.500 7.500M2 13l1.200 1.200L5.500 12M8 4.500h6M8 8.800h6M8 13h6",
  branch: "M4.500 5.500v5M4.500 2.500a1.500 1.500 0 1 0 0 3 1.500 1.500 0 0 0 0-3zM4.500 10.500a1.500 1.500 0 1 0 0 3 1.500 1.500 0 0 0 0-3zM11.500 2.500a1.500 1.500 0 1 0 0 3 1.500 1.500 0 0 0 0-3zM11.500 5.500c0 3-7 1.500-7 5",
  search: "M7 2.500a4.500 4.500 0 1 0 0 9 4.500 4.500 0 0 0 0-9zM10.300 10.300L14 14",
  endpoints: "M8 1.500a6.500 6.500 0 1 0 0 13 6.500 6.500 0 0 0 0-13zM1.500 8h13M8 1.500c-4 4-4 9 0 13 4-4 4-9 0-13z",
  agent: "M2 3h12v8.500H8L4.500 14v-2.500H2zM5 7.200h.01M8 7.200h.01M11 7.200h.01",
  team: "M5.500 3a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM1.500 13c0-2.500 1.700-4 4-4s4 1.500 4 4M11 4a1.700 1.700 0 1 1 0 3.400M11.500 9.200c1.800.200 3 1.600 3 3.800",
  terminal: "M1.500 3h13v10h-13zM4 6l2 2-2 2M8 10h3.500",
  checks: "M8 1.500l5.500 2v4c0 3.500-2.300 5.700-5.500 7-3.200-1.300-5.500-3.500-5.500-7v-4zM5.500 8l1.800 1.800L10.700 6",
  database: "M8 2c3.300 0 5.500.900 5.500 2S11.300 6 8 6 2.500 5.100 2.500 4 4.700 2 8 2zM2.500 4v8c0 1.100 2.200 2 5.500 2s5.500-.900 5.500-2V4M2.500 8c0 1.100 2.200 2 5.500 2s5.500-.900 5.500-2",
  docker: "M2 5l6-3 6 3v6l-6 3-6-3zM2 5l6 3 6-3M8 8v6",
  kubernetes: "M8 1.500l5.500 2.700 1.200 5.800-3.700 4.500H5L1.300 10l1.200-5.800zM8 5.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5zM8 2v3.500M8 10.500V14M3 5l3 1.800M13 5l-3 1.800",
  bug: "M5 6.500a3 3 0 0 1 6 0v3a3 3 0 0 1-6 0zM5 8H2M14 8h-3M5.200 5.500L3 3.500M10.800 5.500L13 3.500M5.200 10.500L3 12.500M10.800 10.500L13 12.500",
  play: "M4.500 3l8 5-8 5z",
  stop: "M4 4h8v8H4z",
  pause: "M5 3.500v9M11 3.500v9",
  over: "M2 9c1-5 8-6 11-1.500M13.500 3.500v4.200H9.300M8 12.500h.01",
  into: "M8 2v7M5 6.500L8 9.500l3-3M8 13.500h.01",
  out: "M8 10V3M5 5.500L8 2.500l3 3M8 13.500h.01",
  resume: "M3 3v10M6 3l7.500 5L6 13z",
  plus: "M8 3v10M3 8h10",
  close: "M4 4l8 8M12 4l-8 8",
  backlog: "M2 2.500h3.200v11H2zM6.400 2.500h3.200v7H6.400zM10.800 2.500H14v9h-3.200z",
  expand: "M9.5 2.500h4v4M13.500 2.500L9 7M6.500 13.500h-4v-4M2.500 13.500L7 9",
  chevron: "M6 4l4 4-4 4",
  copy: "M6 6h7.500v7.500H6zM10 6V2.500H2.500V10H6",
  check: "M3 8.500l3.200 3.200L13 5",
  gear: "M8 5.700a2.300 2.300 0 1 0 0 4.600 2.300 2.300 0 0 0 0-4.600zM8 1.500v2M8 12.500v2M1.500 8h2M12.500 8h2M3.400 3.400l1.400 1.400M11.200 11.200l1.400 1.400M12.600 3.400l-1.400 1.400M4.800 11.200l-1.400 1.400",
  target: "M8 3.500a4.500 4.500 0 1 0 0 9 4.500 4.500 0 0 0 0-9zM8 1v4M8 11v4M1 8h4M11 8h4",
  diff: "M2 3h5v10H2zM9 3h5v10H9zM11.500 5.500v5M9.500 8h0",
  undo: "M5.500 3L2.500 6l3 3M2.500 6h7a3.500 3.500 0 0 1 0 7H6",
  refresh: "M13 8a5 5 0 1 1-1.500-3.600M13 2.500v2.700h-2.700",
  more: "M7.5 3.5a.5.5 0 1 0 1 0 .5.5 0 1 0-1 0zM7.5 8a.5.5 0 1 0 1 0 .5.5 0 1 0-1 0zM7.5 12.5a.5.5 0 1 0 1 0 .5.5 0 1 0-1 0z",
  spec: "M4 2h6l3 3v9H4zM10 2v3h3M6 8h5M6 10.500h5",
  plan: "M2.500 3.500h11v9h-11zM5 6.500l1 1 1.800-1.800M9.500 6.700h2M5 10l1 1 1.800-1.800M9.500 10.200h2",
  evidence: "M2 4.500h3l1-1.500h4l1 1.500h3v8.500H2zM8 6.200a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5z",
  hide: "M3 8h10",
  send: "M8 13V3M4 7l4-4 4 4",
  panel: "M2 3h12v10H2zM10 3v10",
  collapse: "M4.500 2.500L8 6l3.500-3.500M4.500 13.500L8 10l3.500 3.500",
  sheet: "M4 2h5l3 3v9H4zM9 2v3h3",
  dots: "M3.0 8a.5.5 0 1 0 1 0 .5.5 0 1 0-1 0zM7.5 8a.5.5 0 1 0 1 0 .5.5 0 1 0-1 0zM12.0 8a.5.5 0 1 0 1 0 .5.5 0 1 0-1 0z",
};
export type IconName = keyof typeof PATHS;

export function Icon({ name }: { name: IconName }) {
  const solid = name === "play" || name === "stop";
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill={solid ? "currentColor" : "none"}
      stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round"><path d={PATHS[name]} /></svg>
  );
}

/** The two strokes of assets/banco.svg without their tile: an ornament, which the style fades into the ground. */
export function Mark() {
  return (
    <svg className="mark" viewBox="16 9 32 46" width="72" height="104" aria-hidden="true" fill="none"
      stroke="currentColor" strokeWidth="4" strokeLinecap="round"><path d="M18 11C29.33 23 29.33 41 18 53" /><path d="M46 11C34.67 23 34.67 41 46 53" /></svg>
  );
}

const KINDS: [RegExp, string, string][] = [
  [/\.pyi?$/, "py", "blue"], [/\.tsx?$/, "ts", "teal"], [/\.[mc]?jsx?$/, "js", "yellow"], [/\.java$/, "jv", "orange"],
  [/\.(html|vue)$/, "<>", "orange"], [/\.s?css$/, "#", "purple"], [/\.(json|ya?ml|toml|cfg|ini)$/, "{}", "grey"],
  [/\.(md|rst|txt)$/, "¶", "grey"], [/\.pdf$/, "pdf", "orange"], [/\.docx$/, "W", "blue"], [/\.(png|jpe?g|gif|webp|svg|ico)$/, "img", "purple"], [/\.(mmd|mermaid)$/, "◇", "teal"], [/\.(csv|tsv)$/, "▦", "teal"], [/\.sql$/, "db", "teal"], [/(^|\/)(Dockerfile|compose.*|docker-compose.*)$/, "dk", "blue"],
];
export function FileIcon({ path }: { path: string }) {
  const [, label, tone] = KINDS.find(([pattern]) => pattern.test(path)) ?? [];
  return label ? <i className={`kind ${tone}`} aria-hidden="true">{label}</i> : <i className="kind grey" aria-hidden="true"><Icon name="sheet" /></i>;
}
