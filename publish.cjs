// Run from the trusted default branch only. The private inbox holds ciphertext only.
const fs = require("node:fs");
const { webcrypto } = require("node:crypto");
const { subtle } = webcrypto;
const { setTimeout: wait } = require("node:timers/promises");
const { getGame, pauseUntil, refresh } = require("./seed.cjs");
const { readPlan } = require("./backfill.cjs");
const { regions, pack, unpack, format, hintFormat, skuPattern } = StoreLensSnapshot;
const { regionalHistory } = require("./daily.cjs");
// Keep the publisher-only reader endpoint out of public releases and logs.
function inboxURL() {
  const origin = process.env.COLLECTOR_ORIGIN;
  if (!origin || !/^https:\/\/store-lens-collector\.[a-z0-9-]+\.chatgpt\.site$/.test(origin)) {
    throw Error("Missing or invalid private collector origin.");
  }
  return origin + "/api/inbox";
}
const limit = 480000;

async function decrypt(text, recipient) {
  if (typeof text !== "string" || text.length > limit) throw Error("Oversized envelope.");
  const { version, key, iv, data } = JSON.parse(text);
  if (version !== 1 || typeof key !== "string" || key.length !== 512 ||
    typeof iv !== "string" || iv.length !== 16 || typeof data !== "string") throw Error("Unexpected envelope.");
  const decode = s => Buffer.from(s, "base64");
  const aes = await subtle.unwrapKey("raw", decode(key), recipient, "RSA-OAEP", "AES-GCM", false, ["decrypt"]);
  const bytes = await subtle.decrypt({ name: "AES-GCM", iv: decode(iv) }, aes, decode(data));
  return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
}

// A contributor can suggest a catalog entry, never supply a public value,
// label, slug, link, date or concept mapping. Repetition adds no weight.
const maxTargets = 60000;
const hintKeys = new Set(["region", "sku"]);
const legacyKeys = new Set([...hintKeys, "currency", "platform", "date", "average",
  "low", "score", "days", "asOf"]);

function collect(text, targets, now = Date.now()) {
  if (typeof text !== "string" || text.length > limit) throw Error("Oversized report.");
  const doc = JSON.parse(text);
  if (!Array.isArray(doc?.games) || !doc.games.length || doc.games.length > 1000 ||
      ![format, hintFormat].includes(doc.format) || Object.keys(doc).length !== 2) throw Error("Invalid report.");
  const legacy = doc.format === format;
  const allowed = legacy ? legacyKeys : hintKeys;
  const batch = new Set();
  for (const row of doc.games) {
    if (!row || typeof row.region !== "string" || !Object.hasOwn(regions, row.region) ||
        typeof row.sku !== "string" || !skuPattern.test(row.sku) ||
        Object.keys(row).some(k => !allowed.has(k))) throw Error("Invalid suggestion.");
    batch.add(row.region + ":p:" + row.sku);
  }
  if (batch.size !== doc.games.length || (legacy && unpack(text, now).size !== batch.size)) {
    throw Error("Stale or duplicate report.");
  }
  for (const key of batch) {
    if (targets.size >= maxTargets) break;
    targets.add(key);
  }
}

function shortlist(targets, tasks, recent) {
  const matches = [];
  for (const { region, skus, slug } of tasks) {
    for (const sku of skus) {
      const key = region + ":p:" + sku;
      if (targets.delete(key) && !recent.has(key)) matches.push({ region, sku, slug });
    }
  }
  // Sample unique catalog entries independently of arrival order.
  for (let n = 0; n < Math.min(matches.length, 20); n++) {
    const i = n + Math.floor(Math.random() * (matches.length - n));
    [matches[n], matches[i]] = [matches[i], matches[n]];
  }
  return matches.slice(0, 20);
}

async function verify(targets, lookup = getGame, delay = 3000) {
  const verified = new Map();
  let requests = 0;
  if (!targets.size) return { verified, requests };
  const path = "backfill/progress.json";
  const progress = JSON.parse(fs.readFileSync(path));
  if (progress.retryAt > Date.now()) return { verified, requests };
  const { planId, tasks } = readPlan("backfill/plan.json");
  if (planId !== progress.planId) throw Error("Unexpected catalog.");
  const recent = unpack(fs.readFileSync("starter.json", "utf8"));
  for (const region of Object.keys(regions)) {
    for (const [k,v] of previousCharts(region)) recent.set(k,v);
  }
  function pause(until) {
    progress.retryAt = Math.max(progress.retryAt || 0, until);
    progress.nextBatch = 900;
    fs.writeFileSync(path + ".tmp", JSON.stringify(progress) + "\n");
    fs.renameSync(path + ".tmp", path);
  }
  for (const { region, sku, slug } of shortlist(targets, tasks, recent)) {
    await wait(delay);
    requests++;
    try {
      const game = await lookup(slug, slug, region, sku, pause);
      if (game && game.region === region && game.sku === sku && game.currency === regions[region]) {
        const records = unpack(JSON.stringify({ format, games: [game] }));
        for (const [key, record] of records) verified.set(key, record);
      }
    } catch (error) {
      pause(pauseUntil(error));
      console.warn("Public check paused. Retaining earlier verified data.");
      break;
    }
    if (progress.retryAt > Date.now()) break;
  }
  return { verified, requests };
}

