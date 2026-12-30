"""Clash Royale pro tracker: posts to Discord when you face a pro or top-ranked player."""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# ---------- EDIT HERE ----------
# Players you are sure about: "TAG": "Name". A tag match is certain.
KNOWN_TAGS = {
    # "ABC123": "Example Pro",
}
# Names can be copied by anyone, so a name-only match is sent as "possible".
FAMOUS_NAMES = [
    "Mohamed Light", "Ryley", "Mugi", "SandBox", "LucasXGamer", "RemiEli",
    "Surgical Goblin", "SergioRamos", "Samuel Bassotto", "KickAsh",
    "SirTagCR", "Jynxzi",
]
# -------------------------------

API = os.environ.get("CR_API_BASE", "https://proxy.royaleapi.dev/v1")
TOP_RANK = int(os.environ.get("TOP_RANK", "1000"))
STATE_FILE = "state.json"
UA = "cr-pro-tracker/1.0"


def clean_tag(tag):
    return (tag or "").strip().lstrip("#").upper()


def norm(name):
    return re.sub(r"[\W_]+", "", (name or "").casefold())


def request(url, headers, body=None):
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **headers})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if attempt < 3 and (e.code == 429 or e.code >= 500):
                try:
                    wait = float(e.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0
                time.sleep(min(max(wait, 2 ** attempt), 30))
                continue
            raise
        except urllib.error.URLError:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def api(path):
    return request(API + path, {"Authorization": "Bearer " + os.environ["CR_API_KEY"].strip()})


def discord(content):
    request(os.environ["DISCORD_WEBHOOK_URL"].strip(), {"Content-Type": "application/json"},
            {"content": content[:1900], "allowed_mentions": {"parse": []}})


def load_leaderboard(today=None):
    """Final ranking of the newest finished Ranked season available: {tag: rank}."""
    month = (today or dt.datetime.now(dt.timezone.utc).date()).replace(day=1)
    for _ in range(4):
        season = month.strftime("%Y-%m")
        try:
            data = api(f"/locations/global/pathoflegend/{season}/rankings/players?limit={TOP_RANK}")
            ranks = {clean_tag(p["tag"]): p["rank"] for p in (data or {}).get("items", [])
                     if p.get("rank", TOP_RANK + 1) <= TOP_RANK}
            if ranks:
                return ranks, season
        except urllib.error.HTTPError as e:
            if e.code not in (400, 404):
                raise
        month = (month - dt.timedelta(days=1)).replace(day=1)
    return {}, None


def reasons_for(opp, ranks, season):
    tag, out = clean_tag(opp.get("tag")), []
    if tag in {clean_tag(t) for t in KNOWN_TAGS}:
        name = next(n for t, n in KNOWN_TAGS.items() if clean_tag(t) == tag)
        out.append(f"✅ Confirmed: {name}")
    if tag in ranks:
        out.append(f"🏆 Finished #{ranks[tag]} in the world ({season} season)")
    live = opp.get("globalRank")
    if live and live <= TOP_RANK:
        out.append(f"🌍 Global rank #{live}")
    if norm(opp.get("name")) in {norm(n) for n in FAMOUS_NAMES} and not out:
        out.append("❓ Possible: same name as a famous player, tag not confirmed")
    elif norm(opp.get("name")) in {norm(n) for n in FAMOUS_NAMES}:
        out.append("⭐ Name matches a famous player")
    return out


def esc(text):
    return re.sub(r"([\\*_~`|>\[\]()#])", r"\\\1", text or "?")


def message(battle, opp, reasons):
    mine = battle["team"][0].get("crowns", 0)
    theirs = battle["opponent"][0].get("crowns", 0)
    result = "won 🎉" if mine > theirs else "lost" if mine < theirs else "drew"
    when = dt.datetime.strptime(battle["battleTime"], "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=dt.timezone.utc)
    mode = (battle.get("gameMode") or {}).get("name") or battle.get("type", "Battle")
    tag = clean_tag(opp.get("tag"))
    deck = ", ".join(c.get("name", "?") for c in opp.get("cards", []))
    return "\n".join([
        f"⚔️ **You played {esc(opp.get('name'))}** and {result} {mine}–{theirs}",
        *reasons,
        f"Mode: {esc(mode)} · <t:{int(when.timestamp())}:R>",
        f"Their deck: {deck or 'not available'}",
        f"<https://royaleapi.com/player/{tag}>",
    ])


def battle_key(b):
    return b["battleTime"] + "|" + ",".join(sorted(clean_tag(o.get("tag")) for o in b.get("opponent", [])))


def main():
    missing = [k for k in ("CR_API_KEY", "DISCORD_WEBHOOK_URL", "PLAYER_TAG") if not os.environ.get(k, "").strip()]
    if missing:
        sys.exit("Missing setting(s): " + ", ".join(missing))
    first_run = not os.path.exists(STATE_FILE)
    seen = []
    if not first_run:
        with open(STATE_FILE) as f:
            seen = json.load(f)["seen"]

    me = clean_tag(os.environ["PLAYER_TAG"])
    try:
        battles = api(f"/players/{urllib.parse.quote('#' + me)}/battlelog") or []
    except urllib.error.HTTPError as e:
        hint = {403: "API key rejected. Create it with allowed IP 45.79.218.79.",
                404: "Player tag not found."}.get(e.code, "Clash Royale API error.")
        sys.exit(f"HTTP {e.code}: {hint}")

    if first_run:
        discord(f"✅ Pro tracker connected for #{me}. Checking your last {len(battles)} battles now.")
    new = [b for b in reversed(battles) if battle_key(b) not in seen]
    ranks, season = load_leaderboard() if new else ({}, None)
    if new:
        print(f"Leaderboard: {len(ranks)} players, season {season}")
    sent = 0
    try:
        for b in new:
            for opp in b.get("opponent", []):
                why = reasons_for(opp, ranks, season)
                if opp.get("tag") and why:
                    discord(message(b, opp, why))
                    sent += 1
                    time.sleep(1)
            seen.append(battle_key(b))
    finally:
        # Saved even after an error, so alerts already sent are not repeated.
        if new or first_run:
            with open(STATE_FILE, "w") as f:
                json.dump({"seen": seen[-200:]}, f, indent=0)
    print(f"{len(new)} new battles, {sent} alerts")


if __name__ == "__main__":
    main()
