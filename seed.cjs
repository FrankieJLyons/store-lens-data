// Fetch the same regional, digital-only metrics as the extension, one public
// listing at a time. Persist observations after each title, never store HTML.
const fs = require("node:fs");
const path = require("node:path");
const { setTimeout: wait } = require("node:timers/promises");
const here = __dirname;
const source = fs.existsSync(path.join(here, "data.js")) ? here : path.resolve(here, "../extension");
require(path.join(source, "data.js"));
require(path.join(source, "snapshot.js"));
const { regions, pack, unpack } = StoreLensSnapshot;
const { candidates, parse } = StoreLensData;
const origin = "https://www.dekudeals.com";
const file = path.join(process.cwd(), "starter.json");

async function fetchChart(slug, region) {
  if (!/^[a-z0-9-]+$/.test(slug) || !Object.hasOwn(regions, region)) throw Error("Invalid listing");
  const url = origin + "/items/" + slug + "?country=" + region + "&platform=all";
  const response = await fetch(url, {
    credentials: "omit", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(18000),
    headers: { "User-Agent": "StoreLens/1.6 (+https://addons.mozilla.org/en-US/firefox/addon/ps-store-lens/)" },
  });
  if (response.status === 404) return null;
  if (!response.ok || new URL(response.url).origin !== origin) {
    const error = Error("Provider returned " + response.status + " for " + slug + "/" + region + ". Stopping.");
    const retry = response.headers.get("retry-after");
    error.retryAt = Number(retry) ? Date.now() + Number(retry) * 1000 : Date.parse(retry);
    error.status = response.status;
    throw error;
  }
  return response.text();
}

async function getGame(title, slug, region, sku) {
  const html = await fetchChart(slug, region);
  if (!html) return null;
  const match = parse(html, { region, title, sku });
  if (!match || match.currency !== regions[region]) return null;
  const key = region + ":p:" + match.sku;
  const doc = pack([{ key, value: { ...match, checkedAt: Date.now(), status: "ok" } }]);
  if (!doc.games.length) return null;
  unpack(JSON.stringify(doc));
  return { ...doc.games[0], slug };
}

function save(items) {
  const games = [...items.values()].sort((a, b) => a.region.localeCompare(b.region) || a.sku.localeCompare(b.sku));
  fs.writeFileSync(file + ".tmp", JSON.stringify({ format: "store-lens-1", games }) + "\n");
  fs.renameSync(file + ".tmp", file);
}

async function run(titles) {
  const list = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")).games : [];
  const items = new Map(list.map(g => [g.region + ":" + g.sku, g]));
  const today = new Date().toISOString().slice(0, 10);
  let next = 0;
  for (const title of titles) {
    const slug = candidates(title)[0];
    if (!slug) continue;
    let hits = 0, tried = 0;
    for (const region of ["gb", "us", ...Object.keys(regions).filter(r => r !== "gb" && r !== "us")]) {
      if (list.some(g => g.region === region && g.slug === slug && g.date === today)) { hits++; continue; }
      await wait(Math.max(0, next - Date.now()));
      next = Date.now() + 1350;
      const game = await getGame(title, slug, region);
      tried++;
      if (game) {
        hits++;
        items.set(region + ":" + game.sku, game);
        save(items);
      }
      if (!hits && tried >= 2) break;
    }
    console.log(slug, hits, "matches,", items.size, "total");
  }
}

// Revisit only the curated public list. This never uses incoming reports as
// URLs or lookup targets. Retain the last good date on a failure.
async function refresh() {
  const progress = "backfill/progress.json";
  if (fs.existsSync(progress) && JSON.parse(fs.readFileSync(progress)).retryAt > Date.now()) return;
  const list = JSON.parse(fs.readFileSync(file, "utf8")).games;
  const items = new Map(list.map(g => [g.region + ":" + g.sku, g]));
  const due = list.filter(g => Date.now() - Date.parse(g.date) >= 3 * 86400000);
  due.sort((a, b) => a.date.localeCompare(b.date));
  for (const { region, slug, sku } of due.slice(0, 50)) {
    const game = await getGame(slug, slug, region, sku);
    if (game?.average != null) {
      items.set(region + ":" + sku, game);
      save(items);
    }
    await wait(1600);
  }
}

if (require.main === module) (process.argv[2] === "--refresh" ? refresh() : run(process.argv.slice(2))).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
module.exports = { getGame, save, fetchChart };
