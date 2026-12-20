"""Render the GitHub activity dashboard card shown in README.md.

Fetches stats from the GitHub GraphQL API and writes two SVGs, one per GitHub theme:
    profile/dashboard-dark.svg and profile/dashboard-light.svg

Usage:
    GH_TOKEN=... python render_dashboard.py <login> [out_dir]
    python render_dashboard.py --from-json data.json [out_dir]   # render saved data

Standard library only. With a token that can read private repositories, private
work counts toward commits, PRs and languages.
"""

import datetime as dt
import json
import os
import sys
import urllib.request
from xml.sax.saxutils import escape

EXCLUDED_REPOS = {"miniproject"}
HIDDEN_LANGUAGES = {"HTML", "CSS", "Less", "SCSS"}
TOP_LANGUAGES = 6

WIDTH, HEIGHT = 830, 330

THEMES = {
    "dark": dict(bg="#0d1117", border="#30363d", tile="#161b22", title="#f0f6fc", text="#c9d1d9",
                 muted="#8b949e", accent="#a78bfa", accent2="#7c3aed", track="#21262d"),
    "light": dict(bg="#ffffff", border="#d0d7de", tile="#f6f8fa", title="#1f2328", text="#1f2328",
                  muted="#59636e", accent="#7c3aed", accent2="#6d28d9", track="#eaeef2"),
}


# ---------------------------------------------------------------- fetching

def graphql(token, query, variables=None):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={"Authorization": f"bearer {token}", "User-Agent": "profile-dashboard"},
    )
    with urllib.request.urlopen(req, timeout=60) as res:
        body = json.load(res)
    if body.get("errors"):
        raise RuntimeError(body["errors"])
    return body["data"]


def fetch(login, token):
    base = graphql(token, """
      query($login: String!) {
        user(login: $login) {
          name login createdAt
          contributionsCollection {
            contributionYears totalCommitContributions restrictedContributionsCount
            totalPullRequestContributions totalPullRequestReviewContributions
          }
          prs: pullRequests { totalCount }
          merged: pullRequests(states: MERGED) { totalCount }
        }
      }""", {"login": login})["user"]

    # One calendar per contribution year, for all-time totals, streaks and months.
    years = sorted(base["contributionsCollection"]["contributionYears"])
    parts = [
        f'y{y}: contributionsCollection(from: "{y}-01-01T00:00:00Z", to: "{y}-12-31T23:59:59Z") '
        "{ contributionCalendar { totalContributions weeks { contributionDays { date contributionCount } } } }"
        for y in years
    ]
    cal = graphql(token, "query($login: String!) { user(login: $login) { %s } }" % " ".join(parts),
                  {"login": login})["user"]
    days = {}
    for y in years:
        for week in cal[f"y{y}"]["contributionCalendar"]["weeks"]:
            for d in week["contributionDays"]:
                days[d["date"]] = d["contributionCount"]

    # Languages by code size over owned, non-fork repositories.
    langs, colors, cursor = {}, {}, None
    while True:
        page = graphql(token, """
          query($login: String!, $cursor: String) {
            user(login: $login) {
              repositories(ownerAffiliations: OWNER, isFork: false, first: 100, after: $cursor) {
                pageInfo { hasNextPage endCursor }
                nodes { name languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
                  edges { size node { name color } } } }
              }
            }
          }""", {"login": login, "cursor": cursor})["user"]["repositories"]
        for repo in page["nodes"]:
            if repo["name"] in EXCLUDED_REPOS:
                continue
            for e in repo["languages"]["edges"]:
                name = e["node"]["name"]
                if name in HIDDEN_LANGUAGES:
                    continue
                langs[name] = langs.get(name, 0) + e["size"]
                colors[name] = e["node"]["color"] or "#8b949e"
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]

    cc = base["contributionsCollection"]
    return {
        "name": base["name"] or base["login"],
        "login": base["login"],
        "since": years[0] if years else int(base["createdAt"][:4]),
        "commits_year": cc["totalCommitContributions"],
        "prs_total": base["prs"]["totalCount"],
        "prs_merged": base["merged"]["totalCount"],
        "reviews_year": cc["totalPullRequestReviewContributions"],
        "days": days,
        "languages": [{"name": n, "size": s, "color": colors[n]} for n, s in langs.items()],
        "generated": dt.date.today().isoformat(),
    }


