// Produce a private, self-contained copy of the same dashboard for use without a server.
import fs from 'node:fs/promises'
import path from 'node:path'
import process from 'node:process'
import { fileURLToPath } from 'node:url'
import { build } from 'vite'
import { parseReport } from '../src/monthly.js'

const [source, destination] = process.argv.slice(2)
if (!source || !destination) throw new Error('Usage: node scripts/monthly-html.mjs report.json report.html')
const root = fileURLToPath(new URL('../', import.meta.url))
const report = parseReport(await fs.readFile(source, 'utf8'))
const bundle = await build({
  root, publicDir: false, logLevel: 'warn',
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: { write: false, lib: { entry: 'scripts/monthly-entry.jsx', formats: ['iife'], name: 'MonthlyReport' } },
})
const assets = (Array.isArray(bundle) ? bundle : [bundle]).flatMap(result => result.output)
const script = assets.find(asset => asset.type === 'chunk' && asset.isEntry).code
const css = assets.filter(asset => asset.fileName.endsWith('.css')).map(asset => asset.source).join('\n')
const safeJSON = JSON.stringify(report).replaceAll('<', '\\u003c')
const html = `<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>월별 활동 · 2026 URP</title><style>${css}
body{padding:clamp(.75rem,3vw,2rem)}</style></head><body><main id="root"></main>
<script id="report" type="application/json">${safeJSON}</script><script>${script.replace(/<\/script/gi, '<\\/script')}</script></body></html>`
await fs.mkdir(path.dirname(destination), { recursive: true })
await fs.writeFile(destination, html)
