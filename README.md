# Store Lens regional game data

Store Lens publishes community reports of PlayStation Store price summaries and Metascores in 35 countries. It is an independent project. Coverage depends on voluntary submissions. Check the current offer and edition on the Store before buying.

## Optional sharing

In Store Lens 1.4 or later, open the extension icon and tick **Share game data automatically**. Untick it at any time to stop future uploads and clear unsent batches. No account, fork, personal token or manual export is required.

The extension only contributes local matches checked after consent, including refreshes of previously saved games in supported storefronts. It checks for the first batch after 15 minutes, checks hourly until it has matches and then contributes daily while the browser is running. It retries interrupted transfers.

Users upgrading from 1.3 must opt in again. The extension removes its saved GitHub token. The publisher no longer reads forks. If you previously created a token, [revoke it on GitHub](https://github.com/settings/personal-access-tokens). Any files you previously published in your own fork can remain there.

## Download regional prices

Open **Community prices** in the extension, select a country matching the Store you browse and choose **Load snapshot**. Downloads are independent of sharing. Each country has its own file under [regions](regions). Older clients can use [store-lens.json](store-lens.json).

## Privacy and reliability

The extension encrypts each batch before sending it to the [submission service](https://store-lens-collector.frankiejlyons.chatgpt.site/). Reports include product ID, country, currency, platform, observation dates, price history day count, average price, sale low and Metascore when available. They exclude your account details, searches, filters, titles, URLs, imported records and exact visit times.

Network providers receive ordinary connection information such as IP addresses. The service uses a daily code derived from the network address for rate limiting when available. Only the publisher can read the queued envelopes. The service expires envelopes after 48 hours and removes them on subsequent uploads or publisher reads. Maintainers control the decryption workflow. The public data contains no account names. Game selections can reveal interests, especially in small pools. Records can remain in repository history. Share only information you have permission to publish.

[GitHub Actions](https://github.com/FrankieJLyons/store-lens-data/actions/workflows/publish.yml) checks for updates every six hours. It validates reports and keeps the newest date for each country and product ID. For conflicting same-day reports, the most common exact observation wins. Ties leave the previous result unchanged. One uncontested report can be published. Reports are not independently verified. Records age out of the current feed after seven days. The combined legacy feed is limited to 60,000 recent records. Use regional files for full coverage.
