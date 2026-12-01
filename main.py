#!/usr/bin/env python3
import argparse
import html
import re
import sys
import time
import requests

BASE = "https://fragment.com"

METHODS = [
    {
        "id": "stars_gift",
        "referer": "/stars/buy?quantity=50",
        "body": lambda u: {
            "query": u,
            "quantity": "",
            "method": "searchStarsRecipient",
        },
    },
    {
        "id": "premium_gift",
        "referer": "/premium/gift",
        "body": lambda u: {
            "query": u,
            "months": "12",
            "method": "searchPremiumGiftRecipient",
        },
    },
    {
        "id": "stars_giveaway",
        "referer": "/stars/giveaway?stars=500",
        "body": lambda u: {
            "query": u,
            "method": "searchStarsGiveawayRecipient",
        },
    },
    {
        "id": "premium_giveaway",
        "referer": "/premium/giveaway",
        "body": lambda u: {
            "query": u,
            "quantity": "",
            "months": "12",
            "method": "searchPremiumGiveawayRecipient",
        },
    },
    {
        "id": "nft_transfer",
        "referer": "/gifts",
        "body": lambda u: {
            "query": u,
            "method": "searchNftTransferRecipient",
        },
    },
]

HEADERS_TEMPLATE = {
    "accept": "application/json, text/javascript, */*; q=0.01",
    "accept-language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
    "origin": BASE,
    "priority": "u=1, i",
    "sec-ch-ua": '"Not;A=Brand";v="8", "Chromium";v="150", "Google Chrome";v="150"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36",
    "x-requested-with": "XMLHttpRequest",
}

MSG_ASSIGNED_USER_OR_CHANNEL = "please enter a username assigned to a user or channel"
MSG_ASSIGNED_USER = "please enter a username assigned to a user"
MSG_ASSIGNED_CHANNEL = "please enter a username assigned to a channel"
MSG_NOT_FOUND_USER = "no telegram users found"
MSG_NOT_FOUND_CHANNEL = "no telegram channels found"
MSG_PREMIUM_ALREADY = "already subscribed to telegram premium"
MSG_NO_STARS = "can't gift telegram stars"
MSG_NO_NFT = "can't transfer"

SESSION_ERROR_MESSAGES = (
    "bad request",
    "access denied",
    "invalid method",
    "too many requests",
)


def normalize_username(raw):
    u = raw.strip()
    u = re.sub(r"^https?://(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/", "", u, flags=re.IGNORECASE)
    u = re.sub(r"^(?:t\.me|telegram\.me|telegram\.dog)/", "", u, flags=re.IGNORECASE)
    u = u.split("?", 1)[0].split("/", 1)[0]
    return u.lstrip("@").strip().lower()


def parse_ajinit(page_html):
    aj_match = re.search(r"ajInit\(\s*(\{.*?\})\s*\)", page_html, re.DOTALL)
    scope = aj_match.group(1) if aj_match else page_html

    m = re.search(r'"apiUrl":"([^"]+)"', scope)
    if not m and aj_match:
        m = re.search(r'"apiUrl":"([^"]+)"', page_html)
    if not m:
        return None, None
    ver_m = re.search(r'"version":(\d+)', scope)
    return (ver_m.group(1) if ver_m else "?"), m.group(1).replace("\\/", "/")


def extract_dc(photo):
    m = re.search(r"cdn(\d+)\.telesco\.pe", photo or "")
    return m.group(1) if m else "?"


def has_avatar(photo):
    if not photo:
        return False
    return "data:image/svg+xml" not in photo


def init_session():
    s = requests.Session()
    s.headers.update(
        {
            "user-agent": HEADERS_TEMPLATE["user-agent"],
            "accept-language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        }
    )
    r = s.get(BASE, timeout=15)
    r.raise_for_status()
    version, api_url = parse_ajinit(r.text)
    if not api_url:
        raise RuntimeError("Failed to parse API URL from fragment.com")
    return s, version, api_url


def check_username(session, api_url, username):
    results = {}
    for m in METHODS:
        headers = {**HEADERS_TEMPLATE, "referer": f"{BASE}{m['referer']}"}
        try:
            r = session.post(
                f"{BASE}{api_url}",
                headers=headers,
                data=m["body"](username),
                timeout=15,
            )
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict):
                results[m["id"]] = {"_error": "Unexpected non-object JSON response"}
            else:
                results[m["id"]] = data
        except Exception as e:
            results[m["id"]] = {"_error": str(e)}
    return results


