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

// A successful response can still advertise an impending quota limit.
// Keep a reserve and share the pause between both scheduled chart jobs.
function quotaPause(headers, now = Date.now()) {
  const retry = headers.get("retry-after");
  let until = retry && /^\d+$/.test(retry) ? now + Number(retry)*1000 : Date.parse(retry) || 0;
  for (const prefix of ["ratelimit-", "x-ratelimit-"]) {
    const remaining = headers.get(prefix+"remaining");
    const limit = parseInt(headers.get(prefix+"limit"),10);
    if (remaining == null || !/^\d+$/.test(remaining)) continue;
    if (Number(remaining) > Math.max(1, Math.ceil((limit||0)*0.1))) continue;
    const reset = Number(headers.get(prefix+"reset"));
    const target = reset > 1e12 ? reset : reset > 1e9 ? reset*1000 : now+reset*1000;
    until = Math.max(until, target > now ? target+5000 : now+3600000);
  }
  return until > now ? until : 0;
}

function pauseUntil(error, now = Date.now()) {
  const cooldown = [403,429].includes(error.status) ? 86400000 : 3600000;
  return Math.max(now+cooldown,error.retryAt||0);
}

async function fetchChart(slug, region, signalPause) {
  if (!/^[a-z0-9-]+$/.test(slug) || !Object.hasOwn(regions, region)) throw Error("Invalid listing");
  const url = origin + "/items/" + slug + "?country=" + region + "&platform=all";
  const response = await fetch(url, {
    credentials: "omit", redirect: "error", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(18000),
    headers: { "User-Agent": "StoreLens/1.6.1 (+https://addons.mozilla.org/en-US/firefox/addon/ps-store-lens/)" },
  });
  const pause = quotaPause(response.headers);
  if (pause) signalPause?.(pause);
  if (response.status === 404) return null;
  if (!response.ok || new URL(response.url).origin !== origin) {
    const error = Error("Provider returned " + response.status + " for " + slug + "/" + region + ". Stopping.");
    error.retryAt = pause;
    error.status = response.status;
    throw error;
  }
  return response.text();
}

async function getGame(title, slug, region, sku, signalPause) {
  const html = await fetchChart(slug, region, signalPause);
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
      next = Date.now() + 3000;
      let pause;
      const game = await getGame(title, slug, region, undefined, until => { pause = until; });
      tried++;
      if (game) {
        hits++;
        items.set(region + ":" + game.sku, game);
        save(items);
      }
      if (pause) return;
      if (!hits && tried >= 2) break;
    }
    console.log(slug, hits, "matches,", items.size, "total");
  }
}

// Revisit only the curated public list. This never uses incoming reports as
// URLs or lookup targets. Retain the last good date on a failure.
async function refresh(limit = 50) {
  const progress = "backfill/progress.json";
  const state = fs.existsSync(progress) && JSON.parse(fs.readFileSync(progress));
  if (state.retryAt > Date.now()) return;
  function pause(until) {
    if (!state) return;
    state.retryAt = until;
    state.nextBatch = 900;
    fs.writeFileSync(progress+".tmp",JSON.stringify(state)+"\n");
    fs.renameSync(progress+".tmp",progress);
  }
  const list = JSON.parse(fs.readFileSync(file, "utf8")).games;
  const items = new Map(list.map(g => [g.region + ":" + g.sku, g]));
  const due = list.filter(g => Date.now() - Date.parse(g.date) >= 3 * 86400000);
  due.sort((a, b) => a.date.localeCompare(b.date));
  for (const { region, slug, sku } of due.slice(0, limit)) {
    await wait(3000);
    const game = await getGame(slug, slug, region, sku, pause).catch(error=>{
      pause(pauseUntil(error));
      throw error;
    });
    if (game?.average != null) {
      items.set(region + ":" + sku, game);
      save(items);
    }
    if (state.retryAt > Date.now()) break;
  }
}

if (require.main === module) (process.argv[2] === "--refresh" ? refresh() : run(process.argv.slice(2))).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
module.exports = { getGame, save, fetchChart, quotaPause, pauseUntil, refresh };
