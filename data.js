// Shared by the Chrome worker, Firefox background page and offline tests.
// Parse numeric data only. Remote scripts and markup never run in the extension.
globalThis.StoreLensData = (() => {
  const day = 86400000;
  const skuPattern = /^[A-Z0-9]{6}-[A-Z0-9]{9}_\d{2}-[A-Z0-9_]{16}$/;
  // Limit decoded response bytes, including compressed or chunked replies.
  async function boundedText(response, limit) {
    if (!response.body) throw Error("Empty provider response.");
    const reader = response.body.getReader(), decoder = new TextDecoder("utf-8", { fatal: true });
    let remaining = limit, text = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) return text + decoder.decode();
      remaining -= value.byteLength;
      if (remaining < 0) {
        await reader.cancel();
        throw Error("Provider response is too large.");
      }
      text += decoder.decode(value, {stream:true});
    }
  }
  // Some item URLs kept the original title after the game was renamed.
  // Aliases only locate a page. The listing must still match below.
  const aliases = new Map([
    ["baldurs-gate-3", "baldurs-gate-3-base-game"],
    ["efootball", "efootball-2022"],
    ["helldivers-2", "helldivers-ii"],
    ["overwatch", "overwatch-2"],
    ["phantom-blade-zero", "phantom-blade-0"],
  ]);

  function slug(text) {
    return text.toLowerCase().replace(/['’™®©]/g, "")
      .replace(/&/g, " and ").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  }

  function candidates(title) {
    // Drop trailing store platform tags, but keep edition and DLC qualifiers.
    const short = title.replace(/[™®©]/g, "").trim()
      .replace(/[\s(:–-]+(?:for\s+)?PS[45](?:\s*(?:&|\/|,|and|\+)\s*PS[45])?\)?$/i, "")
      .trim();
    const base = short.replace(/[\s:–-]+standard edition$/i, "");
    const names = [aliases.get(slug(base)) || "", base.normalize("NFD").replace(/\p{M}/gu, ""),
      short, base.replace(/[^\x00-\x7f]/g, ""), title];
    return [...new Set(names.map(slug).filter(Boolean))].slice(0, 3);
  }

  // Each row is a calendar date, a chart annotation and one daily price per
  // retailer. Ignore gaps, never turn untracked days into zero-price days.
  function summarize(rows, column, today, onSale, series) {
    const end = Math.floor(today / day);
    const history = new Map();
    for (const row of rows) {
      if (!Array.isArray(row) || !/^\d{4}-\d\d-\d\d$/.test(row[0])) continue;
      const date = Date.parse(row[0]) / day;
      const price = row[column];
      if (date <= end && Number.isFinite(price) && price >= 0 && price <= 1e9 &&
        new Date(date * day).toISOString().startsWith(row[0])) history.set(date, price);
    }

    // Past sales are inferred from a drop followed by a rise. A price
    // increase alone or a permanent reduction is not evidence of a sale.
    let sum = 0, days = 0, low = Infinity, high = 0, dip = Infinity;
    const dates = [...history.keys()].sort((a, b) => a - b);
    for (const date of dates) {
      const price = history.get(date);
      if (price > dip) low = dip;
      if (price < high) dip = Math.min(dip, price);
      high = Math.max(high, price);
      if (date > end - 365) {
        days++;
        sum += price;
        if (series) series.push([date, price]);
      }
    }
    const lastDate = dates.at(-1);
    if (history.size && onSale) low = Math.min(low, history.get(lastDate));
    return {
      average: days ? sum / days : null,
      low: Number.isFinite(low) ? low : null,
      days,
      asOf: history.size ? new Date(lastDate * day).toISOString().slice(0, 10) : null,
    };
  }

  function metacritic(html) {
    const badge = html.match(/<a\b[^>]*\bclass=["']metacritic["'][^>]*>\s*<span\b[^>]*>\s*(\d{1,3})\s*<\/span>/i);
    if (!badge || Number(badge[1]) > 100) return {};
    const link = badge[0].match(/href=["']?(https:\/\/www\.metacritic\.com\/game\/[a-z0-9-]+\/?)(?=["'\s>])/i);
    return { score: Number(badge[1]), review: link?.[1] };
  }

  function offersFor(html, region) {
    const offers = [];
    // The public page includes one JSON object per listing with its exact
    // country, currency, PSN product ID, edition name and supported platforms.
    const pattern = /outAnalytics\[['"]playstation_([a-z]{2}):([A-Z0-9_-]+)['"]\]\s*=\s*(\{[^\n<]+\})/g;
    for (const [, country, sku, json] of html.matchAll(pattern)) {
      if (country !== region || !skuPattern.test(sku)) continue;
      try {
        const { currency, items } = JSON.parse(json);
        const item = items[0];
        if (!/^[A-Z]{3}$/.test(currency) || item.item_variant !== "digital" ||
          typeof item.item_name !== "string" || !/^ps[45](\+ps[45])?$/.test(item.item_category)) continue;
        offers.push({
          sku, currency, name: item.item_name, platform: item.item_category,
          onSale: item.discount > 0,
        });
      } catch {
        // An unfamiliar listing must not override a valid match.
      }
    }
    return offers;
  }

  function prices(html, offer, today, series, offers = []) {
    const source = html.match(/<script\b[^>]*\bid=["']price_history_data["'][^>]*>([^<]+)<\/script>/i);
    if (!source) return {};
    const { headers, data } = JSON.parse(source[1]);
    const platforms = offer.platform.match(/ps[45]/g)?.sort().join();
    const columns = [];
    headers.forEach((name, index) => {
      if (!/^PlayStation Store(?: \([^)]+\))?$/.test(name) || /physical|plus|subscription/i.test(name)) return;
      const systems = name.toLowerCase().match(/ps[45]/g)?.sort().join();
      if (systems && systems !== platforms) return;
      if (offers.some(other => other.sku !== offer.sku && (!systems ||
          other.platform.match(/ps[45]/g).sort().join() === systems))) return;
      columns.push(index + 2);
    });
    // Old, discontinued listings may share a header with the current one.
    if (columns.length > 1) {
      const current = columns.filter(i => Number.isFinite(data.at(-1)?.[i]));
      if (current.length !== 1) return {};
      return summarize(data, current[0], today, offer.onSale, series);
    }
    return columns.length ? summarize(data, columns[0], today, offer.onSale, series) : {};
  }

  function chart(html, region, skus, currency, today = Date.now()) {
    const offers = offersFor(html, region);
    const eligible = offers.filter(o => skus.includes(o.sku) && o.currency === currency);
    const next = eligible.filter(o => o.platform.includes("ps5"));
    const chosen = eligible.length === 1 ? eligible[0] : next.length === 1 ? next[0] : null;
    if (!chosen) return null;
    const series = [];
    const summary = prices(html, chosen, today, series, offers);
    if (series.length < 2) return null;
    return {sku: chosen.sku, platform: chosen.platform, low: summary.low, series};
  }

  function parse(html, request, today = Date.now()) {
    const offers = offersFor(html, request.region);
    const names = candidates(request.title);
    const matches = offers.filter(o => request.sku ? o.sku === request.sku
      : candidates(o.name).some(name => names.includes(name)));
    // Concept tiles have no SKU. Prefer the PS5 edition for a cross-gen
    // listing, and leave genuinely ambiguous matches blank.
    const preferred = matches.filter(o => o.platform.includes("ps5"));
    const chosen = matches.length === 1 ? matches[0] : preferred.length === 1 ? preferred[0] : null;
    if (!chosen) return null;
    const result = {
      sku: chosen.sku, currency: chosen.currency, platform: chosen.platform, ...metacritic(html),
    };
    try {
      Object.assign(result, prices(html, chosen, today));
    } catch {
      // The Metascore is still useful if a price chart changes format.
    }
    return result;
  }

  return { candidates, parse, skuPattern, summarize, chart, boundedText };
})();
