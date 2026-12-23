// Offline in both the extension checkout and the standalone data repository.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const root = fs.existsSync(path.join(__dirname, "../publish.cjs")) ? ".." : "../community";
const { collect, verify, feeds, shortlist } = require(root + "/publish.cjs");
const { readPlan } = require(root + "/backfill.cjs");
const { hintFormat, format } = StoreLensSnapshot;
const sku = "EP0000-PPSA12345_00-1234567890123456";
const other = sku.replace("12345_", "54321_");
const today = new Date().toISOString().slice(0, 10);
const hint = { region: "gb", sku };
const key = "gb:p:" + sku;
const claim = { ...hint, date: today, currency: "GBP", platform: "ps5", days: 365, average: 999, low: 0, score: 100 };
const doc = (format, ...games) => JSON.stringify({ format, games });

test("unknown fields, malformed batches and duplicates cannot add even a partial suggestion", () => {
  const targets = new Set();
  for (const bad of [null, {}, { ...hint, region: "zz" }, { ...hint, sku: [sku] },
    { ...hint, sku: "../" }, { ...hint, score: 1 }, { ...hint, slug: "another-game" },
    { ...hint, url: "https://example.invalid" }, { ...hint, note: "<b>text</b>" }]) {
    assert.throws(() => collect(doc(hintFormat, { ...hint, sku: other }, bad), targets));
  }
  for (const text of [doc(hintFormat), doc(hintFormat, hint, hint),
    doc(hintFormat, ...Array(1001).fill(hint)), doc(format, {...claim, currency: "USD"}),
    doc(format, {...claim, date: "2001-01-01"}), doc(format, {...claim, score: 101}),
    doc(format, {...claim, private: "excluded"}), doc("unknown", hint),
    JSON.stringify({format: hintFormat, games: [hint], extra: 1}), " ".repeat(480001)]) {
    assert.throws(() => collect(text, targets));
  }
  assert.equal(targets.size, 0);
});

test("repeated plausible but invented metrics become only one product key", () => {
  const targets = new Set();
  for (let i = 0; i < 50; i++) collect(doc(format, { ...claim, score: i }), targets);
  collect(doc(hintFormat, hint), targets);
  assert.deepEqual([...targets], [key]);
  const tasks = Array.from({length: 100}, (_, i) => ({region: "gb", skus: [sku.replace("12345_", (10000+i)+"_")], slug:"known"}));
  const many = new Set(tasks.map(t => "gb:p:" + t.skus[0]));
  assert.equal(shortlist(many, tasks, new Map()).length, 20);
  assert.equal(shortlist(targets, tasks, new Map()).length, 0);
});

function fixture(t) {
  const before = process.cwd();
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "lens-publisher-"));
  t.after(() => { process.chdir(before); fs.rmSync(dir, {recursive:true, force:true}); });
  process.chdir(dir);
  fs.mkdirSync("backfill");
  fs.mkdirSync("regions");
  fs.writeFileSync("starter.json", doc(format));
  fs.writeFileSync("regions/gb.json", doc(format, claim));
  fs.writeFileSync("backfill/plan.json", JSON.stringify({totals:{gb:{queued:1}},items:[
    ["123", "catalog-slug", [["gb", [sku]]]],
  ]}));
  const {planId} = readPlan("backfill/plan.json");
  fs.writeFileSync("backfill/progress.json", JSON.stringify({planId}));
}

test("only the independently checked edition is published, even with an old vote-based feed", async t => {
  fixture(t);
  const targets = new Set();
  collect(doc(format, claim, {...claim, sku: other}), targets);
  const canonical = { ...claim, score: 76, average: 30, low: 15 };
  const result = await verify(targets, async (title, slug, region, id) => {
    assert.deepEqual([title, slug, region, id], ["catalog-slug", "catalog-slug", "gb", sku]);
    return { ...canonical, url: "excluded", title: "excluded" };
  }, 0);
  assert.equal(result.requests, 1);
  assert.equal(feeds(result.verified), 1);
  assert.equal(feeds(), 1);
  for (const file of ["store-lens.json", "regions/gb.json"]) {
    assert.deepEqual(JSON.parse(fs.readFileSync(file)).games, [canonical]);
  }
  assert.equal((await verify(new Set([key]), null, 0)).requests, 0);
});

test("unknown products, wrong editions, missing checks and cooldowns cannot insert anything", async t => {
  fixture(t);
  const run = fn => verify(new Set([key]), fn, 0);
  assert.equal((await verify(new Set(["gb:p:" + other]), null, 0)).requests, 0);
  for (const value of [null, {...claim, sku: other}, {...claim, region: "us"}, {...claim, currency:"USD"}]) {
    const result = await run(async () => value);
    assert.equal(result.verified.size, 0);
    assert.equal(feeds(result.verified), 0);
  }
  const until = Date.now() + 3600000;
  await run(async (...args) => { args.at(-1)(until); return null; });
  assert.equal((await run(null)).requests, 0);
  assert.equal(JSON.parse(fs.readFileSync("backfill/progress.json")).retryAt, until);
});