def is_valid_method_response(data):
    if not isinstance(data, dict) or "_error" in data:
        return False
    if data.get("found"):
        return True
    err = (data.get("error") or "").strip().lower()
    if not err:
        return False
    if any(msg in err for msg in SESSION_ERROR_MESSAGES):
        return False
    return (
        MSG_NOT_FOUND_USER in err
        or MSG_NOT_FOUND_CHANNEL in err
        or MSG_ASSIGNED_USER_OR_CHANNEL in err
        or MSG_ASSIGNED_USER in err
        or MSG_ASSIGNED_CHANNEL in err
        or MSG_PREMIUM_ALREADY in err
        or MSG_NO_STARS in err
        or MSG_NO_NFT in err
        or "can't " in err
        or "cannot " in err
    )


def needs_session_refresh(results):
    if not results:
        return True
    valid_count = 0
    for data in results.values():
        if not isinstance(data, dict):
            continue
        err = (data.get("error") or "").strip().lower()
        if "bad request" in err:
            return True
        if is_valid_method_response(data):
            valid_count += 1
    return valid_count == 0


def check_fragment_page(session, username):
    try:
        r = session.get(
            f"{BASE}/username/{username.lower()}",
            headers={"user-agent": HEADERS_TEMPLATE["user-agent"]},
            allow_redirects=True,
            timeout=15,
        )
        r.raise_for_status()
        page_html = r.text
        if "?query=" in r.url:
            return "Unavailable", ""

        sec = re.search(r"tm-section-header-status[^>]*>([^<]+)", page_html)
        status = html.unescape(sec.group(1)).strip() if sec else ""

        idx = page_html.find("tm-section-bid-info")
        bid_section = page_html[idx : idx + 2500] if idx >= 0 else ""

        price_m = re.search(r"icon-before icon-ton[^>]*>([0-9,.]+)", bid_section)
        raw_price = f"{price_m.group(1)} TON" if price_m else ""
        pur_m = re.search(r"Purchased on[^>]*>([^<]+)", page_html)
        pur_date = html.unescape(pur_m.group(1)).strip() if pur_m else ""

        if status == "BANNED":
            if raw_price or pur_date:
                parts = ["Banned, was Sold"]
                if raw_price:
                    parts.append(f"for {raw_price}")
                if pur_date:
                    parts.append(f"on {pur_date}")
                return " ".join(parts), raw_price
            return "Banned", ""

        if status == "Sold":
            parts = ["Sold"]
            if raw_price:
                parts.append(f"for {raw_price}")
            if pur_date:
                parts.append(f"on {pur_date}")
            return " ".join(parts), raw_price

        if status == "On auction":
            if raw_price:
                return f"On auction, Bid: {raw_price}", raw_price
            return "On auction", ""

        if status == "For sale":
            if raw_price:
                return f"For sale, Price: {raw_price}", raw_price
            return "For sale", ""

        if status == "Available":
            if raw_price:
                return f"Available, Min bid: {raw_price}", raw_price
            return "Available", ""

        return "-", ""
    except Exception:
        return "-", ""


