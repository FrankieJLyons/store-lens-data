// Public, unfiltered Store grid. No accounts, personalized offers or cookies.
const fs = require("node:fs");
const path = require("node:path");
const { setTimeout: wait } = require("node:timers/promises");
const locales = "en-gb en-us ja-jp fr-fr pt-br de-de en-ca en-au es-es it-it en-ie nl-nl pl-pl en-nz es-mx en-za en-sg en-my en-th de-at nl-be de-ch en-cy en-cz da-dk fi-fi en-gr en-hr fr-lu en-mt no-no pt-pt sv-se en-si en-sk".split(" ");
const browse = "28c9c2b2-cecc-415c-9a08-482a605cb104";
const persistedQuery = { version: 1, sha256Hash: "88c0b9a1273c6d320c51cd73e390924e21ae28bf09f01cde8b84b1034b16cd03" };
const size = 1000;

async function get(locale, offset) {
  const url = new URL("https://web.np.playstation.com/api/graphql/v1//op");
  url.searchParams.set("operationName", "categoryGridRetrieve");
  url.searchParams.set("variables", JSON.stringify({ id: browse, pageArgs: { size, offset }, sortBy: null,
    filterBy: [], facetOptions: [], maxResults: null }));
  url.searchParams.set("extensions", JSON.stringify({ persistedQuery }));
  const r = await fetch(url, { credentials: "omit", redirect: "error", signal: AbortSignal.timeout(45000),
    headers: { "content-type": "application/json", "x-psn-store-locale-override": Intl.getCanonicalLocales(locale)[0] } });
  if (!r.ok) throw Error("Store returned " + r.status + " for " + locale);
  const {data, errors} = await r.json();
  const x = data?.categoryGridRetrieve;
  const total = x?.pageInfo?.totalCount;
  if (x?.id !== browse || x?.pageInfo?.offset !== offset || !Number.isInteger(total) ||
    !x.concepts?.length || x.concepts.length !== Math.min(size, total - offset)) throw Error("Incomplete " + locale + " page " + offset +
      " " + JSON.stringify([x?.id, total, x?.concepts?.length, errors?.[0]?.message]));
  const rows = x.concepts.map(({ id, name, products, media, price }) => {
    if (!/^\d+$/.test(id) || !name) throw Error("Unexpected listing in " + locale);
    const art = media?.find(m => m.role === "MASTER" && m.type === "IMAGE")?.url;
    return [id, name, products?.map(p => p.id) || [],
      art?.startsWith("https://image.api.playstation.com/") ? art.split("?")[0] : null,
      price?.isExclusive || price?.isTiedToSubscription || price?.includesBundleOffer
        ? null : price?.discountedPrice || price?.basePrice || null,
      Boolean(price?.discountedPrice && /^-\d+%/.test(price.discountText)),
      price?.isFree === true];
  });
  return { locale, total, offset, rows, at: Date.now() };
}

async function main(dir, only) {
  fs.mkdirSync(dir, {recursive:true});
  for (const locale of only.length ? only : locales) {
    for (let offset = 0, total = Infinity; offset < total; offset += size) {
      const file = path.join(dir, locale + "-" + offset + ".json");
      if (fs.existsSync(file)) { total = JSON.parse(fs.readFileSync(file, "utf8")).total; continue; }
      const start = Date.now();
      const page = await get(locale, offset);
      total = page.total;
      fs.writeFileSync(file, JSON.stringify(page));
      console.log(locale, offset + page.rows.length, "/", total, Date.now() - start, "ms");
      await wait(Math.max(100, 1600 - (Date.now() - start)));
    }
  }
}
if (require.main === module) main(process.argv[2], process.argv.slice(3)).catch(e => { console.error(e); process.exitCode = 1; });
module.exports = { locales, browse, size, get };
