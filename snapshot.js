// Shared by the browser and the GitHub publisher. Only these metrics may leave a profile.
globalThis.StoreLensSnapshot = (() => {
  const regions = {
    at: "EUR", au: "AUD", be: "EUR", br: "BRL", ca: "CAD", ch: "CHF", cy: "EUR",
    cz: "CZK", de: "EUR", dk: "DKK", es: "EUR", fi: "EUR", fr: "EUR", gb: "GBP",
    gr: "EUR", hr: "EUR", ie: "EUR", it: "EUR", jp: "JPY", lu: "EUR", mt: "EUR",
    mx: "MXN", my: "MYR", nl: "EUR", no: "NOK", nz: "NZD", pl: "PLN", pt: "EUR",
    se: "SEK", sg: "SGD", si: "EUR", sk: "EUR", th: "THB", us: "USD", za: "ZAR",
  };
  const skuPattern = /^[A-Z0-9]{6}-[A-Z0-9]{9}_\d{2}-[A-Z0-9_]{16}$/;
  const format = "store-lens-1";
  const day = 86400000;
  const maxBytes = 16 * 1024 * 1024;
  const code = /^[a-z]{2}$/;
  function pack(records, now = Date.now()) {
    const rows = new Map();
    for (const { key, value } of records) {
      if (!value?.sku || !value.checkedAt || value.source || value.stale || value.status !== "ok") continue;
      if (value.average == null && value.score == null && value.low == null) continue;
      const { sku, currency, average, low, days, score, platform, asOf } = value;
      const region = key.slice(0, 2);
      const date = new Date(value.checkedAt).toISOString().slice(0, 10);
      if (now - Date.parse(date) > 7 * day || value.checkedAt > now) continue;
      const id = region + ":" + sku;
      if (rows.get(id)?.date > date) continue;
      rows.set(id, { region, sku, date, currency, average, low, days, score, platform, asOf });
    }
    const doc = { format, games: [...rows.values()] };
    if (doc.games.length > 60000 || JSON.stringify(doc).length > maxBytes) {
      throw Error("Snapshot exceeds 60,000 games or 16 MB.");
    }
    return doc;
  }

  function validDate(s) {
    return typeof s === "string" && /^\d{4}-\d\d-\d\d$/.test(s) && Number.isFinite(Date.parse(s))
      && new Date(s).toISOString().startsWith(s);
  }

  function unpack(text, now = Date.now()) {
    if (typeof text !== "string" || text.length > maxBytes) throw Error("Feed exceeds 16 MB.");
    const doc = JSON.parse(text);
    if (doc?.format !== format || !Array.isArray(doc.games) || doc.games.length > 60000) {
      throw Error("Expected a Store Lens snapshot with up to 60,000 games.");
    }
    const rows = new Map();
    for (const item of doc.games) {
      const { region, sku, date, currency, average, low, days, score, platform, asOf } = item;
      if (typeof region !== "string" || !code.test(region) || typeof sku !== "string"
        || !skuPattern.test(sku) || !validDate(date) || Date.parse(date) > now
        || (regions[region] && regions[region] !== currency)
        || typeof currency !== "string" || !/^[A-Z]{3}$/.test(currency)
        || typeof platform !== "string" || !/^ps[45](\+ps[45])?$/.test(platform)
        || (asOf != null && (!validDate(asOf) || asOf > date))
        || (score != null && (!Number.isInteger(score) || score < 0 || score > 100))
        || (days != null && (!Number.isInteger(days) || days < 0 || days > 365))
        || (average != null && !days) || [average, low].some(n => n != null && (!Number.isFinite(n) || n < 0 || n > 1e9))
        || [average, low, score].every(n => n == null)) throw Error("Invalid game in snapshot.");
      const key = region + ":p:" + sku;
      const checkedAt = Date.parse(date);
      if (now - checkedAt > 7 * day || rows.get(key)?.checkedAt >= checkedAt) continue;
      rows.set(key, { sku, currency, average, low, days, score, platform, asOf, checkedAt,
        status: "ok", source: "Shared snapshot" });
    }
    return rows;
  }

  // The automatic channel has its own deliberately smaller wire format.
  // No titles, URLs, scores, amounts, dates or browser identifiers.
  const hintFormat = "store-lens-hints-1";
  function hints(records) {
    const unique = new Map();
    for (const { key, value } of records) {
      const region = key.slice(0, 2), sku = value.sku;
      if (typeof sku !== "string" || !skuPattern.test(sku) || !Object.hasOwn(regions, region)
        || regions[region] !== value.currency || value.source || value.stale || value.status !== "ok") continue;
      unique.set(region + ":" + sku, { region, sku });
    }
    const games = [...unique].sort(([a],[b]) => a.localeCompare(b)).map(([, row]) => row);
    return { format: hintFormat, games };
  }
  return { regions, pack, unpack, maxBytes, format, hints, hintFormat, skuPattern };
})();