def analyze(results):
    name = "-"
    dc = "?"
    avatar = False
    premium = False
    exists = False
    stars_ok = False
    premium_ok = False
    nft_ok = False

    user_found = False
    giveaway_found = False
    not_user_signals = 0
    not_channel_signals = 0
    nft_rejected_type = False
    valid_responses = 0

    for mid, data in results.items():
        if not isinstance(data, dict) or "_error" in data:
            continue

        err = (data.get("error") or "").strip().lower()
        found = data.get("found")

        if any(msg in err for msg in SESSION_ERROR_MESSAGES):
            continue

        if found and isinstance(found, dict):
            valid_responses += 1
            exists = True
            n = found.get("name")
            if n:
                name = html.unescape(str(n))
            photo = found.get("photo", "")
            if photo:
                d = extract_dc(photo)
                if d != "?":
                    dc = d
                if has_avatar(photo):
                    avatar = True

            if mid in ("stars_gift", "premium_gift"):
                user_found = True
            elif mid in ("stars_giveaway", "premium_giveaway"):
                giveaway_found = True

            if mid == "stars_gift":
                stars_ok = True
            elif mid == "premium_gift":
                premium_ok = True
            elif mid == "nft_transfer":
                nft_ok = True
            continue

        if not err:
            continue

        if MSG_NOT_FOUND_USER in err or MSG_NOT_FOUND_CHANNEL in err:
            valid_responses += 1
            continue

        # Check the longer "user or channel" message BEFORE "user" / "channel"!
        if MSG_ASSIGNED_USER_OR_CHANNEL in err:
            valid_responses += 1
            exists = True
            nft_rejected_type = True
        elif MSG_ASSIGNED_CHANNEL in err:
            valid_responses += 1
            exists = True
            not_channel_signals += 1
        elif MSG_ASSIGNED_USER in err:
            valid_responses += 1
            exists = True
            not_user_signals += 1
        elif MSG_PREMIUM_ALREADY in err:
            valid_responses += 1
            exists = True
            premium = True
            user_found = True
        elif MSG_NO_STARS in err:
            valid_responses += 1
            exists = True
            user_found = True
        elif MSG_NO_NFT in err or "can't " in err or "cannot " in err:
            valid_responses += 1
            exists = True

    is_bot = (
        exists
        and not user_found
        and not giveaway_found
        and not_user_signals > 0
        and not_channel_signals > 0
    )
    is_group = (
        exists
        and not is_bot
        and not user_found
        and giveaway_found
        and nft_rejected_type
    )
    is_channel = (
        exists
        and not is_bot
        and not is_group
        and (giveaway_found or (not user_found and not_user_signals > not_channel_signals))
    )

    return {
        "exists": exists,
        "name": name,
        "dc": dc,
        "avatar": avatar,
        "is_channel": is_channel,
        "is_group": is_group,
        "is_bot": is_bot,
        "premium": premium,
        "stars_ok": stars_ok,
        "premium_ok": premium_ok,
        "nft_ok": nft_ok,
        "market": "-",
        "market_price": "",
        "_valid_responses": valid_responses,
    }


def _fit(text, width):
    text = str(text)
    if len(text) <= width:
        return text
    return text[: max(0, width - 3)] + "..."


def print_result(username, info):
    s = "Taken" if info["exists"] else "Available"
    is_bot = info.get("is_bot", False)
    is_group = info.get("is_group", False)
    is_channel = info.get("is_channel", False)
    ca = "YES" if info["exists"] and is_channel and not is_bot and not is_group else "NO"
    gr = "YES" if info["exists"] and is_group else "NO"
    us = "YES" if info["exists"] and not is_channel and not is_group and not is_bot else "NO"
    bt = "YES" if is_bot else "NO"
    pr = "YES" if info["premium"] else "NO"
    st = "YES" if info["stars_ok"] else ("BLOCK" if info["exists"] else "NO")
    pg = "YES" if info["premium_ok"] else ("BLOCK" if info["exists"] else "NO")
    nf = "YES" if info.get("nft_ok") else ("BLOCK" if info["exists"] else "NO")
    av = "YES" if info["avatar"] else "NO"

    label_w = 10
    val_w = 46
    full = "+" + "-" * (label_w + val_w + 5) + "+"
    mid = "+" + "-" * (label_w + 2) + "+" + "-" * (val_w + 2) + "+"

    def row(label, val):
        print(f"| {label:<{label_w}} | {_fit(val, val_w):<{val_w}} |")

    print(full)
    print(f"| {_fit('@' + username, label_w + val_w + 3):<{label_w + val_w + 3}} |")
    print(mid)
    row("Status", s)
    row("Name", info["name"])
    row("DC", info["dc"])
    row("Avatar", av)
    row("Channel", ca)
    row("Group", gr)
    row("User", us)
    if is_bot:
        row("Bot", bt)
    row("Premium", pr)
    row("Stars", st)
    row("Prem.Gift", pg)
    row("NFT", nf)
    if info["market"] != "-":
        row("Market", info["market"])
    print(mid)