# ---------------------------------------------------------------- crunching

def summarize(data):
    today = dt.date.fromisoformat(data["generated"])
    days = {dt.date.fromisoformat(k): v for k, v in data["days"].items() if dt.date.fromisoformat(k) <= today}

    # Current streak: today may still be empty, so it may end yesterday.
    cur, d = 0, today if days.get(today) else today - dt.timedelta(days=1)
    while days.get(d, 0) > 0:
        cur, d = cur + 1, d - dt.timedelta(days=1)

    longest = run = 0
    for d in sorted(days):
        run = run + 1 if days[d] > 0 else 0
        longest = max(longest, run)

    months = []
    y, m = today.year, today.month
    for _ in range(12):
        total = sum(v for k, v in days.items() if k.year == y and k.month == m)
        months.append((dt.date(y, m, 1), total))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    months.reverse()

    total_size = sum(l["size"] for l in data["languages"]) or 1
    top = sorted(data["languages"], key=lambda l: -l["size"])[:TOP_LANGUAGES]
    langs = [(l["name"], l["color"], 100 * l["size"] / total_size) for l in top]

    return {
        "total": sum(days.values()),
        "year_total": sum(v for _, v in months),
        "current": cur,
        "longest": longest,
        "months": months,
        "langs": langs,
        "today": today,
    }


# ---------------------------------------------------------------- drawing

FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif"


def fmt(n):
    return f"{n:,}"


def plural(n, word):
    return word if n == 1 else word + "s"


