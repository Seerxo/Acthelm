// Builds the Desk in parts that a release diff can show. NOT SERVED YET: company-api still serves ../app/static/desk.html, which
// the rest of `npm run build` writes. The parts are too large for one reviewable release, so they are committed over several (COMMITTED below)
// into ../app/static/desk/; the last one makes app/main.py serve the page from them:
//   libs.js    React, Radix, cmdk, sonner, class-variance-authority and cn, exactly the names in LIBS below (minified by the
//              build; the long encoded strings are cn's tables of Tailwind class names)
//   charts.js  the recharts components named in CHARTS (minified)
//   fonts.css  the Geist font, inline
//   app.css    the styles, readable (Tailwind reads every file in desk/ for class names)
//   app.js     our own code from src/, readable
//   page.html  index.html with the build id and a place for the parts
// A part changes only when its own input does: libs.js and charts.js depend on this file and package-lock.json, not on src/.
import { createHash } from "node:crypto"
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { build } from "vite"

const root = import.meta.dirname
const out = path.resolve(root, "../app/static/desk")
const COMMITTED = ["charts.js", "fonts.css", "libs.js", "app.css"]     // so far; tests/test_desk_image_bundle.py compares each with the image's own build

// Shared whole, because packages require() them. The name of each in the DeskLibs global:
const WHOLE = { "react": "react", "react/jsx-runtime": "jsxRuntime", "react-dom": "reactDom", "react-dom/client": "reactDomClient" }
// Shared by name. src/ can import only these from these packages; importing another name stops the build (reading one from
// `import * as X` through a variable does not: name it in the import). Add it here, and libs.js changes.
const LIBS = {
  "radix-ui": ["AlertDialog", "Collapsible", "Dialog", "Progress", "ScrollArea", "Select", "Separator", "Slot", "Tabs", "Tooltip"],
  "cmdk": ["Command"],
  "sonner": ["Toaster", "toast"],
  "class-variance-authority": ["cva"],
  "cn": ["cn"],
}
const CHARTS = { "recharts": ["Bar", "BarChart", "CartesianGrid", "Legend", "Line", "LineChart", "Pie", "PieChart",
  "ResponsiveContainer", "Tooltip", "XAxis", "YAxis"] }

const whole = Object.fromEntries(Object.entries(WHOLE).map(([id, name]) => [id, `module.exports = DeskLibs.${name}`]))
const named = (table, holder) => Object.fromEntries(Object.entries(table).map(([id, names]) =>
  [id, names.map(n => `export const ${n} = ${holder}[${JSON.stringify(id)}].${n}`).join("\n")]))
const libsEntry = [
  ...Object.entries(WHOLE).map(([id, name]) => `export { default as ${name} } from "${id}"`),
  ...Object.entries(LIBS).map(([id, names], i) => `import { ${names.map(n => `${n} as ${n}${i}`).join(", ")} } from "${id}"`),
  `export const named = { ${Object.entries(LIBS).map(([id, names], i) => `"${id}": { ${names.map(n => `${n}: ${n}${i}`).join(", ")} }`).join(", ")} }`,
].join("\n")
const chartsEntry = Object.entries(CHARTS).map(([id, names]) => `export { ${names.join(", ")} } from "${id}"`).join("\n")

/** Modules given as text: the generated entries, and what a part takes from the parts before it on the page. */
const given = (cjs, esm) => ({
  name: "desk-given", enforce: "pre",
  resolveId: id => (id in cjs ? `\0desk:${id}.cjs` : id in esm ? `\0desk:${id}.mjs` : null),
  load: id => (id.startsWith("\0desk:") ? (id.endsWith(".cjs") ? cjs : esm)[id.slice(6, -4)] : null),
})

async function part(input, name, cjs, esm, minify) {
  const result = await build({
    root, configFile: false, publicDir: false, logLevel: "warn", define: { "process.env.NODE_ENV": '"production"' },
    plugins: [given(cjs, esm), react(), tailwindcss()], resolve: { alias: { "@": path.resolve(root, "src") } },
    build: {
      write: false, minify, cssMinify: false, cssCodeSplit: false, assetsInlineLimit: Number.MAX_SAFE_INTEGER,
      rolldownOptions: {
        input, preserveEntrySignatures: "strict",
        onwarn: w => { throw new Error(`${w.code}: ${w.message}`) },     // e.g. a name that LIBS or CHARTS does not have
        output: { format: "iife", name, comments: { legal: true, annotation: false, jsdoc: false } },
      },
    },
  })
  const files = result.output
  const only = type => files.filter(f => f.fileName.endsWith(type)).map(f => f.code ?? f.source).join("")
  if (files.some(f => !/\.(js|css)$/.test(f.fileName))) throw new Error(`unexpected output: ${files.map(f => f.fileName)}`)
  return { js: only(".js"), css: only(".css") }
}

const parts = {
  "libs.js": (await part("desk-libs", "DeskLibs", {}, { "desk-libs": libsEntry }, true)).js,
  "charts.js": (await part("desk-charts", "DeskCharts", whole, { "desk-charts": chartsEntry }, true)).js,
}
const app = await part("src/main.tsx", "DeskApp", whole, { ...named(LIBS, "DeskLibs.named"), ...Object.fromEntries(
  Object.entries(CHARTS).map(([id, names]) => [id, names.map(n => `export const ${n} = DeskCharts.${n}`).join("\n")])) }, false)
const faces = app.css.match(/@font-face\s*\{[^}]*\}\n?/g) ?? []
parts["fonts.css"] = faces.join("")
parts["app.css"] = faces.reduce((css, face) => css.replace(face, () => ""), app.css)
parts["app.js"] = app.js.replace(/^\t*\/\/#(end)?region.*\n/gm, "")

// Build id = hash of the page's own inputs, not a timestamp: the same sources give the same id wherever they are built.
// An open Desk compares its <meta name="desk-build"> with the deployed page's and offers a reload (App.tsx Banners).
const files = dir => readdirSync(dir, { withFileTypes: true })
  .flatMap(e => (e.isDirectory() ? files(path.join(dir, e.name)) : [path.join(dir, e.name)])).sort()
const id = createHash("sha256").update([...files(path.join(root, "src")), ...["index.html", "build.mjs", "package-lock.json"]
  .map(f => path.join(root, f))].map(f => path.relative(root, f) + "\0" + readFileSync(f, "utf8")).join("\0")).digest("hex").slice(0, 12)
const entry = '<script type="module" src="/src/main.tsx"></script>'
const shell = readFileSync(path.join(root, "index.html"), "utf8")
if (shell.split(entry).length !== 2 || shell.split("</head>").length !== 2) throw new Error("index.html: one entry script and one </head> expected")
parts["page.html"] = shell.replace("</head>", `  <meta name="desk-build" content="${id}" />\n    <!--desk:styles-->\n  </head>`)
  .replace(entry, "<!--desk:scripts-->")

for (const [name, text] of Object.entries(parts)) {
  if (!text.trim()) throw new Error(`${name} is empty`)
  if (name !== "page.html" && /<\/(script|style)|<!--/i.test(text)) throw new Error(`${name} would end or escape its own tag on the page`)
}
rmSync(out, { recursive: true, force: true })
mkdirSync(out, { recursive: true })
for (const name of COMMITTED) writeFileSync(path.join(out, name), parts[name])
console.log(Object.entries(parts).map(([name, text]) => `${name} ${Buffer.byteLength(text)}`).join("\n"))