async function* submissions() {
  const credential = process.env.COLLECTOR_READER;
  if (!credential) throw Error("The inbox reader credential is missing.");
  let after = 0;
  // At most 3,000 batches in the rolling two-day window, eight per request.
  for (let page = 0; page < 400; page++) {
    const response = await fetch(inboxURL() + "?after=" + after, {
      headers: { authorization: "Bearer " + credential }, redirect: "error", signal: AbortSignal.timeout(30000),
    });
    if (!response.ok) throw Error("Could not read the inbox. HTTP " + response.status);
    const { items } = JSON.parse(await StoreLensData.boundedText(response, 4 * 1024 * 1024));
    if (!Array.isArray(items) || items.length > 8) throw Error("Invalid inbox page.");
    for (const { id, envelope } of items) {
      if (!Number.isSafeInteger(id) || id <= after) throw Error("Invalid inbox cursor.");
      after = id;
      yield envelope;
    }
    if (items.length < 8) return;
  }
  throw Error("Inbox page limit exceeded.");
}

// Do not carry pre-upgrade, vote-derived records into new snapshots.
// This marker belongs to feeds committed by this repository, never a report.
function previousCharts(region) {
  const path = "regions/" + region + ".json";
  if (!fs.existsSync(path)) return new Map();
  const text = fs.readFileSync(path, "utf8");
  if (JSON.parse(text).chartPolicy !== "independent-v1") return new Map();
  const checked = unpack(text);
  for (const key of checked.keys()) if (!key.startsWith(region + ":")) throw Error("Wrong region.");
  return checked;
}

function feeds(verified = new Map()) {
  const baseline = unpack(fs.readFileSync("starter.json", "utf8"));
  fs.mkdirSync("regions", { recursive: true });
  const global = [];
  for (const region of Object.keys(regions)) {
    const path = "regions/" + region + ".json";
    const previous = previousCharts(region);
    for (const source of [verified, baseline]) for (const [key, record] of source) {
      if (!key.startsWith(region + ":") || previous.get(key)?.checkedAt > record.checkedAt) continue;
      previous.set(key, record);
    }
    const rows = [...previous].map(([key, { source, ...value }]) => ({ key, value }));
    rows.sort((a,b) => a.key.localeCompare(b.key));
    const doc = pack(rows);
    doc.chartPolicy = "independent-v1";
    const history = "history/" + region + ".json";
    if (fs.existsSync(history)) {
      const observed = regionalHistory(history, "backfill");
      if (observed.games.some(g => g.region !== region)) throw Error("Unexpected storefront");
      unpack(JSON.stringify(observed));
      doc.observed = observed;
    }
    fs.writeFileSync(path, JSON.stringify(doc) + "\n");
    global.push(...doc.games);
  }
  global.sort((a, b) => b.date.localeCompare(a.date));
  fs.writeFileSync("store-lens.json", JSON.stringify({ format, chartPolicy: "independent-v1", games: global.slice(0, 60000) }) + "\n");
  return global.length;
}

async function readInbox() {
  const privateKey = await subtle.importKey("pkcs8", Buffer.from(process.env.SUBMISSION_KEY, "base64"),
    { name: "RSA-OAEP", hash: "SHA-256" }, false, ["unwrapKey"]);
  const publicKey = await subtle.importKey("jwk", require("./community-key.json"),
    { name: "RSA-OAEP", hash: "SHA-256" }, false, ["wrapKey"]);
  const probe = await subtle.generateKey({ name: "AES-GCM", length: 256 }, true, ["encrypt"]);
  const check = await subtle.wrapKey("raw", probe, publicKey, "RSA-OAEP");
  await subtle.unwrapKey("raw", check, privateKey, "RSA-OAEP", "AES-GCM", false, ["decrypt"]);
  const targets = new Set();
  let accepted = 0, rejected = 0;
  for await (const text of submissions()) {
    try {
      collect(await decrypt(text, privateKey), targets);
      accepted++;
    } catch { rejected++; }
  }
  console.error(accepted + " valid batches, " + rejected + " rejected.");
  return [...targets].sort();
}

// The private stage only writes to a pipe. Never log submissions or write
// decrypted batches to the checkout, intermediate files or build artifacts.
async function main() {
  if (process.argv[2] === "--inbox" && !process.stdout.isTTY) {
    process.stdout.write(JSON.stringify(await readInbox()));
    return;
  }
  if (process.argv[2] !== "--verify" || process.env.COLLECTOR_READER || process.env.COLLECTOR_ORIGIN || process.env.SUBMISSION_KEY) {
    throw Error("Use the split inbox and verification workflow.");
  }
  const keys = JSON.parse(fs.readFileSync(0, "utf8"));
  if (!Array.isArray(keys) || keys.length > maxTargets) throw Error("Invalid inbox summary.");
  const { verified, requests } = await verify(new Set(keys));
  if (process.env.REFRESH_CHARTS === "true") {
    await refresh(50 - requests).catch(() => console.warn("Starter refresh paused."));
  }
  console.log(feeds(verified) + " regional records.");
}

if (require.main === module) main().catch(() => {
  console.error("Could not complete the " + (process.argv[2] === "--inbox" ? "inbox" : "verification") + " stage.");
  process.exitCode = 1;
});
module.exports = { collect, decrypt, shortlist, verify, feeds };
