"""Home Fix: a small single-page app with no build step.

  data.py       all hand-written guides (plain dictionaries)
  learned.json  what the AI agent has learned (written by agent/AGENT.md runs)
  app.py        this file: routing, search, network status, pages
  boot.js       starts Python in the browser
  sw.js         offline cache, so the site still opens when the internet is down
  ../monitor/home_monitor.py   optional program on a home computer that
                watches the router and devices and serves /api/status

Pages (all in the URL hash, so they work on GitHub Pages):
  #/            home: network status, search, categories
  #/network     full network check
  #/c/<cat>     one category
  #/p/<id>      one fix guide
  #/agent       everything the AI agent has learned
  #/house       my house notes (saved on this device only)
  #/thermostats Nest thermostats (only on the page the home monitor serves)
  #/how         how this site works
"""

import asyncio
import json
import math

import js
from jsffi import JsProxy, to_js

from data import CATEGORIES, GUIDES, HOUSE_BASICS


# --------------------------------------------------------------------
# Small helpers for talking to the browser
# --------------------------------------------------------------------

def find(selector, inside=None):
    return (inside or js.document).querySelector(selector)


def find_all(selector):
    found = js.document.querySelectorAll(selector)
    return [found.item(i) for i in range(found.length)]


def options(**values):
    """A plain browser object, for the functions that take options."""
    result = js.Object.new()
    for name, value in values.items():
        setattr(result, name, value)
    return result


def from_browser(value):
    """Turn data the browser read from JSON into Python lists and dictionaries."""
    if not isinstance(value, JsProxy):
        return value
    if js.Array.isArray(value):
        return [from_browser(v) for v in value]
    return {k: from_browser(value[k]) for k in js.Object.keys(value)}


main = find("#main")
GUIDE = {}
CAT = {c["id"]: c for c in CATEGORIES}


class store:
    """Things remembered on this device. Storage can be blocked, so nothing here may fail."""

    def get(key, default):
        worked, text = js.attempt(js.localStorage, "getItem", "homefix:" + key)
        if not worked or text is None:
            return default
        worked, value = js.attempt(js.JSON, "parse", text)
        if not worked or value is None:
            return default
        return from_browser(value)

    def set(key, value):
        js.attempt(js.localStorage, "setItem", "homefix:" + key, json.dumps(value))

    def remove(key):
        js.attempt(js.localStorage, "removeItem", "homefix:" + key)


def text_of(value):
    if value is None:
        return ""
    if value is True or value is False:
        return "true" if value else "false"
    return str(value)


ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}


def esc(value):
    """Everything shown from the monitor (device names, Wi-Fi names) goes through this."""
    return "".join([ESCAPES.get(c, c) for c in text_of(value)])


def enc(text):
    return js.encodeURIComponent(text)


def rounded(n):
    return math.floor(n + 0.5)


def number(value):
    """The value as a number, or 0 if it isn't a real one."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return 0
    if n != n or n in (float("inf"), float("-inf")):
        return 0
    return int(n) if n == int(n) else n


def now_seconds():
    # Not js.Date.now(): large whole numbers from the browser arrive cut short.
    return js.seconds()


# --------------------------------------------------------------------
# Search: score each guide by how many words match, titles weigh most
# --------------------------------------------------------------------

PLAIN = "abcdefghijklmnopqrstuvwxyz0123456789.-"


def norm(text):
    cleaned = "".join([c if c in PLAIN or c.isspace() else " " for c in text.lower()])
    return cleaned.replace("wi-fi", "wifi")


index = []


def build_index():
    global GUIDE, index
    GUIDE = {g["id"]: g for g in GUIDES}
    index = [
        (g, norm(g["title"]), norm(" | ".join(g["aliases"])),
         norm(" ".join([g["summary"]] + [" ".join(step) for step in g["steps"]])))
        for g in GUIDES
    ]


build_index()


def search(query):
    words = [w for w in norm(query).split() if len(w) > 1]
    if not words:
        return []
    full = norm(query).strip()
    scored = []
    for position, (guide, title, alias, body) in enumerate(index):
        score = 0
        if full in alias or full in title:
            score += 10
        for w in words:
            if w in title:
                score += 4
            if w in alias:
                score += 3
            if w in body:
                score += 1
        if score >= min(3, len(words) + 1):
            scored.append((-score, position, guide))
    # Best score first; guides with equal scores stay in their usual order.
    scored.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in scored]


# --------------------------------------------------------------------
# Network status: from the home monitor if it's running, otherwise a
# quick check this browser can do on its own.
# --------------------------------------------------------------------

# A monitor address must be plain http on this computer or a home network.
HOME_HOST = js.RegExp.new(r"^(?:localhost|127\.0\.0\.1|10(?:\.\d+){3}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d+){2}|192\.168(?:\.\d+){2})$")


def monitor_address(text):
    """The tidy address ("http://192.168.1.23:8765"), or None if it isn't allowed.
    The browser's own URL reader does the reading, so odd spellings can't slip past."""
    if not isinstance(text, str) or not js.URL.canParse(text):
        return None
    url = js.URL.new(text)
    if url.protocol != "http:" or url.username or url.password or not HOME_HOST.test(url.hostname):
        return None
    return url.origin


def saved_monitor():
    saved = store.get("monitor", None)
    if saved is None:
        return None
    ok = monitor_address(saved)
    if not ok:
        store.remove("monitor")
    return ok


NOT_HOME = "Only addresses on this computer or your home network work here, like http://192.168.1.23:8765."


def notice(title, text, address=None, on_yes=None):
    """A message above the page. With on_yes it asks a question; without, it just tells."""
    old = find("#notice")
    if old is not None:
        old.remove()
    box = js.document.createElement("section")
    box.id = "notice"
    box.className = "wrap"
    box.setAttribute("role", "status")
    address_line = f"<p><code>{esc(address)}</code></p>" if address else ""
    if on_yes:
        buttons = '<button class="btn small" data-yes>Connect</button> <button class="btn ghost small" data-no>No thanks</button>'
    else:
        buttons = '<button class="btn ghost small" data-no>OK</button>'
    box.innerHTML = f"""
      <div class="panel">
        <h3>{esc(title)}</h3>
        {address_line}
        <p>{esc(text)}</p>
        <div class="actions">{buttons}</div>
      </div>"""

    def clicked(event):
        yes = event.target.closest("[data-yes]")
        if yes is None and event.target.closest("[data-no]") is None:
            return
        box.remove()
        if yes is not None:
            on_yes()

    box.addEventListener("click", clicked)
    main.before(box)


def use_monitor(address):
    store.set("monitor", address)
    start(refresh_network())


def monitor_from_link():
    """A link can suggest a monitor (?monitor=...), but it's only used after you say yes."""
    url = js.URL.new(js.location.href)
    asked = url.searchParams.get("monitor")
    if not asked:
        return
    url.searchParams.delete("monitor")
    js.history.replaceState(None, "", url.pathname + url.search + url.hash)
    address = monitor_address(asked)
    if not address:
        notice("That home monitor link wasn't used", NOT_HOME)
    elif address != saved_monitor():
        notice("Connect to this home monitor?",
               "The link you opened wants this page to read its network status from the address above. Only connect if it's the address your own monitor printed.",
               address, lambda: use_monitor(address))


def monitor_candidates():
    found = []
    # Served by the monitor itself (e.g. http://192.168.1.23:8765): same origin.
    if js.location.protocol == "http:":
        path = js.location.pathname
        found.append(js.location.origin + path[:path.rfind("/")])
    saved = saved_monitor()
    if saved:
        found.append(saved)
    # A public https page doesn't probe this computer unless asked to (Enter its address / ?monitor=).
    if js.location.protocol == "http:" or js.location.hostname in ("localhost", "127.0.0.1"):
        found.append("http://localhost:8765")
    return [address for i, address in enumerate(found) if address not in found[:i]]


class net:
    source = None
    report = None
    monitor_url = None
    checking = False
    at = 0


def start(coroutine):
    """Run something that waits on the network without holding up the page."""
    asyncio.create_task(coroutine)


async def fetch_timeout(url, ms, **extra):
    return await js.fetch(url, options(signal=js.AbortSignal.timeout(ms), cache="no-store", **extra))


# Whatever a monitor sends is tidied here before the page uses it: only known words for
# level and state, real numbers for numbers, real lists for lists. Text is escaped with
# esc() where it's shown.
LEVELS = ["ok", "warn", "down"]
STATES = LEVELS + ["skip"]


def has(mapping, key):
    return isinstance(key, str) and key in mapping


def word(value, allowed, fallback):
    return value if value in allowed else fallback


