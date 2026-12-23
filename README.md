# Store Lens regional game data

Store Lens can download public PlayStation Store price summaries and Metascores here. This independent project has no affiliation with Sony, Deku Deals or Metacritic. The feeds start empty. Coverage depends on voluntary submissions, and prices can be missing or inaccurate.

## Using the feed

In the extension, open **Local database**, select the country that matches your PlayStation Store and choose **Load snapshot**. No GitHub account is needed to read the data. Each country has its own file under `regions/`. Older clients can use [store-lens.json](store-lens.json).

## Optional contributions

1. [Fork this repository](https://github.com/FrankieJLyons/store-lens-data/fork) to your personal GitHub account. Keep the name `store-lens-data` and the default branch `main`. Leave Actions disabled in the fork. The upstream owner can use the original repository.
2. [Create a fine-grained token](https://github.com/settings/personal-access-tokens/new) limited to **Only select repositories** and that one data repository. Give it **Contents** read and write, with no additional permissions beyond the required metadata access. Set an expiration date. Never paste a token in a commit, issue, chat or pull request.
3. In the Store Lens extension options, choose one country, enter that token, read the disclosure and explicitly enable contributions. The extension stores the token in this browser profile and uses it only on api.github.com. It writes one encrypted file, `store-lens-contribution.json`, in your repository. Refreshes run while your browser is open. An expired token must be replaced by disconnecting and reconnecting.
4. **Stop sharing** cancels future sends and clears the local credential. Revoke the token on GitHub as well. If you want to stop the publisher from reading a prior submission, remove the contribution file from your fork or delete the fork. Previously published data and commit history may persist.

## Privacy and reliability

Sharing starts off. Only fresh local matches checked after opt-in in the selected country are eligible. This includes automatic refreshes of previously saved games. The contribution includes country, product ID, platform, currency, dates, number of observed days, 365-day average, inferred all-time sale low and Metascore when available. It excludes titles, URLs, lists, search terms, account details and imported records. Game selections can reveal personal interests.

Fork ownership, commit timing, file size and ciphertext are public. The upstream maintainers control the decryption workflow and can access submitted metrics. Published files contain game data without account fields. A small number of contributors or an unusual game selection can still make associations possible. Only contribute data you have permission to share.

A scheduled GitHub Actions workflow reads submissions every six hours. It never runs code from forks. It validates the format, dates, region, currency, product identifiers and value ranges. The newest date wins for each storefront and product. For conflicting same-day reports, the most common exact observation wins. Ties leave the previous result unchanged. A single uncontested report can be published. Validation does not establish that a report is true. Records age out of the current feed after seven days. The combined legacy feed is limited to 60,000 recent records. Use regional files for full coverage.

Data is community supplied. Verify prices and editions on the PlayStation Store before buying.