def print_table(results_list):
    print()
    cols = [
        ("Username", 20),
        ("Status", 9),
        ("Name", 20),
        ("DC", 4),
        ("Avatar", 7),
        ("Channel", 8),
        ("Group", 6),
        ("User", 5),
        ("Bot", 4),
        ("Premium", 8),
        ("Stars", 6),
        ("Prem", 6),
        ("NFT", 6),
        ("Market", 24),
    ]
    sep = "+" + "+".join("-" * w for _, w in cols) + "+"
    header = "|" + "|".join(f"{title:>{w}}" for title, w in cols) + "|"
    print(sep)
    print(header)
    print(sep)
    for username, info in results_list:
        st = "Taken" if info["exists"] else "Available"
        is_bot = info.get("is_bot", False)
        is_group = info.get("is_group", False)
        is_channel = info.get("is_channel", False)
        ch = "YES" if info["exists"] and is_channel and not is_bot and not is_group else "NO"
        gr = "YES" if info["exists"] and is_group else "NO"
        us = "YES" if info["exists"] and not is_channel and not is_group and not is_bot else "NO"
        bt = "YES" if is_bot else "NO"
        pr = "YES" if info["premium"] else "NO"
        av = "YES" if info["avatar"] else "NO"
        sg = "YES" if info["stars_ok"] else ("BLOCK" if info["exists"] else "NO")
        pg = "YES" if info["premium_ok"] else ("BLOCK" if info["exists"] else "NO")
        nf = "YES" if info.get("nft_ok") else ("BLOCK" if info["exists"] else "NO")
        mk = info["market"] if info["market"] != "-" else ""
        values = [
            _fit(username, 20),
            st,
            _fit(info["name"], 20),
            info["dc"],
            av,
            ch,
            gr,
            us,
            bt,
            pr,
            sg,
            pg,
            nf,
            _fit(mk, 24),
        ]
        line = "|" + "|".join(f"{val:>{w}}" for val, (_, w) in zip(values, cols)) + "|"
        print(line)
    print(sep)


def read_usernames(path):
    with open(path, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def check_full(session, version, api_url, username):
    results = check_username(session, api_url, username)
    if needs_session_refresh(results):
        session, version, api_url = init_session()
        results = check_username(session, api_url, username)
    if needs_session_refresh(results):
        raise RuntimeError(f"Failed to check @{username}: Fragment API returned no valid responses")
    info = analyze(results)
    info.pop("_valid_responses", None)
    info["market"], info["market_price"] = check_fragment_page(session, username)
    return session, version, api_url, info


def main():
    parser = argparse.ArgumentParser(
        description="Telegram Username Checker via fragment.com"
    )
    parser.add_argument(
        "usernames", nargs="*", help="Username(s) to check (with or without @)"
    )
    parser.add_argument("-f", "--file", help="File with usernames (one per line)")
    parser.add_argument(
        "-d", "--delay", type=float, default=0.5, help="Delay between checks in seconds"
    )
    args = parser.parse_args()

    usernames = []
    if args.file:
        usernames.extend(read_usernames(args.file))
    if args.usernames:
        usernames.extend(args.usernames)

    print("Telegram Username Checker No Rate Limits by @glebxdlol")
    print()
    print("[*] Initializing session with fragment.com...")
    try:
        session, version, api_url = init_session()
    except Exception as e:
        print(f"[-] {e}")
        sys.exit(1)
    print(f"[*] API URL: {api_url} (v{version})\n")

    if usernames:
        usernames = [u for u in (normalize_username(x) for x in usernames) if u]
        print(f"[*] Checking {len(usernames)} username(s)...\n")
        results_list = []
        for i, username in enumerate(usernames):
            if i > 0 and args.delay:
                time.sleep(args.delay)
            print(f"[{i + 1}/{len(usernames)}] Checking @{username}...")
            try:
                session, version, api_url, info = check_full(
                    session, version, api_url, username
                )
            except Exception as e:
                print(f"[-] Error checking @{username}: {e}\n")
                continue
            results_list.append((username, info))
            print_result(username, info)
            print()

        if len(results_list) > 1:
            print_table(results_list)
            total = len(results_list)
            taken = sum(1 for _, info in results_list if info["exists"])
            free = total - taken
            print(f"\nTotal: {total} | Taken: {taken} | Available: {free}")
    else:
        print("Interactive mode. Enter usernames (Ctrl+C to exit).\n")
        try:
            while True:
                raw = input("> ").strip()
                if not raw:
                    continue
                username = normalize_username(raw)
                if not username:
                    continue
                try:
                    session, version, api_url, info = check_full(
                        session, version, api_url, username
                    )
                except Exception as e:
                    print(f"[-] Error checking @{username}: {e}\n")
                    continue
                print_result(username, info)
                print()
        except (KeyboardInterrupt, EOFError):
            print("\nBye.")


if __name__ == "__main__":
    main()
