// Finite sweep over a frozen public catalog. Never derive URLs from reports.
const fs = require("node:fs");
const path = require("node:path");
const {setTimeout: wait} = require("node:timers/promises");
const {fetchChart} = require("./seed.cjs");
const {regions} = StoreLensSnapshot;
const {skuPattern,chart} = StoreLensData;
const {createHash} = require("node:crypto");

function encode(series) {
  const runs = [];
  for (const [at,price] of series) {
    const prev = runs.at(-1);
    if (prev && prev[0]+prev[1] === at && prev[2] === price) prev[1]++;
    else runs.push([at,1,price]);
  }
  return runs;
}

function readPlan(file) {
  const bytes = fs.readFileSync(file);
  const planId = createHash("sha256").update(bytes).digest("hex");
  const {totals, items} = JSON.parse(bytes);
  const tasks = [];
  for (const [id, slug, groups] of items) {
    if (!/^\d+$/.test(id) || !/^[a-z0-9-]{1,180}$/.test(slug)) throw Error("Invalid chart target");
    const seen = new Set();
    for (const [codes, skus] of groups) {
      if (codes.length % 2 || !skus.length || skus.some(s=>!skuPattern.test(s))) throw Error("Invalid product group");
      for (let i=0; i<codes.length; i+=2) {
        const region = codes.slice(i,i+2);
        if (!Object.hasOwn(regions,region) || seen.has(region)) throw Error("Invalid country");
        seen.add(region);
        tasks.push({id,slug,region,skus});
      }
    }
  }
  if (tasks.length !== Object.values(totals).reduce((n,c)=>n+c.queued,0)) throw Error("Incomplete plan");
  return {planId, totals, tasks};
}

function write(file, data) {
  fs.writeFileSync(file+".tmp",JSON.stringify(data)+"\n");
  fs.renameSync(file+".tmp",file);
}

// Allow additional sitemap links only if all completed requests still have
// the same order, countries and verified product sets. A corrected slug
// for an unmatched game must be rechecked, never counted twice.
function extend(directory, newFile) {
  const plan = path.join(directory, "plan.json");
  const file = path.join(directory, "progress.json");
  const old = readPlan(plan), next = readPlan(newFile);
  const state = JSON.parse(fs.readFileSync(file,"utf8"));
  if (state.planId !== old.planId || next.tasks.length < old.tasks.length) throw Error("Different history plan");
  const retry = new Set(state.recheck);
  for (let i=0; i<state.checked; i++) {
    const {slug,...entry} = old.tasks[i], {slug:replacement,...after} = next.tasks[i];
    if (JSON.stringify(entry) !== JSON.stringify(after)) throw Error("Completed history checks changed");
    if (slug === replacement) continue;
    const saved = path.join(directory,entry.region+".json");
    const prices = fs.existsSync(saved) ? JSON.parse(fs.readFileSync(saved)).products : {};
    if (entry.skus.some(sku => prices[sku]?.id === entry.id)) throw Error("Cannot replace a verified chart");
    retry.add(i);
  }
  state.recheck = [...retry];
  for (const [region,counts] of Object.entries(next.totals)) Object.assign(state.regions[region],counts);
  state.planId = next.planId;
  state.queued = next.tasks.length;
  fs.copyFileSync(newFile,plan);
  write(file,state);
}

async function run(directory, limit, fetchPage=fetchChart, delay=3000, minutes=50) {
  if (!Number.isInteger(limit) || limit < 1 || limit > 1000) throw Error("Expected 1 to 1000 lookups");
  const {planId, totals, tasks} = readPlan(path.join(directory,"plan.json"));
  const file = path.join(directory,"progress.json");
  const state = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file)) :
    {planId,queued:tasks.length,checked:0,matched:0,fullYear:0,priceDays:0,regions:totals};
  if (state.planId !== planId) throw Error("Plan changed. Reconcile the previous progress first.");
  const pending = () => state.recheck?.length || state.checked < tasks.length;
  if (state.retryAt > Date.now() || !pending()) return state;
  const archives = new Map(), changed = new Set();
  const ends = Date.now()+minutes*60000;
  const save = () => {
    for (const region of changed) write(path.join(directory,region+".json"),archives.get(region));
    changed.clear();
    state.updated = new Date().toISOString();
    write(file,state);
  };
  let next = 0;
  try {
    for (let n=0; n<limit && pending() && Date.now()<ends; n++) {
      const {id,slug,region,skus} = tasks[state.recheck?.[0] ?? state.checked];
      const counts = state.regions[region];
      await wait(Math.max(0,next-Date.now()));
      next = Date.now()+delay;
      const html = await fetchPage(slug,region);
      if (html && !html.includes("price_history_data") && !html.includes("outAnalytics") &&
        !html.includes("Deku Deals")) throw Error("Unexpected chart response");
      const value = html && chart(html,region,skus,regions[region]);
      if (value) {
        const archive = path.join(directory,region+".json");
        if (!archives.has(region)) archives.set(region,fs.existsSync(archive) ?
          JSON.parse(fs.readFileSync(archive)) : {region,products:{}});
        const data = archives.get(region);
        if (data.region !== region) throw Error("Archive country changed");
        const {sku, platform, low, series} = value;
        const old = data.products[sku];
        if (!old || old.id === id) {
          data.products[sku] = {id, platform, low, runs:encode(series)};
          changed.add(region);
          counts.matched = (counts.matched||0)+1;
          state.matched++;
          state.priceDays+=series.length;
          if (series.length === 365) {
            state.fullYear++;
            counts.fullYear = (counts.fullYear||0)+1;
          }
        }
      }
      if (state.recheck?.length) state.recheck.shift();
      else {
        state.checked++;
        counts.checked = (counts.checked||0)+1;
      }
      delete state.retryAt;
      if ((n+1) % 35 === 0) {
        save();
        console.log(state.checked,"checked,",state.matched,"verified,",state.fullYear,"full years");
      }
    }
  } catch (error) {
    // An error is never a missing chart. Leave the cursor on this exact SKU.
    const cooldown = [403,429].includes(error.status) ? 86400000 : 3600000;
    state.retryAt = Math.max(Date.now()+cooldown,error.retryAt||0);
    throw error;
  } finally { save(); }
  return state;
}

if (require.main === module) run(process.argv[2] || "backfill",Number(process.argv[3] || 900))
  .then(state=>console.log(state.checked,"of",state.queued,"checked,",state.matched,"verified"))
  .catch(e=>{console.error(e.message);process.exitCode=1;});
module.exports = {run,encode,readPlan,extend};
