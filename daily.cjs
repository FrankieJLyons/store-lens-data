// One pass over public regional Browse grids per day, in four batches.
// Store only exact, single-product digital listings and their observed prices.
const fs = require("node:fs");
const path = require("node:path");
const { setTimeout: wait } = require("node:timers/promises");
const staged = fs.existsSync(path.join(__dirname, "capture-browse.cjs"));
const { locales, size, get } = require(staged ? "./capture-browse.cjs" : "../tools/capture-browse.cjs");
require(staged ? "./snapshot.js" : "../extension/snapshot.js");
const { regions, format } = StoreLensSnapshot;
const unit = 86400000;
const day = at => new Date(at).toISOString().slice(0, 10);
const symbols = {
  EUR: "€", USD: "$", AUD: "$", CAD: "$", NZD: "$", JPY: "¥", GBP: "£", MYR: "RM",
  THB: "THB", ZAR: "R", MXN: "MXN", SGD: "SGD", BRL: "R$", DKK: "kr", NOK: "kr",
  SEK: "kr", PLN: "zl", CHF: "CHF", CZK: "Kč",
};

function amount(text, currency, free) {
  if (!text || typeof text !== "string") return null;
  if (free) return 0;
  const compact = text.replace(/\s/g, "");
  const symbol = compact.replace(/[0-9.,'’]/g, "");
  if (!symbol || symbol.toLowerCase() !== symbols[currency]?.toLowerCase()) return null;
  const digits = compact.replace(symbol, "");
  if (!/^\d+(?:[.,'’]\d{3})*(?:[.,]\d{2})?$/.test(digits)) return null;
  const decimal = /[.,]\d\d$/.test(digits);
  const number = Number(digits.replace(/\D/g, "")) / (decimal ? 100 : 1);
  return number > 0 && number <= 1e9 ? number : null;
}

function sample(region, rows) {
  const values = new Map(), conflicts = new Set();
  for (const [, , products, , text, sale, free] of rows) {
    if (products.length !== 1) continue;
    const sku = products[0];
    if (!/^[A-Z0-9]{6}-(PPSA|CUSA)[A-Z0-9]{5}_\d{2}-[A-Z0-9_]{16}$/.test(sku)) continue;
    const price = amount(text, regions[region], free);
    if (price == null) continue;
    if (values.has(sku) && values.get(sku)[0] !== price) conflicts.add(sku);
    values.set(sku, [price, Boolean(sale)]);
  }
  for (const sku of conflicts) values.delete(sku);
  return values;
}

// A calendar shared by the region and a list of price changes per SKU.
// Missing products write a gap. Days without a complete scan never count.
function record(history, date, values) {
  if (history.dates.at(-1) >= date) return history;
  const dates = [...history.dates, date].filter(d => Date.parse(date) - Date.parse(d) < 365 * unit);
  const products = {};
  for (const sku of [...new Set([...Object.keys(history.products), ...values.keys()])].sort()) {
    let [low, ...changes] = history.products[sku] || [null];
    const [price, sale] = values.get(sku) || [null, false];
    if (sale && price != null && (low == null || price < low)) low = price;
    if (changes.at(-1)?.[1] !== price) changes.push([date, price]);
    while (changes.length > 1 && changes[1][0] <= dates[0]) changes.shift();
    if (changes.length > 1 || price != null) products[sku] = [low, ...changes];
  }
  return { region: history.region, dates, products };
}

function summarize(history, now = Date.now(), archive, imported) {
  const { region, dates, products } = history;
  if (archive && archive.region !== region) throw Error("Unexpected archive country");
  if (imported && (imported.region !== region || imported.currency !== regions[region])) {
    throw Error("Unexpected import country or currency");
  }
  const date = dates.at(-1), games = [], end = Math.floor(now/unit);
  const recent = date && Date.parse(date) <= now && now - Date.parse(date) <= 7*unit;
  const extra = archive?.products || {};
  const supplemental = imported?.products || {};
  const concepts = new Set(Object.values(extra).map(v => v.id));
  const calendar = dates.map(d => Date.parse(d) / unit);
  for (const sku of new Set([...Object.keys(products), ...Object.keys(extra), ...Object.keys(supplemental)])) {
    const [sale, ...changes] = products[sku] || [null];
    const chart = extra[sku];
    // A verified chart for a different edition owns its concept. Do not mix
    // prices or introduce two competing mappings for the same Browse tile.
    const candidate = supplemental[sku];
    if (chart && candidate && candidate.id !== chart.id) throw Error("Inconsistent product identity");
    const supplement = candidate && (chart || !concepts.has(candidate.id)) ? candidate : null;
    if (!chart && !supplement && (!recent || changes.at(-1)?.[1] == null)) continue;
    const prices = new Map();
    for (const record of [supplement, chart]) {
      if (!record) continue;
      let prev = -1;
      for (const [start, count, price] of record.runs) {
        if (!Number.isInteger(start) || start <= prev || !Number.isInteger(count) || count < 1 ||
          count > 365 || !Number.isFinite(price) || price < 0 || price > 1e9) throw Error("Invalid price range");
        prev = start + count - 1;
        for (let d=Math.max(start,end-364); d<=Math.min(prev,end); d++) prices.set(d,price);
      }
    }
    // Gaps in either calendar remain gaps. A direct Store observation wins
    // an overlap and contributes only once to the trailing 365 UTC days.
    let i = -1;
    for (let j=0; j<dates.length && changes.length; j++) {
      if (changes[i+1]?.[0] <= dates[j]) i++;
      const price = changes[i]?.[1], d = calendar[j];
      if (price != null && d > end-365 && d <= end) prices.set(d,price);
    }
    if (!prices.size) continue;
    const days = prices.size, sum = [...prices.values()].reduce((a,b)=>a+b,0);
    const lows = [sale, chart?.low, supplement?.low].filter(Number.isFinite);
    const low = lows.length ? Math.min(...lows) : null;
    if (days < 2 && low == null) continue;
    const asOf = day(Math.max(...prices.keys())*unit);
    const product = chart || supplement;
    games.push({ region, sku, date: product ? day(now) : date, asOf, currency: regions[region],
      platform: product?.platform || (sku.includes("-PPSA") ? "ps5" : "ps4"),
      average: days > 1 ? sum / days : null, days, low, concept: product?.id,
      imported: supplement ? true : undefined });
  }
  return { format, games };
}

function regionalHistory(file, directory, now = Date.now()) {
  const history = JSON.parse(fs.readFileSync(file, "utf8"));
  const archive = path.join(directory, path.basename(file));
  const supplement = path.join(directory, "..", "imports", path.basename(file));
  const read = target => fs.existsSync(target) ? JSON.parse(fs.readFileSync(target,"utf8")) : undefined;
  return summarize(history, now, read(archive), read(supplement));
}

async function scan(locale, directory) {
  const region = locale.split("-")[1], file = "history/" + region + ".json";
  const history = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : {region, dates:[], products:{}};
  if (history.region !== region) throw Error("Wrong regional file");
  if (!directory && history.dates.at(-1) >= day(Date.now())) return;
  const rows = [];
  let total, date;
  for (let offset = 0; total == null || offset < total; offset += size) {
    const start = Date.now();
    const page = directory ? JSON.parse(fs.readFileSync(path.join(directory, locale + "-" + offset + ".json"), "utf8"))
      : await get(locale, offset);
    total ??= page.total;
    date ??= day(page.at);
    if (page.locale !== locale || page.offset !== offset || page.total !== total || day(page.at) !== date ||
        page.rows.length !== Math.min(size, total - offset)) throw Error("Incomplete " + locale);
    rows.push(...page.rows);
    if (!directory) await wait(Math.max(100, 2000 - (Date.now() - start)));
  }
  const values = sample(region, rows);
  if (values.size < total * 0.25) throw Error("Unexpected price coverage for " + locale);
  const next = record(history, date, values);
  fs.mkdirSync("history", {recursive: true});
  fs.writeFileSync(file + ".tmp", JSON.stringify(next) + "\n");
  fs.renameSync(file + ".tmp", file);
  console.log(locale, date, values.size, "observed prices");
}

async function main(directory) {
  const slot = Math.floor(new Date().getUTCHours() / 6);
  for (const [index, locale] of locales.entries()) {
    if (!directory && index % 4 !== slot) continue;
    try { await scan(locale, directory); }
    catch (err) {
      if (directory || /returned (403|429|503)/.test(err.message)) throw err;
      console.warn(err.message);
    }
  }
}

if (require.main === module) main(process.argv[2]).catch(e => { console.error(e.message); process.exitCode = 1; });
module.exports = { sample, record, summarize, amount, scan, regionalHistory };
