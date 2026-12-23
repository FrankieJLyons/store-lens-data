"""Shared request budgets for daily archive search, download and verification."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import time
from urllib.parse import urlsplit

HEADERS = {"User-Agent": "Store-Lens-source-discovery/2.0 (+https://addons.mozilla.org/en-US/firefox/addon/ps-store-lens/)"}
CAPS = {"github": 38, "kaggle": 8, "huggingface": 8, "datacite": 2, "zenodo": 14,
        "figshare": 8, "honestlyranked": 2, "leonidabay": 2, "leonidalab": 2, "sony": 4}
GROUPS = {"api.github.com": "github", "raw.githubusercontent.com": "github",
          "www.kaggle.com":"kaggle", "api.kaggle.com":"kaggle", "storage.googleapis.com":"kaggle",
          "huggingface.co":"huggingface", "api.datacite.org":"datacite", "zenodo.org":"zenodo",
          "api.figshare.com":"figshare", "ndownloader.figshare.com":"figshare",
          "www.honestlyranked.com":"honestlyranked", "leonidabay.com":"leonidabay",
          "leonidalab.com":"leonidalab", "store.playstation.com":"sony"}


class Paused(OSError):
    pass


def clean(state, now):
    if not isinstance(state,dict):
        raise ValueError("Invalid budget")
    current = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    result = {"date":current, "counts":{}, "until":{}}
    for group in CAPS:
        count = state.get("counts",{}).get(group,0)
        until = state.get("until",{}).get(group,0)
        if type(count) is not int or count < 0 or count > CAPS[group] or type(until) is not int:
            raise ValueError("Invalid provider state")
        if state.get("date") == current and count:
            result["counts"][group] = count
        if until > now:
            result["until"][group] = until
    return result


class Budget:
    def __init__(self):
        self.reset({})

    def reset(self, state):
        self.state = clean(state, time.time())
        self.started = {}

    def load(self, path):
        self.reset(json.loads(path.read_text()) if path.exists() else {})

    def start(self, url, gap=2):
        group = GROUPS[urlsplit(url).hostname]
        counts = self.state["counts"]
        delay = self.state["until"].get(group,0) - time.time()
        if counts.get(group,0) >= CAPS[group] or delay > 70:
            raise Paused(group)
        if delay > 0:
            time.sleep(delay+1)
        if group in self.started:
            time.sleep(max(0, self.started[group]+gap-time.monotonic()))
        self.started[group] = time.monotonic()
        counts[group] = counts.get(group,0)+1
        return group

    def observe(self, group, status, headers):
        headers = {k.lower():str(v) for k,v in headers.items()}
        now = int(time.time())
        pause = now + 86400 if status in (403,429,503) else 0
        retry = headers.get("retry-after")
        if retry:
            try:
                until = now + int(retry) if retry.isdecimal() else int(parsedate_to_datetime(retry).timestamp())
                pause = max(pause, until)
            except (ValueError,TypeError,OverflowError):
                pause = max(pause,now+86400)
        for prefix in ("x-ratelimit-", "ratelimit-"):
            try:
                remaining = int(headers[prefix+"remaining"])
                limit = int(headers.get(prefix+"limit",0))
                if remaining <= max(1,limit/10):
                    value = int(headers.get(prefix+"reset",0))
                    until = value if value > 1_000_000_000 else now + value
                    pause = max(pause, until + 60 if until > now else now+86400)
            except (KeyError, ValueError):
                pass
        if pause > now:
            self.state["until"][group] = max(pause,self.state["until"].get(group,0))


budget = Budget()