def dicts(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def changed(item, **values):
    result = dict(item)
    for name, value in values.items():
        result[name] = value
    return result


def clean_report(d):
    ev = d.get("evidence") if isinstance(d.get("evidence"), dict) else None

    def probe(x):
        return changed(x, ok=x.get("ok") is True, ms=number(x.get("ms")))

    evidence = None
    if ev is not None:
        router = ev.get("router")
        evidence = {
            "simulated": ev.get("simulated"),
            "gateway": ev.get("gateway"),
            "router": probe(router) if isinstance(router, dict) else None,
            "devices": [probe(x) for x in dicts(ev.get("devices"))],
            "discovered": dicts(ev.get("discovered")),
        }
    history = None
    if isinstance(d.get("history"), list):
        history = [changed(i, level=word(i.get("level"), LEVELS, "warn"), start=number(i.get("start")),
                           end=None if i.get("end") is None else number(i.get("end")))
                   for i in dicts(d.get("history"))]
    return {
        "level": word(d.get("level"), LEVELS, "warn"),
        "headline": d.get("headline"),
        "checked_at": number(d.get("checked_at")),
        "interval": number(d.get("interval")) or 30,
        "problems": [changed(p, level=word(p.get("level"), LEVELS, "warn")) for p in dicts(d.get("problems"))],
        "checks": [changed(c, state=word(c.get("state"), STATES, "skip")) for c in dicts(d.get("checks"))],
        "evidence": evidence,
        "history": history,
    }


async def try_monitor(fresh):
    for base in monitor_candidates():
        try:
            res = await fetch_timeout(base + ("/api/check" if fresh else "/api/status"), 12000 if fresh else 3000, redirect="error")
            if not res.ok:
                continue
            data = from_browser(await res.json())
            if isinstance(data, dict) and isinstance(data.get("checks"), list):
                net.monitor_url = base
                return clean_report(data)
        except Exception:
            pass  # not running here
    return None


async def ping(url):
    """How long an address took to answer, in ms, or None if it didn't."""
    began = js.performance.now()
    try:
        await fetch_timeout(url, 6000, mode="no-cors")
        return rounded(js.performance.now() - began)
    except Exception:
        return None


def check(name, state, detail):
    return {"name": name, "state": state, "detail": detail}


async def quick_check():
    """What a browser can find out by itself:
      1. Is this device on a network at all?            navigator.onLine
      2. Can it reach the internet by number (no DNS)?  https://1.1.1.1
      3. Can it reach the internet by name (DNS)?       https://cloudflare.com
    It can't see the router or other devices: browsers aren't allowed to."""
    online = js.navigator.onLine
    by_ip = by_name = by_name2 = None
    if online:
        by_ip, by_name, by_name2 = await asyncio.gather(
            ping("https://1.1.1.1/cdn-cgi/trace"), ping("https://cloudflare.com/cdn-cgi/trace"), ping("https://www.google.com/generate_204"))
    name = by_name if by_name is not None else by_name2
    times = [t for t in (by_ip, name) if t is not None]
    checks = [
        check("This device", "ok" if online else "down", "Connected to a network" if online else "Not connected to Wi-Fi or a network"),
        check("Internet", "ok" if times else "down" if online else "skip",
              f"Reachable, {min(times)} ms" if times else "Not reachable" if online else "Skipped"),
        check("DNS (website names)", "ok" if name is not None else "down" if by_ip is not None else "skip",
              "Working" if name is not None else "Names aren't resolving" if by_ip is not None else "Skipped"),
        check("Router & devices", "skip", "Needs the home monitor to check"),
    ]
    problems = []
    if not online:
        problems.append({"level": "down", "guide": "router-down", "title": "This device isn't connected to a network", "explain": "Your phone or computer isn't on Wi-Fi or a cable right now. Either its Wi-Fi is off, or the router has gone down. Check the router's lights first: if other devices are also offline, it's the router.", "evidence": "The browser reports no network connection."})
    elif not times:
        problems.append({"level": "down", "guide": "router-down", "alt": "internet-down", "title": "No internet from this device", "explain": "This device is on a network, but nothing on the internet answers. Either the router is frozen, or the modem or your provider is down. Look at the router and modem lights: no lights or red lights on the router means start with the router; a red or blinking internet light on the modem means the internet line.", "evidence": "Cloudflare and Google didn't answer, by name or by number."})
    elif name is None:
        problems.append({"level": "down", "guide": "dns-problem", "title": "The internet is up, but website names aren't working (DNS)", "explain": "This device reaches the internet by number, but looking up names fails, so most websites won't load. Restarting the router, or setting its DNS to 1.1.1.1 and 8.8.8.8, usually fixes it.", "evidence": "1.1.1.1 answered, but cloudflare.com and google.com didn't."})
    else:
        slowest = min(times)
        if slowest > 1500:
            problems.append({"level": "warn", "guide": "unstable-connection", "title": "Your connection is very slow right now", "explain": "The internet answers, but it's taking a long time. Something may be using all the bandwidth, the Wi-Fi signal may be weak where you are, or the provider is congested.", "evidence": f"Replies took over {slowest} ms."})
    level = "down" if any([p["level"] == "down" for p in problems]) else "warn" if problems else "ok"
    return {
        "level": level, "problems": problems, "checks": checks, "checked_at": now_seconds(), "quick": True,
        "headline": "No major problems found from this device." if level == "ok" else problems[0]["title"],
    }


async def refresh_network(fresh=False):
    if net.checking:
        return
    net.checking = True
    render_net_panels()
    try:
        report = await try_monitor(fresh)
        if report:
            net.source = "monitor"
            net.report = report
        else:
            net.source = "browser"
            net.report = await quick_check()
        net.at = now_seconds()
    finally:
        net.checking = False
        render_net_panels()


# --------------------------------------------------------------------
# Small pieces of HTML
# --------------------------------------------------------------------

URG = {"now": ("Act now", "u-now"), "soon": ("Fix today", "u-soon"), "whenever": ("When you can", "u-low")}
STATE = {"ok": "✓", "warn": "!", "down": "✕", "skip": "–"}


def card(g):
    ai = ' <em class="ai-tag">AI-learned</em>' if g.get("agent") else ""
    label, style = URG[g["urgency"]]
    return f"""
    <a class="card" href="#/p/{g["id"]}">
      <span class="card-ico" aria-hidden="true">{esc(g["icon"])}</span>
      <span class="card-txt"><strong>{esc(g["title"])}{ai}</strong><span>{esc(g["summary"])}</span></span>
      <span class="badge {style}">{label}</span>
    </a>"""


def cards(guides):
    return "".join([card(g) for g in guides])


def reddit_url(sub, query):
    return f"https://www.reddit.com/r/{sub}/search/?q={enc(query)}&restrict_sr=1&sort=top"


def youtube_url(query):
    return f"https://www.youtube.com/results?search_query={enc(query)}"


def items_of(texts):
    return "".join([f"<li>{esc(t)}</li>" for t in texts])


def people_block(g, n=3):
    if not g["tips"]:
        return ""
    stories = ""
    if g["subs"]:
        links = " · ".join([f'<a href="{esc(reddit_url(s, g["q"]))}" target="_blank" rel="noopener">r/{esc(s)}</a>' for s in g["subs"]])
        stories = f'<p class="people-more">Read their stories: {links}</p>'
    return f"""
      <div class="people">
        <h4>What people who had this say worked</h4>
        <ul>{items_of(g["tips"][:n])}</ul>
        {stories}
      </div>"""


def ago(seconds):
    s = max(0, rounded(now_seconds() - seconds))
    if s < 10:
        return "just now"
    if s < 90:
        return f"{s} seconds ago"
    if s < 5400:
        return f"{rounded(s / 60)} minutes ago"
    return f"{rounded(s / 3600)} hours ago"


def clock(seconds):
    when = js.Date.new(float(number(seconds)) * 1000)  # a float crosses to the browser intact
    return when.toLocaleString(to_js([]), options(month="short", day="numeric", hour="numeric", minute="2-digit"))


def status_html(full, compact):
    """The big status card on the home and network pages."""
    r = net.report
    if not r:
        return '<section class="status s-wait" aria-live="polite"><div class="status-head"><span class="dot"></span><div><h2>Checking your network…</h2><p>This takes a few seconds.</p></div></div></section>'
    from_monitor = net.source == "monitor"
    if from_monitor:
        demo = ""
        if r["evidence"] and r["evidence"]["simulated"]:
            demo = f' <span class="badge u-soon">demo: {esc(r["evidence"]["simulated"])}</span>'
        source = f"Home monitor{demo} · checked {ago(r['checked_at'])}"
        ok_text = "Your router, internet connection, DNS and devices are all answering normally."
    else:
        source = f"Quick check from this device · {ago(r['checked_at'])}"
        ok_text = "This device can reach the internet and look up websites. For the router and your other devices, run the home monitor."
    problems = ""
    if not compact:
        articles = []
        for p in r["problems"]:
            g = GUIDE[p["guide"]] if has(GUIDE, p.get("guide")) else GUIDE["device-offline"]
            alt = GUIDE[p["alt"]] if has(GUIDE, p.get("alt")) else None
            title = f"<h3>{esc(p.get('title'))}</h3>" if len(r["problems"]) > 1 else ""
            seen = f'<p class="evidence"><strong>What we saw:</strong> {esc(p["evidence"])}</p>' if p.get("evidence") else ""
            other = f'<a class="btn ghost" href="#/p/{alt["id"]}">{esc(alt["title"])}</a>' if alt else ""
            articles.append(f"""
        <article class="problem p-{esc(p["level"])}">
          {title}
          <p>{esc(p.get("explain"))}</p>
          {seen}
          {people_block(g)}
          <div class="actions">
            <a class="btn" href="#/p/{g["id"]}">Show me how to fix it</a>
            {other}
          </div>
        </article>""")
        problems = "".join(articles)
    rows = "".join([f'<li class="c-{esc(c["state"])}"><span class="ci" aria-label="{esc(c["state"])}">{STATE[c["state"]]}</span><span class="cn">{esc(c.get("name"))}</span><span class="cd">{esc(c.get("detail"))}</span></li>' for c in r["checks"]])
    checks = f'<ul class="checks">{rows}</ul>'
    if compact and r["level"] != "ok":
        summary = "The steps below walk you through it."
    elif r["level"] == "ok":
        summary = ok_text
    elif len(r["problems"]) > 1:
        summary = f"{len(r['problems'])} things need attention."
    else:
        summary = "Here's what's going on and how to fix it."
    shown = checks if not compact and (full or r["level"] != "ok") else ""
    details = "" if full else f'<a href="#/network">{"See the full check" if compact else "Details"}</a> · '
    busy = "disabled" if net.checking else ""
    button = "Checking…" if net.checking else "Check again"
    return f"""
      <section class="status s-{esc(r["level"])}" aria-live="polite">
        <div class="status-head">
          <span class="dot"></span>
          <div>
            <h2>{esc(r["headline"])}</h2>
            <p>{summary}</p>
          </div>
        </div>
        {problems}
        {shown}
        <div class="status-foot">
          <span class="muted">{source}</span>
          <span>
            {details}
            <button class="link" data-act="recheck" {busy}>{button}</button>
          </span>
        </div>
      </section>"""


def status_cell(ok, ms, offline_text):
    style = "t-ok" if ok else "t-down"
    text = f"Online · {number(ms)} ms" if ok else offline_text
    return f'<td class="{style}">{text}</td>'


def devices_html():
    ev = net.report and net.report.get("evidence")
    if not ev:
        return ""
    named = ev["devices"]
    found = ev["discovered"]
    if named:
        rows = "".join([f"<tr><td>{esc(d.get('name') or d.get('ip'))}</td><td>{esc(d.get('type') or '')}</td><td>{esc(d.get('ip'))}</td>{status_cell(d['ok'], d['ms'], 'Offline')}</tr>" for d in named])
        router = ev["router"] or {}
        table = f"""<div class="scroll"><table><thead><tr><th>Name</th><th>Type</th><th>Address</th><th>Status</th></tr></thead><tbody>
          <tr><td>Router</td><td>router</td><td>{esc(ev.get("gateway") or "?")}</td>{status_cell(router.get("ok"), router.get("ms"), "No reply")}</tr>
          {rows}</tbody></table></div>"""
    else:
        table = "<p>No devices named yet. Add them to <code>netdoctor.json</code> next to the monitor so it watches them and tells you when one drops off.</p>"
    others = ""
    if found:
        entries = "".join([f'<li><code>{esc(d.get("ip"))}</code> <span class="muted">{esc(d.get("mac"))}</span></li>' for d in found])
        plural = "s" if len(found) > 1 else ""
        others = f'<details><summary>{len(found)} other device{plural} seen recently</summary><ul class="plain">{entries}</ul><p class="muted small">Phones and laptops come and go, so these aren\'t reported as problems. Name the ones you care about in netdoctor.json.</p></details>'
    return f"""
      <section class="panel">
        <h3>Devices on your network</h3>
        {table}
        {others}
      </section>"""


def history_html():
    history = net.report and net.report.get("history")
    if history is None:
        return ""
    entries = []
    for i in history:
        end = i["end"]
        style = "u-low" if end else "u-now" if i["level"] == "down" else "u-soon"
        lasted = f" → {clock(end)} ({max(1, rounded((end - i['start']) / 60))} min)" if end else ""
        entries.append(f'<li><span class="badge {style}">{"Fixed" if end else "Ongoing"}</span> <a href="#/p/{esc(i.get("guide"))}">{esc(i.get("title"))}</a> <span class="muted">{clock(i["start"])}{lasted}</span></li>')
    body = f'<ul class="plain hist">{"".join(entries)}</ul>' if entries else "<p>No problems since the monitor started. 🎉</p>"
    return f"""
      <section class="panel">
        <h3>Recent problems</h3>
        {body}
      </section>"""


def setup_html():
    connected = net.source == "monitor"
    if connected:
        heading = "Home monitor is connected"
        body = f"<p>Reading live status from <code>{esc(net.monitor_url)}</code>. It checks every {number(net.report['interval'])} seconds.</p>"
    else:
        heading = "Watch your whole network with the home monitor"
        body = """
        <p>A web page can only test the device it's open on. To check the router, the modem, and every device in the house (mesh points, printer, cameras, TV), run the small home monitor on any computer that stays on at home. It needs Python, nothing else.</p>
        <ol class="setup">
          <li>Download <a href="https://github.com/NakkT/home-fix/archive/refs/heads/main.zip">the site and monitor (zip)</a> and unzip it.</li>
          <li>Open a terminal in the <code>monitor</code> folder and run <code>python3 home_monitor.py --phones</code> (on Windows: <code>py home_monitor.py --phones</code>). Leave out <code>--phones</code> to use it on that computer only.</li>
          <li>Open the address it prints, like <code>http://192.168.1.23:8765</code>, on any phone or laptop on your Wi-Fi. Bookmark it.</li>
        </ol>
        <p class="muted small">Already running it somewhere else? <button class="link" data-act="set-monitor">Enter its address</button></p>"""
    return f"""
      <section class="panel" id="setup">
        <h3>{heading}</h3>
        {body}
      </section>"""


def render_net_panels():
    status = find("#net-status")
    if status is not None:
        status.innerHTML = status_html(status.getAttribute("data-full") == "1", status.getAttribute("data-compact") == "1")
    extra = find("#net-extra")
    if extra is not None:
        extra.innerHTML = (devices_html() + history_html() if net.source == "monitor" else "") + setup_html()


# --------------------------------------------------------------------
# Fixer: a small home-made AI that studies real fixes in a loop on
# the home PC. The home monitor passes its progress on at /api/agent.
# --------------------------------------------------------------------

class fixer:
    status = None


async def refresh_fixer():
    if find("#fixer-part") is None:
        return
    found = None
    bases = [net.monitor_url] if net.monitor_url else monitor_candidates()
    for base in bases:
        try:
            res = await fetch_timeout(base + "/api/agent", 3000, redirect="error")
            data = from_browser(await res.json()) if res.ok else None
            if isinstance(data, dict) and data.get("available"):
                found = changed(data, history=dicts(data.get("history")))
                break
        except Exception:
            pass  # not running here
    fixer.status = found
    part = find("#fixer-part")  # the page may have changed while we waited
    if part is None:
        return
    details = part.querySelector("details")
    was_open = details is not None and details.open
    part.innerHTML = fixer_html(part.getAttribute("data-report") != "0")
    details = part.querySelector("details")
    if was_open and details is not None:
        details.open = True


FIXER_STATE = {"studying": ("Studying now", "u-low"), "resting": ("Resting", "u-soon"), "waiting": ("Waiting", "u-soon"), "stopped": ("Stopped", "u-now")}


def num(value):
    """A number written the way this device writes them (1,234)."""
    return js.Intl.NumberFormat.new().format(float(number(value)))


# The research agent grades 3 of Fixer's homework answers each morning (fix/learned.json "checks").
# Only the grades and the right fix are shown: never Fixer's own answer.
MARK = {"right": ("Right", "u-low"), "partly": ("Partly right", "u-soon"), "wrong": ("Wrong", "u-now"), "unsafe": ("Unsafe", "u-now")}


def agent_list(name):
    value = agent.data.get(name) if agent.data else None
    return value if isinstance(value, list) else []


def report_cards():
    return [c for c in agent_list("checks") if isinstance(c, dict) and isinstance(c.get("grades"), list)]


def report_card_html(c):
    grades = [g for g in c["grades"] if isinstance(g, dict)]
    right = len([g for g in grades if g.get("mark") == "right"])
    rows = []
    for g in grades:
        label, style = MARK.get(g.get("mark"), ("Not graded", "u-soon"))
        url = safe_url(g.get("url"))
        link = f' <a href="{esc(url)}" target="_blank" rel="noopener">Real answer</a>' if url else ""
        rows.append(f'<li><span class="badge {style}">{label}</span> <strong>{esc(g.get("question"))}</strong><span class="grade-note">{esc(g.get("note"))}{link}</span></li>')
    return f"""
      <div class="report">
        <h4>Report card from the research agent <span class="muted small">{fmt_date(c.get("date"))} · lap {num(c.get("lap"))}</span></h4>
        <p><strong>{right} of {len(c["grades"])}</strong> homework answers right. {esc(c.get("summary"))}</p>
        <ul class="grades">{"".join(rows)}</ul>
      </div>"""


def latest_report_html():
    if agent.status == "loading":
        return ""
    reports = report_cards()
    if reports:
        return report_card_html(reports[-1])
    return '<p class="muted small">Every morning the research agent grades 3 of Fixer\'s homework answers against trusted sources. The first report card is coming up.</p>'


def fixer_html(with_report=True):
    a = fixer.status
    report = latest_report_html() if with_report else ""

    def head(badge):
        return f'<div class="part-head"><h3>Fixer: studying real fixes on a loop</h3>{badge}</div>'

    if not a:
        return f"{head('')}<p>Fixer is a small home-made AI that studies real problems and the fixes that worked, over and over, on the home PC. Open this site from the home monitor to watch it live.</p>{report}"
    state = a.get("state")
    label, style = FIXER_STATE[state] if has(FIXER_STATE, state) else FIXER_STATE["stopped"]
    next_at = number(a.get("next_at"))
    minutes = max(1, rounded((next_at - now_seconds()) / 60)) if next_at else 0
    if state == "resting":
        topic = f": {esc(a['next_topic'])}" if a.get("next_topic") else ""
        doing = f"Resting. Next lap{topic} in about {minutes} min."
    elif state == "stopped":
        doing = f"Not running right now. It was last active {ago(number(a.get('beat')))}."
    else:
        topic = f": <strong>{esc(a['topic'])}</strong>" if state == "studying" and a.get("topic") else ""
        doing = esc(a.get("now")) + topic
    first, score = number(a.get("start_score")), number(a.get("score"))
    better = (1 - score / first) * 100 if first and score else 0
    progress = ""
    if state == "studying" and a.get("lap_progress") is not None:
        progress = f'<progress max="1" value="{number(a["lap_progress"])}" aria-label="This lap"></progress>'
    example = ""
    e = a.get("example")
    if isinstance(e, dict):
        example = f'<div class="people"><h4>From its reading: a real problem and a real answer</h4><p><strong>Problem:</strong> {esc(e.get("question"))}</p><p><strong>Answer:</strong> {esc(e.get("fix"))}</p><p class="people-more">By {esc(e.get("author"))} on <a href="{esc(safe_url(e.get("url")) or "#")}" target="_blank" rel="noopener">{esc(e.get("site"))}</a> (CC BY-SA). One person\'s answer, not checked for your home.</p></div>'
    laps = ""
    if a["history"]:
        entries = "".join([f'<li><span class="badge {"u-low" if h.get("kept") else "u-soon"}">{"New best" if h.get("kept") else "No gain"}</span> Lap {num(h.get("lap"))}: {esc(h.get("topic"))} <span class="muted">{clock(h.get("time"))}</span></li>' for h in a["history"]])
        laps = f'<ul class="plain hist">{entries}</ul>'
    gain = "%.2f%%" % better if better >= 0.005 else "Not yet"
    badge = f'<span class="badge {style}">{label}</span>'
    return f"""
      {head(badge)}
      <p>{doing}</p>
      {progress}
      <ul class="agent-nums">
        <li><strong>{num(a.get("laps"))}</strong> laps done</li>
        <li><strong>{num(a.get("studied"))}</strong> real fixes studied</li>
        <li><strong>{gain}</strong> better on its exam</li>
      </ul>
      {example}
      <details><summary>How Fixer learns</summary>
        <p>Each lap it reads a batch of real answers it has never read before, then takes an exam of {num(a.get("exam_questions"))} real answers kept out of its reading. Only a version that beats its best exam score is saved. Then it rests and starts the next lap.</p>
        {laps}
        <p class="muted small">It's a small home-made AI, so this box never shows its own advice. The guides on this site are written separately.</p>
      </details>
      {report}"""


# --------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------

def emergencies():
    return """
    <section class="sos" aria-label="Emergencies">
      <strong>Emergency?</strong>
      <a href="#/p/gas-smell">Smell gas</a>
      <a href="#/p/water-leak">Water leaking</a>
      <a href="#/p/power-out">Power out</a>
      <span>Fire, sparks or CO alarm: get out and call 911.</span>
    </section>"""


def guides_in(category):
    return [g for g in GUIDES if g["cat"] == category]


def page_home():
    popular = ["router-down", "internet-down", "breaker-tripped", "no-hot-water", "clogged-drain", "ac-not-cooling"]
    tiles = "".join([f'<a class="cat" href="#/c/{c["id"]}"><span aria-hidden="true">{c["icon"]}</span>{c["name"]}<small>{len(guides_in(c["id"]))} guides</small></a>' for c in CATEGORIES])
    return f"""
      {emergencies()}
      <div id="net-status"></div>
      <h2 class="h">What's broken?</h2>
      <div class="cats">{tiles}</div>
      {agent_box_html()}
      <h2 class="h">Most common</h2>
      <div class="list">{cards([GUIDE[i] for i in popular])}</div>"""


def page_network():
    return f"""
      <p class="crumb"><a href="#/">Home</a> › Network</p>
      <h1>Home network check</h1>
      <div id="net-status" data-full="1"></div>
      <div id="net-extra"></div>
      <h2 class="h">All network guides</h2>
      <div class="list">{cards(guides_in("net"))}</div>"""


def page_category(category):
    c = CAT.get(category)
    if not c:
        return not_found()
    status = '<div id="net-status"></div>' if category == "net" else ""
    return f"""
      <p class="crumb"><a href="#/">Home</a> › {c["name"]}</p>
      <h1><span aria-hidden="true">{c["icon"]}</span> {c["name"]}</h1>
      {status}
      <div class="list">{cards(guides_in(category))}</div>"""


def section(heading, css, items):
    return f'<section class="{css}"><h2>{heading}</h2><ul>{items_of(items)}</ul></section>' if items else ""


def page_guide(guide_id):
    g = GUIDE.get(guide_id)
    if not g:
        return not_found()
    done = store.get("steps:" + guide_id, [])
    c = CAT[g["cat"]]
    query = g["q"] or g["title"]
    updates = g.get("agentUpdates") or []
    new_tips = [f'<li>{esc(t)} <em class="ai-tag">AI-learned {fmt_date(u.get("date"))}</em></li>' for u in updates for t in strs(u.get("tips"))]
    label, style = URG[g["urgency"]]
    time = f" <span>Time: {esc(g['time'])}</span>" if g["time"] else ""
    learned = ' <a class="ai-tag" href="#/agent">AI-learned</a>' if g.get("agent") else ""
    status = '<div id="net-status" data-compact="1"></div>' if g["cat"] == "net" else ""
    safety = f'<section class="safety"><h2>⚠️ Safety first</h2><ul>{items_of(g["safety"])}</ul></section>' if g["safety"] else ""
    quick = f'<section><h2>Quick checks</h2><ul class="quick">{items_of(g["checks"])}</ul></section>' if g["checks"] else ""
    steps = []
    for i, (title, detail) in enumerate(g["steps"]):
        ticked = i in done
        steps.append(f"""
            <li class="{"done" if ticked else ""}">
              <label><input type="checkbox" data-step="{i}" {"checked" if ticked else ""}><span class="st">{esc(title)}</span></label>
              <p>{esc(detail)}</p>
            </li>""")
    tips = ""
    if g["tips"] or new_tips:
        where = "The fixes people report most often, gathered by the AI agent from the sources below." if g.get("agent") else "Common fixes homeowners report again and again on forums and repair channels."
        tips = f'<section class="people big"><h2>💬 What people who had this say worked</h2><p class="muted small">{where}</p><ul>{items_of(g["tips"])}{"".join(new_tips)}</ul></section>'
    researched = ""
    if g.get("agent"):
        researched = f'<section class="provenance"><h2>🤖 Learned by the AI agent</h2><p>Researched and written on {fmt_date(g.get("added"))} from the sources below. Double-check any step that involves electricity, gas or water, and call a pro if you\'re unsure.</p>{source_list(g.get("sources"))}</section>'
    new_sources = ""
    if updates:
        sources = []
        for u in updates:
            if isinstance(u.get("sources"), list):
                sources.extend(u["sources"])
        new_sources = f'<section class="provenance"><h2>🤖 Where the AI agent\'s new tips came from</h2>{source_list(sources)}</section>'
    more = ""
    if g["q"]:
        threads = "".join([f'<a class="ext" href="{esc(reddit_url(s, query))}" target="_blank" rel="noopener"><strong>r/{esc(s)}</strong><span>Real threads about this problem</span></a>' for s in g["subs"]])
        more = f"""<section class="more"><h2>Hear from more real people</h2>
          <div class="links">
            {threads}
            <a class="ext" href="{esc(youtube_url(query))}" target="_blank" rel="noopener"><strong>YouTube</strong><span>Watch someone fix it</span></a>
          </div>
          <p class="muted small">Tip: add your model number to the search for a video of your exact unit.</p></section>"""
    related = [x for x in guides_in(g["cat"]) if x["id"] != g["id"]][:4]
    return f"""
      <p class="crumb"><a href="#/">Home</a> › <a href="#/c/{c["id"]}">{c["name"]}</a></p>
      <article class="guide">
        <header class="g-head">
          <span class="g-ico" aria-hidden="true">{esc(g["icon"])}</span>
          <div>
            <h1>{esc(g["title"])}</h1>
            <p class="lead">{esc(g["summary"])}</p>
            <p class="meta"><span class="badge {style}">{label}</span> <span>Difficulty: {esc(g["difficulty"])}</span>{time}{learned}</p>
          </div>
        </header>
        {status}
        {safety}
        {quick}
        <section>
          <h2>Step by step</h2>
          <p class="muted small">Tick each step as you go. Stop when it's fixed.</p>
          <ol class="steps">{"".join(steps)}</ol>
          <div class="fixed" id="fixed">
            <span>Did that fix it?</span>
            <button class="btn small" data-act="fixed-yes">Yes 🎉</button>
            <button class="btn ghost small" data-act="fixed-no">Not yet</button>
          </div>
        </section>
        {tips}
        {section("📞 Call a pro if…", "pro", g["pro"])}
        {researched}
        {new_sources}
        {more}
      </article>
      <h2 class="h">Related</h2>
      <div class="list">{cards(related)}</div>"""


def page_search(query):
    results = search(query)
    if results:
        body = f'<div class="list">{cards(results)}</div>'
    else:
        tiles = "".join([f'<a class="cat" href="#/c/{c["id"]}"><span aria-hidden="true">{c["icon"]}</span>{c["name"]}</a>' for c in CATEGORIES])
        body = f"""
        <p>No guide for that yet. Try fewer words, or pick a category below.</p>
        <p><a class="btn ghost" href="https://www.reddit.com/r/HomeImprovement/search/?q={enc(query)}" target="_blank" rel="noopener">Search r/HomeImprovement for “{esc(query)}”</a></p>
        <div class="cats">{tiles}</div>"""
    return f"""
      <h1 class="h1s">Results for “{esc(query)}”</h1>
      {body}"""


def page_house():
    notes = store.get("house", {})
    if not isinstance(notes, dict):
        notes = {}
    boxes = "".join([f"""
          <label><span><span aria-hidden="true">{b["icon"]}</span> {b["label"]}</span>
          <textarea name="{b["id"]}" rows="2" placeholder="{esc(b["hint"])}">{esc(notes.get(b["id"]) or "")}</textarea></label>""" for b in HOUSE_BASICS])
    return f"""
      <p class="crumb"><a href="#/">Home</a> › My house</p>
      <h1>My house</h1>
      <p class="lead">Write down where things are <em>before</em> something breaks. These notes stay on this device only.</p>
      <form class="house" id="house">
        {boxes}
      </form>
      <p class="muted small" id="saved" aria-live="polite"></p>"""


def page_how():
    return f"""
      <p class="crumb"><a href="#/">Home</a> › How it works</p>
      <article class="guide how">
        <h1>How Home Fix works</h1>
        <p class="lead">Two parts: this website, and an optional home monitor that watches your network.</p>
        <h2>1. The website</h2>
        <p>Plain HTML and CSS with the page's code written in Python, hosted free on GitHub Pages. No server, no accounts, no tracking: a small Python called MicroPython runs it right in your browser. All {len(GUIDES)} guides live in one file, <code>data.py</code>, so adding a new problem is just adding a new entry. Search scores each guide by how many of your words match its title, nicknames and steps.</p>
        <p>The site saves itself on your phone the first time you open it (a “service worker”), so it still opens when your internet is down. You can also add it to your home screen.</p>
        <h2>2. The quick check (in your browser)</h2>
        <p>On its own, a web page is only allowed to test the device it's open on. It asks three questions: is this device on a network, can it reach the internet by number (1.1.1.1), and can it reach the internet by name (cloudflare.com)? If numbers work but names don't, that's a DNS problem. If nothing works, it's the router or the internet line.</p>
        <h2>3. The home monitor (sees the whole network)</h2>
        <p>Browsers are not allowed to look at your router or other devices, for security. So <code>home_monitor.py</code> is a small Python program you run on a computer at home. Every 30 seconds it walks down the chain and stops at the first broken link:</p>
        <ol class="chain">
          <li><strong>This computer</strong>: does it have a network address and know where the router is?</li>
          <li><strong>Wi-Fi signal</strong>: how strong is it here?</li>
          <li><strong>Router</strong>: does it answer?</li>
          <li><strong>Internet</strong>: do Cloudflare (1.1.1.1) and Google (8.8.8.8) answer? Two, so one having a bad day isn't blamed on you.</li>
          <li><strong>DNS</strong>: do names like google.com turn into addresses?</li>
          <li><strong>Websites</strong>: does a tiny test page load normally? (Catches sign-in pages and filters.)</li>
          <li><strong>Your devices</strong>: do the mesh points, printer, cameras and TV you named answer?</li>
        </ol>
        <p>The first broken link explains everything after it. Router silent and internet silent? Then the router is the problem, not the internet. Router answers but the internet doesn't? Then it's the modem or provider. If everything answers, the page says there are no major problems.</p>
        <p>The monitor also keeps a history of every problem with when it started and ended, which is exactly what your internet provider asks for.</p>
        <h2>Nest thermostats</h2>
        <p>The home monitor can also show your Google Nest thermostats and change their temperature. It keeps your Google sign-in on that computer and talks to Google for you, so this public website never sees your thermostats. Phones on your Wi-Fi need a one-time code from that computer first, and other websites are always refused.</p>
        <h2>“What people say worked”</h2>
        <p>Each guide has the fixes homeowners report most often in communities like r/HomeNetworking, r/Plumbing and r/hvacadvice, written in plain language, with links straight to real threads and videos about the same problem.</p>
        <h2>The AI agents</h2>
        <p>The “{AGENT_TITLE}” box shows two agents. <strong>Fixer</strong> is a small home-made AI on the home PC that studies real problems and the answers that fixed them in a loop: each lap it reads new answers, takes an exam, and keeps the new version only if it scores better. The home monitor passes its progress to the box, which never shows Fixer's own advice. Every morning the PC uploads 3 of Fixer's homework answers, and the research agent grades them against trusted sources. The box shows the grades and the right fix, never Fixer's answer. Each morning Fixer also tells the research agent which real fixes it learned from, and the research agent checks them against trusted sources and passes on the ones that hold up. Fixer also helps the research agent: it searches the real answers it has studied for fixes on the research agent's next topics and passes along the links, and the study log says when Fixer found some of the sources.</p>
        <p>The <strong>research agent</strong> is a scheduled AI agent. Once a day it takes the next problem on its study list, home network and tech problems first, reads the manufacturer's help pages, safety sources and real people's forum threads, and writes a new guide (or adds tips to an existing one) into <code>learned.json</code>. A checker script blocks anything malformed or unsafe, such as telling people to open the electrical panel, before it's published. Every guide it writes lists the sources it read and is labelled <span class="ai-tag">AI-learned</span>.</p>
        <h2>Try the demo</h2>
        <p>Run the monitor with a pretend problem to see what each one looks like:</p>
        <pre><code>python3 home_monitor.py --simulate router-down
python3 home_monitor.py --simulate internet-down
python3 home_monitor.py --simulate device-offline
python3 home_monitor.py --once      # one real check, printed</code></pre>
      </article>"""


# --------------------------------------------------------------------
# AI agent: a scheduled study session adds what it learns to
# learned.json. Its guides join the others, marked "AI-learned".
# --------------------------------------------------------------------

LIVE_LEARNED = "https://nakkt.github.io/home-fix/fix/learned.json"
AGENT_TITLE = "AI agent training about errors and fixes"
LOWER = "abcdefghijklmnopqrstuvwxyz0123456789"


class agent:
    status = "loading"
    data = None


def good_id(value):
    """Lowercase words and numbers joined by single hyphens."""
    return isinstance(value, str) and all([part and all([c in LOWER for c in part]) for part in value.split("-")])


def good_sub(value):
    return 2 <= len(value) <= 21 and all([c.lower() in LOWER or c == "_" for c in value])


def strs(value):
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


async def load_agent():
    # Served by the home monitor? Ask the live site first so the box is never stale.
    live = js.location.origin == js.URL.new(LIVE_LEARNED).origin
    for url in (["learned.json"] if live else [LIVE_LEARNED, "learned.json"]):
        try:
            res = await fetch_timeout(url, 6000)
            if not res.ok:
                continue
            d = from_browser(await res.json())
            if isinstance(d, dict) and isinstance(d.get("guides"), list) and isinstance(d.get("log"), list):
                return d
        except Exception:
            pass  # try the next copy
    return None


def merge_agent(d):
    """Add learned guides with safe defaults, so one odd entry can't break the site."""
    known = [g["id"] for g in GUIDES]
    for g in d["guides"]:
        if not isinstance(g, dict):
            continue
        guide_id, category = g.get("id"), g.get("cat")
        if not good_id(guide_id) or guide_id in known or not has(CAT, category) or not isinstance(g.get("steps"), list):
            continue
        GUIDES.append({
            "id": guide_id, "cat": category, "agent": True,
            "icon": g["icon"] if isinstance(g.get("icon"), str) else "🤖",
            "title": text_of(g.get("title") or guide_id), "summary": text_of(g.get("summary") or ""),
            "urgency": g["urgency"] if has(URG, g.get("urgency")) else "whenever",
            "difficulty": text_of(g.get("difficulty") or "Easy"), "time": text_of(g.get("time") or ""),
            "aliases": strs(g.get("aliases")), "safety": strs(g.get("safety")), "checks": strs(g.get("checks")),
            "tips": strs(g.get("tips")), "pro": strs(g.get("pro")),
            "steps": [[text_of(x[0]), text_of(x[1])] for x in g["steps"] if isinstance(x, list) and len(x) == 2],
            "subs": [s for s in strs(g.get("subs")) if good_sub(s)], "q": text_of(g.get("q") or ""),
            "added": text_of(g.get("added") or ""), "sources": g["sources"] if isinstance(g.get("sources"), list) else [],
        })
        known.append(guide_id)
    for update in dicts(d.get("updates")):
        for g in GUIDES:
            if g["id"] == update.get("guide") and isinstance(update.get("tips"), list):
                if "agentUpdates" not in g:
                    g["agentUpdates"] = []
                g["agentUpdates"].append(update)
                break
    build_index()


def safe_url(url):
    if not isinstance(url, str) or not url.startswith("https://") or len(url) == len("https://"):
        return None
    if any([c.isspace() or c in "\"'<>\xa0\u2028\u2029" for c in url]):
        return None
    return url


def source_list(sources):
    rows = []
    for s in (sources if isinstance(sources, list) else []):
        url = safe_url(s.get("url")) if isinstance(s, dict) else None
        if url:
            rows.append(f'<li><a href="{esc(url)}" target="_blank" rel="noopener">{esc(s.get("title") or url)}</a></li>')
    return f'<ul class="sources">{"".join(rows)}</ul>'


def fmt_date(value):
    text = text_of(value)
    parts = text.split("-")
    if len(parts) != 3 or [len(p) for p in parts] != [4, 2, 2] or not all([p.isdigit() for p in parts]):
        return esc(value)
    when = js.Date.new(int(parts[0]), int(parts[1]) - 1, int(parts[2]))
    return when.toLocaleDateString(to_js([]), options(month="short", day="numeric", year="numeric"))


def lesson_html(e):
    g = GUIDE[e["guide"]] if has(GUIDE, e.get("guide")) else None
    result = e.get("result")
    label = {"added": "New guide", "updated": "Updated guide", "skipped": "Still studying"}.get(result, "")
    helped = e.get("fixer_leads")
    helped = helped if type(helped) is int and helped > 0 else 0
    summary = f'<span class="lesson-sum">{esc(e["summary"])}</span>' if e.get("summary") else ""
    found = f'<span class="lesson-help">🤖 Fixer found {helped} of the sources</span>' if helped else ""
    link = f'<a href="#/p/{g["id"]}">{"See what it added" if result == "updated" else "Read the guide"} →</a>' if g else ""
    return f"""
      <li>
        <span class="lesson-meta"><span class="badge {"u-soon" if result == "skipped" else "u-ai"}">{label}</span> {fmt_date(e.get("date"))}</span>
        <strong>{esc(e.get("topic"))}</strong>
        {summary}
        {found}
        {link}
      </li>"""


def queued():
    return [q for q in agent_list("queue") if isinstance(q, dict)]


def research_html():
    head = '<div class="part-head"><h3>Research agent: one checked guide a day</h3></div>'
    if agent.status == "loading":
        return f'{head}<p class="muted">Loading what it has learned…</p>'
    d = agent.data
    if not d:
        return f'{head}<p class="muted">Couldn\'t load its notes right now. Check again when you\'re online.</p>'
    log = list(reversed(dicts(d.get("log"))))
    learned = len([g for g in GUIDES if g.get("agent")])
    upcoming = queued()[:3]
    schedule = d["agent"].get("schedule") if isinstance(d.get("agent"), dict) else ""
    if log:
        lessons = f'<h4>Latest lessons</h4><ul class="lessons">{"".join([lesson_html(e) for e in log[:3]])}</ul>'
    else:
        lessons = '<p class="muted">No lessons yet. Its first study session is coming up.</p>'
    studying = ""
    if upcoming:
        rows = "".join([f"<li>{esc(q.get('topic'))}</li>" for q in upcoming])
        studying = f'<h4>Studying next</h4><ol class="next">{rows}</ol>'
    return f"""
      {head}
      <p>{esc(schedule)}. Each session it researches one problem in trusted sources and real people's threads, then adds a guide here with its sources.</p>
      <div class="agent-stats">
        <span><strong>{learned}</strong> guide{"" if learned == 1 else "s"} learned</span>
        <span><strong>{len(log)}</strong> study session{"" if len(log) == 1 else "s"}</span>
        <span>Last session: <strong>{fmt_date(log[0].get("date")) if log else "coming up"}</strong></span>
      </div>
      {lessons}
      {studying}"""


def fixer_lessons():
    """Fixer tells the research agent what it learned; the research agent checks each lesson
    against trusted sources and passes on the ones that hold up (fix/learned.json "fixer_lessons")."""
    return [l for l in agent_list("fixer_lessons") if isinstance(l, dict) and l.get("tip")]


def taught_html(limit, with_head=True):
    if agent.status == "loading":
        return ""
    head = '<div class="part-head"><h3>What Fixer taught the research agent</h3></div>' if with_head else ""
    everything = list(reversed(fixer_lessons()))
    shown = everything[:limit] if limit else everything
    if not shown:
        return f'{head}<p class="muted">Each morning Fixer sends the real fixes it learned from. The research agent checks them against trusted sources, and the ones that hold up appear here.</p>'
    rows = []
    for lesson in shown:
        g = GUIDE[lesson["guide"]] if has(GUIDE, lesson.get("guide")) else None
        guide_link = f' · <a href="#/p/{g["id"]}">{esc(g["title"])} →</a>' if g else ""
        rows.append(f"""<li>
          <span class="lesson-meta"><span class="badge u-ai">{esc(lesson.get("topic"))}</span> Lap {num(lesson.get("lap"))} · {fmt_date(lesson.get("date"))}</span>
          <span class="taught-tip">{esc(lesson["tip"])}</span>
          <span class="taught-links"><a href="{esc(safe_url(lesson.get("url")) or "#")}" target="_blank" rel="noopener">Real answer</a>{guide_link}</span>
        </li>""")
    more = f'<p class="small"><a href="#/agent">All {len(everything)} lessons from Fixer →</a></p>' if limit and len(everything) > limit else ""
    return f"""{head}
      <ul class="lessons taught">{"".join(rows)}</ul>
      {more}
      <p class="muted small">Real fixes Fixer learned from, checked by the research agent. Fixer's own answers never appear here.</p>"""


def agent_box_html():
    return f"""
      <section class="agent" aria-labelledby="agent-h">
        <div class="agent-head"><span class="agent-ico" aria-hidden="true">🤖</span><div><h2 id="agent-h">{AGENT_TITLE}</h2><p>Fixer and the research agent work as one team. Fixer learns from real fixes on the home PC and tells the research agent what it learned. The research agent checks it and publishes it here.</p></div></div>
        <div class="agent-part" id="fixer-part">{fixer_html()}</div>
        <div class="agent-part">{taught_html(3)}</div>
        <div class="agent-part">{research_html()}</div>
        <p class="agent-more"><a href="#/agent">See everything they've learned →</a></p>
      </section>"""


def agent_notes_html():
    d = agent.data
    if agent.status == "loading":
        return '<p class="muted">Loading…</p>'
    if not d:
        return '<p class="muted">Couldn\'t load the agent\'s notes right now.</p>'
    learned = [g for g in GUIDES if g.get("agent")]
    reports = report_cards()
    cards_html = "".join([f'<section class="agent">{report_card_html(c)}</section>' for c in reversed(reports)]) if reports else '<p class="muted">None yet. The research agent grades Fixer\'s homework every morning.</p>'
    guides_html = f'<div class="list">{cards(list(reversed(learned)))}</div>' if learned else '<p class="muted">None yet. Its first study session is coming up.</p>'
    log = dicts(d.get("log"))
    log_html = f'<ul class="lessons full">{"".join([lesson_html(e) for e in reversed(log)])}</ul>' if log else '<p class="muted">Nothing logged yet.</p>'
    queue = queued()
    if queue:
        rows = "".join([f'<li>{esc(q.get("topic"))} <span class="muted small">{esc(CAT[q["cat"]]["name"] if has(CAT, q.get("cat")) else "")}</span></li>' for q in queue])
        queue_html = f'<ol class="next">{rows}</ol>'
    else:
        queue_html = '<p class="muted">It will pick new topics on its own.</p>'
    return f"""
        <h2 class="h">What Fixer taught the research agent</h2>
        <section class="agent"><div class="agent-part first">{taught_html(0, False)}</div></section>
        <h2 class="h">Fixer's report cards</h2>
        {cards_html}
        <h2 class="h">Guides the research agent has learned</h2>
        {guides_html}
        <h2 class="h">Research agent's study log</h2>
        {log_html}
        <h2 class="h">Topics the research agent will study next</h2>
        {queue_html}"""


def page_agent():
    return f"""
      <p class="crumb"><a href="#/">Home</a> › AI agent</p>
      <h1>🤖 {AGENT_TITLE}</h1>
      <p class="lead">Fixer and the research agent work as one team, though they're still two separate programs. <strong>Fixer</strong>, a small home-made AI, studies real problems and the answers that fixed them, lap after lap, on the home PC, and tells the research agent what it learned. The <strong>research agent</strong> checks those lessons and Fixer's homework against trusted sources, studies one problem a day in manufacturers' help pages, safety sources and real people's threads, and writes a guide in plain language with its sources listed.</p>
      <section class="agent"><div class="agent-part first" id="fixer-part" data-report="0">{fixer_html(False)}</div></section>
      <p class="caution">AI-researched guides are labelled <span class="ai-tag">AI-learned</span>. They follow strict safety rules and are checked automatically before they appear, but always read the safety notes, and call a pro if a step involves electricity, gas or anything you're unsure about.</p>
      {agent_notes_html()}"""


def not_found():
    return '<h1>Not found</h1><p><a href="#/">Back to home</a></p>'


# --------------------------------------------------------------------
# Nest thermostats. Only the page served by the home monitor can use
# them: the monitor holds the Google sign-in and does the talking
# (monitor/nest.py). The public website never asks for them.
# --------------------------------------------------------------------

AT_HOME = js.location.protocol == "http:"
MODE_NAMES = {"HEAT": "Heat", "COOL": "Cool", "HEATCOOL": "Heat and cool"}
DOING = {"HEATING": ("Heating now", "u-now"), "COOLING": ("Cooling now", "u-ai"), "OFF": ("Idle", "u-low")}


class nest:
    data = None
    wanted = {}     # thermostat id: {"heat": shown degrees, "cool": ...} not sent yet
    busy = False
    message = ""    # the last problem
    code = None     # a phone code to show
    edit = False    # filling in the three Google values again
    drawn = None


async def nest_get():
    try:
        res = await fetch_timeout("/api/nest", 25000, redirect="error")
        data = from_browser(await res.json()) if res.ok else None
    except Exception:
        data = None
    nest.data = data if isinstance(data, dict) else {"state": "offline"}


async def refresh_nest():
    if nest.busy or find("#nest") is None:
        return
    await nest_get()
    draw_nest()


async def nest_send(action, **values):
    """Ask the monitor to do something. Returns its answer, or None if it didn't work."""
    if nest.busy:
        return None
    nest.busy, nest.message = True, ""
    draw_nest()
    answer = None
    try:
        headers = js.Object.new()
        js.Reflect.set(headers, "Content-Type", "application/json")
        res = await fetch_timeout("/api/nest/" + action, 25000, method="POST", headers=headers, body=json.dumps(values))
        data = from_browser(await res.json())
        if res.ok:
            answer = data
        else:
            nest.message = text_of(data.get("error")) or "That didn't work."
    except Exception:
        nest.message = "The home monitor didn't answer. Is it still running?"
    await nest_get()
    nest.busy = False
    draw_nest()
    return answer


def shown(celsius, scale):
    """Degrees the way the thermostat shows them: whole °F or half °C."""
    return rounded(celsius * 9 / 5 + 32) if scale == "F" else rounded(celsius * 2) / 2


def to_celsius(degrees, scale):
    return (degrees - 32) * 5 / 9 if scale == "F" else degrees


def degrees(value):
    return str(int(value)) if value == int(value) else str(value)


def nest_goal(t, which):
    """The setting on screen: what you've picked, or what the thermostat has."""
    picked = nest.wanted.get(t["id"], {}).get(which)
    return picked if picked is not None else shown(number(t[which]), t["scale"])


def thermostat_html(t):
    scale = "C" if t.get("scale") == "C" else "F"
    key = esc(t["id"])
    off = "disabled" if nest.busy else ""
    now = "–" if t.get("now") is None else degrees(shown(number(t["now"]), scale)) + "°"
    label, style = DOING.get(t.get("doing"), DOING["OFF"])
    facts = MODE_NAMES.get(t.get("mode"), "Off")
    if t.get("humidity") is not None:
        facts += f" · {number(t['humidity'])}% humidity"
    goals = [(w, n) for w, n in (("heat", "Heat to"), ("cool", "Cool to")) if t.get(w) is not None]
    if not t.get("online"):
        label, style = "Offline", "u-now"
        controls = '<p>This thermostat isn\'t connected to Wi-Fi, so it can\'t be changed from here. <a href="#/p/smart-device-offline">How to fix it</a></p>'
    elif t.get("eco"):
        kept = " and ".join([f"{n.lower()} {degrees(shown(number(t[w]), scale))}°" for w, n in goals])
        kept = f" ({kept})" if kept else ""
        controls = f'<p>Eco is on{kept}. Turn it off to set a temperature.</p><button class="btn small" id="on-{key}" data-act="nest-on" data-id="{key}" data-mode="" {off}>Turn off Eco</button>'
    elif t.get("mode") == "OFF":
        buttons = "".join([f'<button class="btn small" id="on-{key}-{esc(m)}" data-act="nest-on" data-id="{key}" data-mode="{esc(m)}" {off}>{MODE_NAMES[m]}</button>' for m in strs(t.get("modes")) if m in MODE_NAMES])
        controls = f'<p>It\'s turned off. Turn it on to set a temperature:</p><div class="actions">{buttons}</div>'
    else:
        rows = []
        for which, name in goals:
            value = degrees(nest_goal(t, which))
            rows.append(f"""<div class="dial" role="group" aria-label="{name}">
              <span class="dial-name">{name}</span>
              <button class="step" id="down-{which}-{key}" data-act="nest-step" data-id="{key}" data-which="{which}" data-by="-1" aria-label="Lower" {off}>−</button>
              <output class="dial-now">{value}°</output>
              <button class="step" id="up-{which}-{key}" data-act="nest-step" data-id="{key}" data-which="{which}" data-by="1" aria-label="Higher" {off}>+</button>
            </div>""")
        changed_it = t["id"] in nest.wanted
        sending = "Sending…" if nest.busy and changed_it else "Set temperature"
        controls = "".join(rows) + (f"""<div class="actions">
              <button class="btn" id="set-{key}" data-act="nest-set" data-id="{key}" {off}>{sending}</button>
              <button class="btn ghost" id="undo-{key}" data-act="nest-undo" data-id="{key}" {off}>Cancel</button>
            </div>""" if changed_it else "")
    return f"""
      <section class="panel stat">
        <div class="stat-head"><h2>{esc(t.get("name"))}</h2><span class="badge {style}">{label}</span></div>
        <p class="stat-now"><strong>{now}</strong> <span class="muted">inside now · {facts}</span></p>
        {controls}
      </section>"""


NEST_FIELDS = [("project_id", "Project ID", "text", "from the Device Access page"),
               ("client_id", "Client ID", "text", "ends in .apps.googleusercontent.com"),
               ("client_secret", "Client secret", "password", "shown next to the client ID")]


def nest_setup_html(d):
    boxes = "".join([f'<label><span>{label} <span class="muted small">{hint}</span></span><input name="{name}" type="{kind}" autocomplete="off" autocapitalize="off" spellcheck="false"></label>' for name, label, kind, hint in NEST_FIELDS])
    link = lambda url, text: f'<a href="https://{url}" target="_blank" rel="noopener">{text}</a>'  # noqa: E731
    return f"""
      <section class="panel">
        <h2>Connect your Nest thermostats</h2>
        <p>You do this once. Google charges a <strong>one-time US$5 fee</strong>, which it doesn't refund. Use the same personal Google account as your Nest app. A work or school account won't do, and neither will an old Nest account that was never moved to Google.</p>
        <ol class="setup">
          <li>Open {link("console.nest.google.com/device-access", "Google's Device Access page")}, accept the terms and pay the $5. Leave that page open.</li>
          <li>In {link("console.cloud.google.com/projectcreate", "Google Cloud")}, create a project called <em>Home Fix</em>. Then {link("console.cloud.google.com/apis/library/smartdevicemanagement.googleapis.com", "turn on the Smart Device Management API")} for it.</li>
          <li>Open {link("console.cloud.google.com/auth/overview", "the sign-in settings")} and fill in the app name and your email. Choose <strong>External</strong>. Under <strong>Audience</strong>, add your own email as a test user.</li>
          <li>Under <strong>Clients</strong>, create a client of type <strong>Web application</strong>. Add this as an authorized redirect URI, exactly:<br><code>{esc(d.get("redirect"))}</code></li>
          <li>Back on the Device Access page, create a project and paste in the client ID. You can leave events off. It then shows a project ID.</li>
          <li>Paste the three values here. They're saved on this computer only, so don't send them to anyone.</li>
        </ol>
        <form class="house" id="nest-setup">{boxes}</form>
        <p class="actions"><button class="btn" data-act="nest-setup" {"disabled" if nest.busy else ""}>Save and continue</button></p>
      </section>"""


def nest_html():
    d = nest.data
    if not AT_HOME:
        return """<section class="panel"><p>This is the public website, so thermostats can't be seen or changed here.</p>
          <p>On the computer that runs your home monitor, open <a href="http://localhost:8765/#/thermostats">your own copy of this page</a>.</p></section>"""
    if d is None:
        return '<p class="muted">Looking for your thermostats…</p>'
    off = "disabled" if nest.busy else ""
    problem = nest.message or text_of(d.get("error"))
    top = f'<p class="nest-problem" role="alert">{esc(problem)}</p>' if problem else ""
    state = d.get("state")
    if state == "offline":
        return top + '<section class="panel"><p>The home monitor isn\'t answering. Check that it\'s running and up to date, then reload this page.</p></section>'
    if state == "locked":
        return top + f"""<section class="panel"><h2>Let this device change the thermostats</h2>
          <p>On the computer that runs the home monitor, open <strong>Nest</strong> at the top and press <strong>Add a phone</strong>. Then type the code it shows:</p>
          <form class="house" id="nest-pair"><label><span>Code</span><input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6"></label></form>
          <p class="actions"><button class="btn" data-act="nest-pair" {off}>Use this code</button></p></section>"""
    if state in ("setup", "signin") and not d.get("here"):
        return top + '<section class="panel"><p>The thermostats need a Google sign-in. Open this page on the computer that runs the home monitor to do that.</p></section>'
    if state == "setup" or nest.edit:
        return top + nest_setup_html(d)
    forget = f'<button class="link" data-act="nest-forget" {off}>Disconnect Nest</button>'
    if state == "signin":
        return top + f"""<section class="panel"><h2>Sign in with Google</h2>
          <p>Switch on <strong>every thermostat</strong> Google lists. Google may warn that it hasn't verified the app. That's your own app, so choose Advanced and continue.</p>
          <p class="actions"><button class="btn" data-act="nest-signin" {off}>Sign in with Google</button></p>
          <p class="muted small">Asked to do this every week? Your Google app is still set to “Testing”. Under <a href="https://console.cloud.google.com/auth/audience" target="_blank" rel="noopener">Audience</a>, press Publish app, then sign in once more. Some people find that button greyed out. If so, the weekly sign-in stays.</p>
          <p class="small"><button class="link" data-act="nest-edit">Change the three values</button> · {forget}</p></section>"""
    found = dicts(d.get("thermostats"))
    demo = '<p><span class="badge u-soon">demo</span> These are pretend thermostats. Nothing in your house changes.</p>' if d.get("pretend") else ""
    body = "".join([thermostat_html(t) for t in found])
    if not found and not problem:
        body = '<section class="panel"><p>Google didn\'t list any thermostats. Sign in again and switch each one on.</p></section>'
    foot = ""
    if d.get("here"):
        code = f'<p>Type this on the phone within 10 minutes. It works once.</p><p class="code">{esc(nest.code)}</p>' if nest.code else ""
        again = "" if d.get("pretend") else f' · <button class="link" data-act="nest-signin" {off}>Sign in again</button> · {forget}'
        foot = f'<section class="panel">{code}<p class="small"><button class="link" data-act="nest-code" {off}>Add a phone</button>{again}</p></section>'
    return top + demo + body + foot


def draw_nest():
    """Redraw only when something changed, so typing isn't lost, and keep the keyboard's place."""
    box = find("#nest")
    if box is None:
        return
    html = nest_html()
    if html == nest.drawn:
        return
    at = js.document.activeElement
    place = at.id if at is not None and box.contains(at) else ""
    typed = [(i.name, i.value) for i in find_all("#nest input")]
    box.innerHTML = nest.drawn = html
    for name, value in typed:
        field = find(f'#nest input[name="{name}"]')
        if field is not None:
            field.value = value
    back = js.document.getElementById(place) if place else None
    if back is not None:
        back.focus()


def page_thermostats():
    nest.drawn = None
    return """
      <p class="crumb"><a href="#/">Home</a> › Thermostats</p>
      <h1>Thermostats</h1>
      <div id="nest"></div>"""


def nest_step(t, which, by):
    """Move a setting by one step on screen. Nothing is sent until Set temperature is pressed."""
    scale = t["scale"]
    low, high, step = (50, 90, 1) if scale == "F" else (9, 32, 0.5)
    both = {w: nest_goal(t, w) for w in ("heat", "cool") if t.get(w) is not None}
    both[which] = min(high, max(low, both[which] + by * step))
    if len(both) == 2 and both["heat"] >= both["cool"]:
        return
    if all([value == shown(number(t[w]), scale) for w, value in both.items()]):
        nest.wanted.pop(t["id"], None)
    else:
        nest.wanted[t["id"]] = both


async def nest_act(act, button):
    """The buttons on the thermostat page."""
    key = button.getAttribute("data-id")
    t = next((x for x in dicts((nest.data or {}).get("thermostats")) if x["id"] == key), None)
    fields = {i.name: i.value for i in find_all("#nest input")}
    if act == "nest-step" and t:
        nest_step(t, button.getAttribute("data-which"), int(button.getAttribute("data-by")))
    elif act == "nest-undo":
        nest.wanted.pop(key, None)
    elif act == "nest-set" and t and key in nest.wanted:
        goal = {which: to_celsius(value, t["scale"]) for which, value in nest.wanted[key].items()}
        if await nest_send("set", id=key, **goal) is not None:
            nest.wanted.pop(key, None)
    elif act == "nest-on":
        nest.wanted.pop(key, None)
        await nest_send("on", id=key, mode=button.getAttribute("data-mode"))
    elif act == "nest-pair":
        await nest_send("pair", code=fields.get("code"))
    elif act == "nest-setup":
        if await nest_send("setup", **fields) is not None:
            nest.edit = False
    elif act == "nest-edit":
        nest.edit = True
    elif act == "nest-code":
        answer = await nest_send("code")
        nest.code = answer.get("code") if answer else None
    elif act == "nest-signin":
        answer = await nest_send("signin")
        if answer:
            js.location.assign(answer["url"])
    elif act == "nest-forget":
        if js.confirm("Forget the Google sign-in and every phone you added?"):
            nest.code, nest.edit, nest.wanted = None, False, {}
            await nest_send("disconnect")
    draw_nest()


# --------------------------------------------------------------------
# Router: the part of the address after # picks the page
# --------------------------------------------------------------------

query_input = find("#q")


class timers:
    poll = None
    agent = None
    nest = None
    search = None
    save = None


def every(ms, make_task):
    """Repeat a task while the page is being looked at."""

    def tick(*_):
        if not js.document.hidden:
            start(make_task())

    return js.setInterval(tick, ms)


def route(fresh=True):
    """fresh=False redraws the page in place (used when the agent's notes arrive)."""
    path = js.location.hash
    if path.startswith("#"):
        path = path[1:]
    if path.startswith("/"):
        path = path[1:]
    parts = path.split("/")
    page = parts[0]
    arg = parts[1] if len(parts) > 1 else ""
    if page == "":
        html = page_home()
    elif page == "network":
        html = page_network()
    elif page == "c":
        html = page_category(arg)
    elif page == "p":
        html = page_guide(arg)
    elif page == "s":
        worked, words = js.attempt(js, "decodeURIComponent", arg)
        html = page_search(words if worked else arg)
    elif page == "house":
        html = page_house()
    elif page == "how":
        html = page_how()
    elif page == "thermostats":
        html = page_thermostats()
    elif page == "agent":
        html = page_agent()
    else:
        html = not_found()
    main.innerHTML = html
    if page != "s" and fresh:
        query_input.value = ""
    for link in find_all(".nav a"):
        link.toggleAttribute("aria-current", link.getAttribute("href") == "#/" + page)
    heading = main.querySelector("h1")
    js.document.title = (heading.textContent.strip() + " · " if heading is not None else "") + "Home Fix"
    if page != "s" and fresh:
        js.window.scrollTo(0, 0)

    js.clearInterval(timers.poll)
    js.clearInterval(timers.agent)
    js.clearInterval(timers.nest)
    if find("#nest") is not None:
        draw_nest()
        if AT_HOME:
            start(refresh_nest())
            timers.nest = every(30000, refresh_nest)
    if find("#fixer-part") is not None:
        start(refresh_fixer())
        timers.agent = every(10000, refresh_fixer)
    if find("#net-status") is not None:
        render_net_panels()
        if not net.report or now_seconds() - net.at > 15:
            start(refresh_network())
        timers.poll = every(15000 if net.source == "monitor" else 60000, refresh_network)


# --------------------------------------------------------------------
# Listening to the visitor
# --------------------------------------------------------------------

def run_search(*_):
    words = query_input.value.strip()
    if words:
        js.history.replaceState(None, "", "#/s/" + enc(words))
        route()
    elif js.location.hash.startswith("#/s/"):
        js.location.hash = "#/"


def typed_search(event):
    js.clearTimeout(timers.search)
    timers.search = js.setTimeout(run_search, 150)


def search_key(event):
    if event.key == "Enter":
        first = main.querySelector(".card")
        if first is not None:
            first.click()


def clicked(event):
    button = event.target.closest("[data-act]")
    if button is None:
        return
    act = button.getAttribute("data-act")
    if act.startswith("nest-"):
        start(nest_act(act, button))
    if act == "recheck":
        start(refresh_network(True))
    if act == "set-monitor":
        typed = js.prompt("Home monitor address (like http://192.168.1.23:8765)", saved_monitor() or "")
        if typed and typed.strip():
            typed = typed.strip()
            address = monitor_address(typed if "://" in typed else "http://" + typed)
            if address:
                use_monitor(address)
            else:
                notice("That address wasn't saved", NOT_HOME)
    if act in ("fixed-yes", "fixed-no"):
        box = find("#fixed")
        box.innerHTML = ("<span>Great! Glad it's working. 🎉</span>" if act == "fixed-yes"
                         else "<span>Keep going with the next unticked step. If you've tried them all, use the forum links below or check “Call a pro”.</span>")


def ticked(event):
    box = event.target.closest("[data-step]")
    if box is None:
        return
    key = "steps:" + js.location.hash.split("/")[2]
    done = store.get(key, [])
    step = int(box.getAttribute("data-step"))
    if box.checked and step not in done:
        done.append(step)
    elif not box.checked:
        done = [i for i in done if i != step]
    store.set(key, done)
    box.closest("li").classList.toggle("done", box.checked)


def save_notes(form):
    def save(*_):
        boxes = form.querySelectorAll("textarea")
        notes = {}
        for i in range(boxes.length):
            notes[boxes.item(i).name] = boxes.item(i).value
        store.set("house", notes)
        saved = find("#saved")
        if saved is not None:
            saved.textContent = "Saved on this device."

    return save


def typed_note(event):
    form = event.target.closest("#house")
    if form is None:
        return
    js.clearTimeout(timers.save)
    timers.save = js.setTimeout(save_notes(form), 300)


def network_changed(event):
    if find("#net-status") is not None:
        start(refresh_network())


async def learn():
    d = await load_agent()
    agent.data = d
    agent.status = "ok" if d else "error"
    if d:
        merge_agent(d)
    if find("#nest") is None:  # that page shows no notes, and a redraw would wipe what's being typed
        route(False)


def offline_saved(registration):
    find("#offline-note").textContent = "Saved for offline use: this site still opens when your internet is down."


async def save_for_offline():
    try:
        offline_saved(await js.navigator.serviceWorker.register("sw.js"))
    except Exception:
        pass


def submitted(event):
    """Enter in a form presses its button. (The page itself never sends forms.)"""
    event.preventDefault()
    button = event.target.parentElement.querySelector("button[data-act]")
    if button is not None:
        button.click()


if AT_HOME:
    find("#nest-link").hidden = False
main.addEventListener("submit", submitted)
query_input.addEventListener("input", typed_search)
query_input.addEventListener("keydown", search_key)
main.addEventListener("click", clicked)
main.addEventListener("change", ticked)
main.addEventListener("input", typed_note)
js.window.addEventListener("hashchange", lambda event: route())
js.window.addEventListener("online", network_changed)
js.window.addEventListener("offline", network_changed)
saved_monitor()  # forget a saved address that isn't allowed
monitor_from_link()
route()
start(learn())

if js.Reflect.has(js.navigator, "serviceWorker") and js.location.protocol == "https:":
    start(save_for_offline())
