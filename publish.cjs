// Run from the trusted default branch only. The private inbox holds ciphertext only.
const fs = require("node:fs");
const { webcrypto } = require("node:crypto");
const { subtle } = webcrypto;
require("./snapshot.js");
const { regions, pack, unpack, format } = StoreLensSnapshot;
const { summarize } = require("./daily.cjs");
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
  if (text.length > limit) throw Error("Oversized envelope.");
  const { version, key, iv, data } = JSON.parse(text);
  if (version !== 1 || typeof key !== "string" || key.length !== 512 ||
    typeof iv !== "string" || iv.length !== 16 || typeof data !== "string") throw Error("Unexpected envelope.");
  const decode = s => Buffer.from(s, "base64");
  const aes = await subtle.unwrapKey("raw", decode(key), recipient, "RSA-OAEP", "AES-GCM", false, ["decrypt"]);
  const bytes = await subtle.decrypt({ name: "AES-GCM", iv: decode(iv) }, aes, decode(data));
  return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
}

function collect(text, votes, now = Date.now()) {
  const values = unpack(text, now);
  if (values.size > 1000) throw Error("Too many records.");
  for (const [key, record] of values) {
    const region = key.slice(0, 2);
    if (regions[region] !== record.currency) continue;
    // Each batch supplies at most one observation per regional product.
    let day = votes.get(key);
    if (day?.at > record.checkedAt) continue;
    if (!day || day.at < record.checkedAt) {
      day = { at: record.checkedAt, options: new Map() };
      votes.set(key, day);
    }
    const { source, ...value } = record;
    const id = JSON.stringify(value);
    const option = day.options.get(id) || { value, count: 0 };
    option.count++;
    day.options.set(id, option);
  }
}

function decide(votes, previous = new Map(), now = Date.now()) {
  const result = new Map(previous);
  for (const [key, day] of votes) {
    if (previous.get(key)?.checkedAt > day.at) continue;
    const choices = [...day.options.values()].sort((a, b) => b.count - a.count);
    if (choices[0].count > (choices[1]?.count || 0)) result.set(key, choices[0].value);
  }
  const rows = [...result].map(([key, { source, ...value }]) => ({ key, value }));
  rows.sort((a, b) => a.key.localeCompare(b.key));
  return pack(rows, now);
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
    const { items } = await response.json();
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

function feeds(votes) {
  const baseline = unpack(fs.readFileSync("starter.json", "utf8"));
  fs.mkdirSync("regions", { recursive: true });
  const global = [];
  for (const region of Object.keys(regions)) {
    const path = "regions/" + region + ".json";
    const previous = fs.existsSync(path) ? unpack(fs.readFileSync(path, "utf8")) : new Map();
    const local = new Map([...votes].filter(([key]) => key.startsWith(region + ":")));
    for (const [key, record] of baseline) {
      if (!key.startsWith(region + ":") || previous.get(key)?.checkedAt > record.checkedAt) continue;
      previous.set(key, record);
      if (local.get(key)?.at <= record.checkedAt) local.delete(key);
    }
    const doc = decide(local, previous);
    const history = "history/" + region + ".json";
    if (fs.existsSync(history)) {
      const observed = summarize(JSON.parse(fs.readFileSync(history, "utf8")));
      if (observed.games.some(g => g.region !== region)) throw Error("Unexpected storefront");
      unpack(JSON.stringify(observed));
      doc.observed = observed;
    }
    fs.writeFileSync(path, JSON.stringify(doc) + "\n");
    global.push(...doc.games);
  }
  global.sort((a, b) => b.date.localeCompare(a.date));
  fs.writeFileSync("store-lens.json", JSON.stringify({ format, games: global.slice(0, 60000) }) + "\n");
  return global.length;
}

async function main() {
  const privateKey = await subtle.importKey("pkcs8", Buffer.from(process.env.SUBMISSION_KEY, "base64"),
    { name: "RSA-OAEP", hash: "SHA-256" }, false, ["unwrapKey"]);
  const publicKey = await subtle.importKey("jwk", require("./community-key.json"),
    { name: "RSA-OAEP", hash: "SHA-256" }, false, ["wrapKey"]);
  const probe = await subtle.generateKey({ name: "AES-GCM", length: 256 }, true, ["encrypt"]);
  const check = await subtle.wrapKey("raw", probe, publicKey, "RSA-OAEP");
  await subtle.unwrapKey("raw", check, privateKey, "RSA-OAEP", "AES-GCM", false, ["decrypt"]);
  const votes = new Map();
  let accepted = 0, rejected = 0;
  for await (const text of submissions()) {
    try {
      collect(await decrypt(text, privateKey), votes);
      accepted++;
    } catch { rejected++; }
  }
  console.log(accepted + " submissions accepted, " + rejected + " rejected, " + feeds(votes) + " regional records.");
}

if (require.main === module) main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
module.exports = { collect, decide, decrypt, feeds };