def render(data, s, theme):
    c = THEMES[theme]
    out = []
    add = out.append

    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="t d">')
    add(f'<title id="t">{escape(data["name"])} on GitHub</title>')
    add(f'<desc id="d">{fmt(s["total"])} contributions since {data["since"]}, '
        f'{fmt(data["commits_year"])} commits in the last year, {fmt(data["prs_merged"])} pull requests merged, '
        f'current streak {s["current"]} days.</desc>')
    add(f'<style>text{{font-family:{FONT}}} .t{{fill:{c["title"]};font-weight:600}} '
        f'.x{{fill:{c["text"]}}} .m{{fill:{c["muted"]}}} .a{{fill:{c["accent"]}}}</style>')
    add(f'<rect x="0.5" y="0.5" width="{WIDTH-1}" height="{HEIGHT-1}" rx="12" fill="{c["bg"]}" stroke="{c["border"]}"/>')

    # Header
    add(f'<text x="24" y="38" class="t" font-size="18">GitHub Activity</text>')
    add(f'<text x="{WIDTH-24}" y="38" class="m" font-size="12" text-anchor="end">'
        f'@{escape(data["login"])} · updated {s["today"].strftime("%-d %b %Y")}</text>')

    # KPI tiles
    tiles = [
        (fmt(s["total"]), "Contributions", f"since {data['since']}"),
        (fmt(data["commits_year"]), "Commits", "last 12 months"),
        (fmt(data["prs_merged"]), "PRs merged", f"of {fmt(data['prs_total'])} opened"),
        (f'{s["current"]}<tspan font-size="15" class="m"> {plural(s["current"], "day")}</tspan>', "Current streak",
         f'longest {s["longest"]} {plural(s["longest"], "day")}'),
    ]
    gap, x0, y0 = 10, 24, 56
    tw = (WIDTH - 2 * x0 - 3 * gap) / 4
    for i, (value, label, sub) in enumerate(tiles):
        x = x0 + i * (tw + gap)
        add(f'<rect x="{x:.1f}" y="{y0}" width="{tw:.1f}" height="92" rx="8" fill="{c["tile"]}" stroke="{c["border"]}"/>')
        add(f'<rect x="{x}" y="{y0+14}" width="3" height="28" rx="1.5" fill="{c["accent"]}"/>')
        add(f'<text x="{x+16}" y="{y0+40}" class="t" font-size="26">{value}</text>')
        add(f'<text x="{x+16}" y="{y0+63}" class="x" font-size="13">{label}</text>')
        add(f'<text x="{x+16}" y="{y0+80}" class="m" font-size="11">{escape(sub)}</text>')

    # Contributions per month
    px, py, pw, ph = 24, 172, 450, 134
    add(f'<text x="{px}" y="{py}" class="x" font-size="13" font-weight="600">Contributions per month</text>')
    add(f'<text x="{px+pw}" y="{py}" class="m" font-size="11" text-anchor="end">'
        f'{fmt(s["year_total"])} in the last 12 months</text>')
    top = max([v for _, v in s["months"]] + [1])
    bw = pw / 12
    base_y = py + ph - 4
    chart_h = ph - 52
    for i, (month, v) in enumerate(s["months"]):
        h = max(2, chart_h * v / top) if v else 2
        bx = px + i * bw + 5
        last = i == 11
        fill = c["accent2"] if last else c["accent"]
        add(f'<rect x="{bx:.1f}" y="{base_y-18-h:.1f}" width="{bw-10:.1f}" height="{h:.1f}" rx="3" '
            f'fill="{fill}" fill-opacity="{1 if v else 0.35}"><title>{month.strftime("%b %Y")}: {fmt(v)}</title></rect>')
        add(f'<text x="{bx+(bw-10)/2:.1f}" y="{base_y}" class="m" font-size="10" text-anchor="middle">'
            f'{month.strftime("%b")}</text>')
        if v:
            add(f'<text x="{bx+(bw-10)/2:.1f}" y="{base_y-22-h:.1f}" class="m" font-size="9" '
                f'text-anchor="middle">{fmt(v)}</text>')

    # Top languages
    lx, lw = 506, WIDTH - 24 - 506
    add(f'<text x="{lx}" y="{py}" class="x" font-size="13" font-weight="600">Top languages</text>')
    bar_y = py + 16
    off = 0.0
    add(f'<clipPath id="lb"><rect x="{lx}" y="{bar_y}" width="{lw}" height="8" rx="4"/></clipPath>'
        f'<g clip-path="url(#lb)"><rect x="{lx}" y="{bar_y}" width="{lw}" height="8" fill="{c["track"]}"/>')
    for name, color, pct in s["langs"]:
        w = lw * pct / 100
        add(f'<rect x="{lx+off:.1f}" y="{bar_y}" width="{w:.1f}" height="8" fill="{color}"/>')
        off += w
    add('</g>')
    for i, (name, color, pct) in enumerate(s["langs"]):
        col, row = i % 2, i // 2
        tx, ty = lx + col * (lw / 2), bar_y + 38 + row * 26
        add(f'<circle cx="{tx+5}" cy="{ty-4}" r="5" fill="{color}"/>')
        add(f'<text x="{tx+16}" y="{ty}" class="x" font-size="12">{escape(name)} '
            f'<tspan class="m">{pct:.1f}%</tspan></text>')

    add('</svg>')
    return "\n".join(out)


def main(argv):
    if len(argv) >= 2 and argv[0] == "--from-json":
        data, out_dir = json.load(open(argv[1])), (argv[2] if len(argv) > 2 else "profile")
    else:
        token = os.environ.get("GH_TOKEN")
        if not argv or not token:
            sys.exit("usage: GH_TOKEN=... render_dashboard.py <login> [out_dir]")
        data, out_dir = fetch(argv[0], token), (argv[1] if len(argv) > 1 else "profile")
    s = summarize(data)
    os.makedirs(out_dir, exist_ok=True)
    for theme in THEMES:
        with open(os.path.join(out_dir, f"dashboard-{theme}.svg"), "w") as f:
            f.write(render(data, s, theme) + "\n")
    print(f"total={s['total']} commits_year={data['commits_year']} merged={data['prs_merged']}/{data['prs_total']} "
          f"streak={s['current']}/{s['longest']} langs={[n for n, _, _ in s['langs']]}")


if __name__ == "__main__":
    main(sys.argv[1:])
