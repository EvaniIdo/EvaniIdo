import calendar
import datetime
import json
import math
import os
import random
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

GITHUB_TOKEN = os.environ.get("PAT_TOKEN") or os.environ.get("GH_PAT") or os.environ.get("GITHUB_TOKEN", "")
GITHUB_USER = os.environ.get("GITHUB_USER", "EvaniIdo")

# O Actions roda em UTC; dias e meses da cidade seguem o horário de Fortaleza.
TZ = datetime.timezone(datetime.timedelta(hours=-3))
MONTHS_BACK = 12
MESES = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho",
         "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]


# ---------------------------------------------------------------- coleta

def http_json(url, payload=None, use_auth=True):
    """Devolve o JSON da resposta, ou None se a requisição falhar."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "github-city-generator",
    }
    if use_auth and GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 409:  # repositório sem nenhum commit
            return []
        if payload is None and use_auth and GITHUB_TOKEN and e.code in (401, 403, 404):
            return http_json(url, use_auth=False)
        print(f"  aviso: HTTP {e.code} em {url.split('?')[0]}", file=sys.stderr)
    except (OSError, ValueError) as e:
        print(f"  aviso: {e} em {url.split('?')[0]}", file=sys.stderr)
    return None


def fetch_pages(url, key=None):
    """Percorre todas as páginas (100 itens cada). None se alguma falhar."""
    items = []
    for page in range(1, 11):
        data = http_json(f"{url}&per_page=100&page={page}")
        chunk = data.get(key) if key and isinstance(data, dict) else data
        if not isinstance(chunk, list):
            return None
        items += chunk
        if len(chunk) < 100:
            break
    return items


def count_by_day(items, year, month):
    counts = {}
    for item in items:
        try:
            raw = item["commit"]["author"]["date"]
            day = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(TZ)
        except (KeyError, TypeError, ValueError):
            continue
        if (day.year, day.month) == (year, month):
            counts[day.day] = counts.get(day.day, 0) + 1
    return counts


def month_range(year, month):
    last_day = calendar.monthrange(year, month)[1]
    return f"{year}-{month:02d}-01T00:00:00-03:00", f"{year}-{month:02d}-{last_day}T23:59:59-03:00"


def fetch_graphql_contributions(username, year, month):
    if not GITHUB_TOKEN:
        return None
    last_day = calendar.monthrange(year, month)[1]
    query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar { weeks { contributionDays { date contributionCount } } }
        }
      }
    }
    """
    data = http_json("https://api.github.com/graphql", {
        "query": query,
        "variables": {
            "login": username,
            "from": f"{year}-{month:02d}-01T00:00:00Z",
            "to": f"{year}-{month:02d}-{last_day}T23:59:59Z",
        },
    })
    try:
        weeks = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
    except (KeyError, TypeError):
        return None
    prefix = f"{year}-{month:02d}-"
    return {int(d["date"][8:]): d["contributionCount"]
            for w in weeks for d in w["contributionDays"] if d["date"].startswith(prefix)}


def fetch_search_commits(username, year, month):
    since, until = month_range(year, month)
    q = urllib.parse.quote(f"author:{username} author-date:{since}..{until}")
    items = fetch_pages(f"https://api.github.com/search/commits?q={q}", "items")
    return None if items is None else count_by_day(items, year, month)


def fetch_repos():
    repos = fetch_pages(f"https://api.github.com/users/{GITHUB_USER}/repos?type=owner")
    return None if repos is None else [r["full_name"] for r in repos]


def fetch_repo_commits(repos, year, month):
    if repos is None:
        return None
    since, until = month_range(year, month)
    args = urllib.parse.urlencode({"author": GITHUB_USER, "since": since, "until": until})
    counts, ok = {}, not repos
    for repo in repos:
        items = fetch_pages(f"https://api.github.com/repos/{repo}/commits?{args}")
        if items is None:
            continue
        ok = True
        for day, n in count_by_day(items, year, month).items():
            counts[day] = counts.get(day, 0) + n
    return counts if ok else None


def commits_by_day(year, month, repos):
    """Maior contagem entre as fontes, por dia. None se todas falharem."""
    sources = [
        fetch_graphql_contributions(GITHUB_USER, year, month),
        fetch_search_commits(GITHUB_USER, year, month),
        fetch_repo_commits(repos, year, month),
    ]
    sources = [s for s in sources if s is not None]
    if not sources:
        return None
    last_day = calendar.monthrange(year, month)[1]
    return {d: max(s.get(d, 0) for s in sources) for d in range(1, last_day + 1)}


# ---------------------------------------------------------------- desenho

W, H = 980, 360
GROUND_Y, ROAD_Y, ROAD_H = 282, 298, 32
LOT_W, GAP, ML = 26, 4, 27
FONT = "ui-monospace,Consolas,monospace"

# (mínimo de commits, rótulo, cor clara, cor escura) — a legenda usa as mesmas cores.
TIERS = [
    (2, "2-3 commits", "#3b82f6", "#1d4ed8"),
    (4, "4-6 commits", "#8b5cf6", "#6d28d9"),
    (7, "7-10 commits", "#14b8a6", "#0f766e"),
    (11, "11+ commits", "#f59e0b", "#b45309"),
]
MIN_H, MAX_H, MAX_COMMITS = 62, 190, 30

NIGHT = ("--sky1:#070b19;--sky2:#2a2463;--far:#1b2148;--near:#141a38;--night:1;--day:0;"
         "--win:#fef08a;--winop:.92;--text:#f8fafc;--muted:#a5b4cf;--grass:#14532d;--shade:.22")
DAY = ("--sky1:#7dd3fc;--sky2:#e0f2fe;--far:#b3daf0;--near:#93c3de;--night:0;--day:1;"
       "--win:#e0f2fe;--winop:.75;--text:#0f172a;--muted:#334155;--grass:#4ade80;--shade:0")

STYLE = f"""<style>
.gc{{{NIGHT};font-family:{FONT}}}
@media (prefers-color-scheme:light){{.gc{{{DAY}}}}}
.gc .night{{opacity:var(--night)}}
.gc .day{{opacity:var(--day)}}
.gc .win{{fill:var(--win);opacity:var(--winop)}}
.gc .far{{fill:var(--far)}}
.gc .near{{fill:var(--near)}}
.gc .grass{{fill:var(--grass)}}
.gc .text{{fill:var(--text)}}
.gc .muted{{fill:var(--muted)}}
.gc .shade{{fill:#020617;opacity:var(--shade)}}
</style>"""


def plural(n):
    return f"{n} commit" if n == 1 else f"{n} commits"


def tier_of(commits):
    return max(i for i, t in enumerate(TIERS) if commits >= t[0])


def building_height(commits):
    """Cresce com os commits (escala log) sem nunca passar do céu disponível."""
    ratio = math.log(max(commits, 2) / 2) / math.log(MAX_COMMITS / 2)
    return round(MIN_H + (MAX_H - MIN_H) * min(1, ratio))


def rect(x, y, w, h, attrs):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" {attrs}/>'


def draw_defs(o):
    o.append('<defs>'
             '<linearGradient id="sky" x2="0" y2="1"><stop stop-color="var(--sky1)"/>'
             '<stop offset="1" stop-color="var(--sky2)"/></linearGradient>'
             '<linearGradient id="beam" x2="0" y2="1"><stop stop-color="#fef08a" stop-opacity=".55"/>'
             '<stop offset="1" stop-color="#fef08a" stop-opacity="0"/></linearGradient>')
    for i, (_, _, light, dark) in enumerate(TIERS):
        o.append(f'<linearGradient id="t{i}" x2="0" y2="1"><stop stop-color="{light}"/>'
                 f'<stop offset="1" stop-color="{dark}"/></linearGradient>')
    o.append('</defs>')


def draw_sky(o, rng):
    o.append(rect(0, 0, W, H, 'fill="url(#sky)"'))
    o.append('<g class="night" fill="#fff">')
    for i in range(80):
        x, y = rng.randint(0, W), rng.randint(0, 200)
        op, r = round(rng.uniform(0.25, 0.9), 2), round(rng.uniform(0.5, 1.4), 1)
        twinkle = (f'<animate attributeName="opacity" values="{op};.1;{op}" dur="{rng.randint(2, 5)}s" '
                   'repeatCount="indefinite"/>') if i % 6 == 0 else ""
        o.append(f'<circle cx="{x}" cy="{y}" r="{r}" opacity="{op}">{twinkle}</circle>')
    o.append('<path d="M120 62A17 17 0 1 0 137 79 13 13 0 1 1 120 62" fill="#e2e8f0"/></g>')
    o.append('<g class="day"><circle cx="120" cy="78" r="30" fill="#fde68a" opacity=".5"/>'
             '<circle cx="120" cy="78" r="21" fill="#fbbf24"/>')
    for x, y, dur in ((180, 96, 90), (520, 70, 120), (800, 110, 105)):
        o.append(f'<path d="M0 0a9 9 0 0 1 9-9 13 13 0 0 1 25-3 10 10 0 0 1 14 12z" fill="#fff" opacity=".85">'
                 f'<animateTransform attributeName="transform" type="translate" '
                 f'values="{x} {y};{W + 10} {y};-60 {y};{x} {y}" keyTimes="0;{(W + 10 - x) / (W + 70):.3f};'
                 f'{(W + 10 - x) / (W + 70):.3f};1" dur="{dur}s" repeatCount="indefinite"/></path>')
    o.append('</g>')


def draw_backdrop(o, rng):
    """Bairro ao fundo: só cenário, não representa commits."""
    for cls, low, high, lit in (("far", 60, 135, 0.10), ("near", 30, 85, 0.16)):
        shape, windows, x = [f"M0 {GROUND_Y}"], [], 0
        while x < W:
            w, h = rng.randint(22, 48), rng.randint(low, high)
            top = GROUND_Y - h
            shape.append(f"V{top}")
            if rng.random() < 0.25:
                shape.append(f"H{x + w // 2 - 1}v-12h2v12")
            x += w
            shape.append(f"H{x}")
            for wy in range(top + 8, GROUND_Y - 10, 11):
                for wx in range(x - w + 5, x - 6, 8):
                    if rng.random() < lit:
                        windows.append(f"M{wx} {wy}h3v4h-3z")
        o.append(f'<path class="{cls}" d="{"".join(shape)}V{GROUND_Y}z"/>')
        o.append(f'<g class="night"><path d="{"".join(windows)}" fill="#fde68a" opacity=".45"/></g>')


def draw_flyers(o):
    o.append('<g class="day">')
    for y, start, dur in ((86, -40, 17), (118, -160, 21)):
        o.append('<path d="M0 0Q3-5 6 0 9-5 12 0 9-2 6-1 3-2 0 0z" fill="#334155">'
                 f'<animateTransform attributeName="transform" type="translate" from="{start} {y}" '
                 f'to="{W + 40} {y - 20}" dur="{dur}s" repeatCount="indefinite"/></path>')
    o.append('</g><g class="night"><g><animateTransform attributeName="transform" type="translate" '
             f'from="-60 62" to="{W + 60} 56" dur="20s" repeatCount="indefinite"/>'
             '<path d="M0 0L-15-2-20-7H-23L-21-2H-35L-37-4H-39L-38 1H-18L-16 4H-13L-14 1z" fill="#94a3b8"/>'
             '<circle cx="-38" cy="-4" r="1.5" fill="#ef4444">'
             '<animate attributeName="opacity" values="0;1;0" dur="1s" repeatCount="indefinite"/></circle></g></g>')


def draw_tree(o, x, size=1.0):
    r = round(6 * size, 1)
    top = GROUND_Y - round(15 * size)
    o.append(f'<path d="M{x} {GROUND_Y}V{top}" stroke="#78350f" stroke-width="2"/>'
             f'<circle cx="{x}" cy="{top - 2}" r="{r}" fill="#15803d"/>'
             f'<circle cx="{x - 2}" cy="{top - 5}" r="{round(r * .65, 1)}" fill="#22c55e"/>')


def draw_lamp(o, x):
    y = GROUND_Y
    o.append(f'<path d="M{x} {y}V{y - 27}q0-4 7-3" fill="none" stroke="#64748b" stroke-width="1.5"/>'
             f'<circle cx="{x + 8}" cy="{y - 28}" r="2" fill="#fef08a"/>'
             f'<path class="night" d="M{x + 7} {y - 27}h2l7 27h-16z" fill="url(#beam)"/>')


def draw_quiet_lot(o, x, day, rng):
    """Dia sem commits: vizinhança baixa, para a rua nunca ficar vazia."""
    y = GROUND_Y
    if day % 5 == 0:
        draw_tree(o, x + 6, 0.8)
        draw_lamp(o, x + 15)
        return
    wall = rng.choice(["#c2785c", "#b8a07a", "#7c93b2", "#8a9a7b", "#a87f9b"])
    kind = rng.choice(["casa", "casa", "sobrado", "loja"])
    h = {"casa": 15, "sobrado": 26, "loja": 18}[kind]
    o.append(rect(x + 2, y - h, 22, h, f'fill="{wall}"'))
    if kind == "loja":
        o.append(rect(x + 5, y - 10, 9, 7, 'class="win"') + rect(x + 17, y - 11, 5, 11, 'fill="#1e293b"'))
        o.append(rect(x + 1, y - h - 2, 24, 3, 'fill="#475569"'))
        for i in range(4):
            o.append(rect(x + 1 + i * 6, y - 14, 6, 4, f'fill="{"#ef4444" if i % 2 == 0 else "#f8fafc"}"'))
    else:
        o.append(f'<path d="M{x} {y - h}l13-10 13 10z" fill="{rng.choice(["#9a3412", "#7f1d1d", "#475569"])}"/>')
        o.append(rect(x + 15, y - 9, 5, 9, 'fill="#451a03"') + rect(x + 6, y - 10, 5, 5, 'class="win"'))
        if kind == "sobrado":
            o.append(rect(x + 6, y - 21, 5, 5, 'class="win"') + rect(x + 15, y - 21, 5, 5, 'class="win"'))
    o.append(rect(x + 2, y - h, 22, h, 'class="shade"'))


def draw_park(o, x):
    y = GROUND_Y
    o.append(rect(x, y - 4, LOT_W, 4, 'fill="#16a34a" rx="1"'))
    o.append(f'<path d="M{x + 2} {y - 9}h8M{x + 3} {y - 9}v5M{x + 9} {y - 9}v5" stroke="#b45309" stroke-width="1.5"/>')
    draw_tree(o, x + 18, 1.25)


def draw_construction(o, x, day):
    y = GROUND_Y
    o.append(f'<g opacity=".8"><path d="M{x + 3} {y}v-30h20v30M{x + 3} {y - 10}h20M{x + 3} {y - 20}h20M{x + 13} {y}v-30" '
             'fill="none" stroke="#94a3b8"/>')
    if day % 3 == 0:
        o.append(f'<path d="M{x + 13} {y - 30}v-28M{x + 5} {y - 54}h24M{x + 13} {y - 58}l12 4M{x + 25} {y - 54}v10" '
                 'fill="none" stroke="#f59e0b" stroke-width="1.5"/>')
    for i in range(5):
        o.append(rect(x + 1 + i * 5, y - 5, 5, 4, f'fill="{"#f59e0b" if i % 2 == 0 else "#1e293b"}"'))
    o.append('</g>')


def draw_building(o, x, commits, rng):
    h, tier = building_height(commits), tier_of(commits)
    y, mid = GROUND_Y - h, x + LOT_W // 2
    dark = TIERS[tier][3]
    style = rng.randrange(4)

    # (colunas, passo x, passo y, largura, altura, chance de acesa)
    cols, dx, dy, ww, wh, chance = [(3, 7, 9, 4, 6, .8), (2, 10, 12, 6, 8, .8),
                                    (2, 10, 13, 8, 9, .75), (2, 10, 14, 6, 8, .85)][style]
    if style == 0:
        o.append(f'<path d="M{mid} {y}v-14" stroke="#94a3b8" stroke-width="1.5"/>'
                 f'<circle cx="{mid}" cy="{y - 14}" r="2" fill="#ef4444">'
                 '<animate attributeName="opacity" values="1;.2;1" dur="2s" repeatCount="indefinite"/></circle>')
    elif style == 1:
        o.append(f'<path d="M{x - 1} {y}l14-10 14 10z" fill="{dark}"/>')
    elif style == 2:
        o.append(rect(x + 4, y - 9, 9, 7, 'fill="#64748b" rx="1"')
                 + f'<path d="M{x + 5} {y}v-3M{x + 12} {y}v-3" stroke="#475569"/>')
    else:
        o.append(f'<path d="M{x + 2} {y}a11 11 0 0 1 22 0z" fill="{dark}"/>')

    o.append(rect(x, y, LOT_W, h, f'fill="url(#t{tier})" rx="1"'))
    left = x + (LOT_W - (cols - 1) * dx - ww) // 2
    for wy in range(y + 7, GROUND_Y - 12 - wh, dy):
        for c in range(cols):
            wx = left + c * dx
            if rng.random() < chance:
                o.append(rect(wx, wy, ww, wh, 'class="win"' + (' rx="3"' if style == 1 else "")))
            else:
                o.append(rect(wx, wy, ww, wh, 'fill="#0f172a" opacity=".35"'))
    o.append(rect(x + LOT_W - 3, y, 3, h, 'opacity=".2"'))
    o.append(rect(mid - 4, GROUND_Y - 9, 8, 9, 'fill="#1e293b"'))

    bw = 10 + 5 * len(str(commits))
    o.append(rect(mid - bw / 2, y - 30, bw, 12, 'fill="#f8fafc" stroke="#0f172a" stroke-width=".7" rx="3"'))
    o.append(f'<text x="{mid}" y="{y - 21}" text-anchor="middle" font-size="9" font-weight="bold" '
             f'fill="#0f172a">{commits}</text>')


def draw_street(o):
    o.append(rect(0, GROUND_Y, W, ROAD_Y - GROUND_Y, 'fill="#475569"'))
    o.append(rect(0, ROAD_Y, W, ROAD_H, 'fill="#1e293b"'))
    o.append(f'<path d="M0 {ROAD_Y + 16}H{W}" stroke="#e2e8f0" stroke-width="1.5" stroke-dasharray="12 12" opacity=".7"/>')


def move(x1, x2, y, dur, delay):
    # begin negativo: o tráfego já aparece distribuído pela rua no primeiro quadro.
    return (f'<animateTransform attributeName="transform" type="translate" from="{x1} {y}" to="{x2} {y}" '
            f'dur="{dur}s" begin="-{delay}s" repeatCount="indefinite"/>')


def draw_traffic(o):
    for i, color in enumerate(["#f472b6", "#2dd4bf", "#c084fc", "#fb923c"]):
        ends = (W + 20, -20) if i % 2 else (-20, W + 20)
        legs = "".join(
            f'<path d="M0-3.5V0"><animateTransform attributeName="transform" type="rotate" '
            f'values="{a} 0 -3.5;{-a} 0 -3.5;{a} 0 -3.5" dur=".6s" repeatCount="indefinite"/></path>' for a in (22, -22))
        o.append(f'<g stroke="{color}" stroke-width="1.6" stroke-linecap="round">{move(*ends, GROUND_Y + 2, 60 + i * 9, 13 + i * 17)}'
                 f'<circle cy="-9" r="1.6" fill="{color}" stroke="none"/><path d="M0-7V-3.5"/>{legs}</g>')
    for i, color in enumerate(["#ef4444", "#3b82f6", "#f59e0b", "#10b981"]):
        right = i % 2 == 1
        ends = (-40, W + 40) if right else (W + 40, -40)
        y = ROAD_Y + (21 if right else 5)
        flip = "" if right else ' transform="scale(-1 1)"'
        o.append(f'<g>{move(*ends, y, 16 + i * 3, 3 + i * 5)}<g{flip}>'
                 f'<path class="night" d="M11 2l22-3v9l-22-4z" fill="#fef08a" opacity=".5"/>'
                 f'<path d="M-11 6V1.500q0-1.500 2-1.500h2l3-4h7l4 4 3 1q1 .5 1 2v3z" fill="{color}"/>'
                 '<path d="M-5 0l2-3h5l3 3z" fill="#e2e8f0" opacity=".8"/>'
                 '<circle cx="-6" cy="6" r="2.400" fill="#020617"/><circle cx="6" cy="6" r="2.400" fill="#020617"/></g></g>')


def draw_legend(o):
    o.append(rect(0, ROAD_Y + ROAD_H, W, H - ROAD_Y - ROAD_H, 'fill="#0f172a"'))
    items = [("#b8a07a", "0 commits (casinhas)"), ("#16a34a", "1 commit (praça)")]
    items += [(light, label) for _, label, light, _ in TIERS]
    x = ML
    for color, label in items:
        o.append(rect(x, H - 20, 10, 9, f'fill="{color}" rx="2"'))
        o.append(f'<text x="{x + 15}" y="{H - 12}" font-size="10" fill="#cbd5e1">{label}</text>')
        x += 172 if len(label) > 16 else 150


def generate_svg(year, month, counts, today, last_active=None):
    last_day = calendar.monthrange(year, month)[1]
    name = f"{MESES[month - 1]} {year}"
    total = sum(counts.values())
    rng = random.Random(year * 100 + month)

    if total:
        active = sum(1 for n in counts.values() if n)
        subtitle = f"{plural(total)} em {active} {'dia' if active == 1 else 'dias'}"
    else:
        subtitle = "Nenhum commit neste mês"
        if last_active and last_active < datetime.date(year, month, 1):
            subtitle += f" · último em {last_active:%d/%m/%Y}"

    o = [f'<svg class="gc" xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
         f'role="img" aria-label="GitHub City, {name}: {subtitle}">', STYLE]
    draw_defs(o)
    draw_sky(o, rng)
    draw_backdrop(o, rng)
    draw_flyers(o)
    o.append(f'<text class="text" x="{W // 2}" y="26" text-anchor="middle" font-size="16" font-weight="bold">'
             f'🏙️ GitHub City — {name}</text>')
    o.append(f'<text class="muted" x="{W // 2}" y="43" text-anchor="middle" font-size="11">{subtitle}</text>')
    o.append(rect(0, GROUND_Y - 3, W, 3, 'class="grass"'))
    draw_street(o)

    # Centraliza o quarteirão: meses têm de 28 a 31 dias.
    start = (W - (last_day * (LOT_W + GAP) - GAP)) // 2
    for d in range(1, last_day + 1):
        x, commits = start + (d - 1) * (LOT_W + GAP), counts.get(d, 0)
        date = datetime.date(year, month, d)
        lot_rng = random.Random(date.toordinal())
        future = date > today
        o.append(f'<g class="lot"><title>{d:02d}/{month:02d}: {"em construção" if future else plural(commits)}</title>')
        if future:
            draw_construction(o, x, d)
        elif commits == 0:
            draw_quiet_lot(o, x, d, lot_rng)
        elif commits == 1:
            draw_park(o, x)
        else:
            draw_building(o, x, commits, lot_rng)
        mid = x + LOT_W // 2
        if date == today:
            o.append(rect(mid - 10, GROUND_Y + 2, 20, 12, 'fill="#f59e0b" rx="3"'))
        color = "#0f172a" if date == today else "#e2e8f0"
        o.append(f'<text x="{mid}" y="{GROUND_Y + 12}" text-anchor="middle" font-size="10" font-weight="bold" '
                 f'fill="{color}">{d}</text></g>')

    draw_traffic(o)
    draw_legend(o)
    o.append("</svg>")
    return "\n".join(o)


# ---------------------------------------------------------------- página

PAGE = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GitHub City — __USER__</title>
<style>
:root { color-scheme: light dark; --bg: #eef4fa; --card: #fff; --line: #cbd5e1; --ink: #0f172a; --soft: #475569; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #070b19; --card: #0f172a; --line: #26334d; --ink: #f8fafc; --soft: #a5b4cf; }
}
* { box-sizing: border-box; margin: 0; }
body { background: var(--bg); color: var(--ink); font-family: ui-monospace, Consolas, monospace; padding: 28px 16px; }
main { max-width: 1100px; margin: auto; }
header { display: flex; flex-wrap: wrap; gap: 16px; justify-content: space-between; align-items: center; margin-bottom: 18px; }
h1 { font-size: 1.4rem; }
nav { display: flex; gap: 8px; max-width: 100%; }
nav select { flex: 1; min-width: 0; }
button, select { font: inherit; color: inherit; background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 9px 13px; cursor: pointer; }
button:disabled { opacity: .4; cursor: default; }
:focus-visible { outline: 2px solid #3b82f6; outline-offset: 2px; }
#city { overflow-x: auto; border: 1px solid var(--line); border-radius: 12px; }
#city svg { display: block; width: 100%; min-width: 760px; height: auto; }
.lot:hover { filter: brightness(1.25); }
dl { display: flex; flex-wrap: wrap; gap: 12px 40px; margin-top: 18px; }
dt { color: var(--soft); font-size: .85rem; }
dd { font-size: 1.15rem; font-weight: bold; margin-top: 3px; }
</style>
</head>
<body>
<main>
<header>
  <h1>🏙️ GitHub City — __USER__</h1>
  <nav aria-label="Escolher mês">
    <button id="prev" aria-label="Mês anterior">←</button>
    <select id="sel" aria-label="Mês"></select>
    <button id="next" aria-label="Próximo mês">→</button>
  </nav>
</header>
<div id="city" tabindex="0" aria-label="Cidade do mês"></div>
<dl id="stats"></dl>
</main>
<script>
const MONTHS = __DATA__;
const $ = id => document.getElementById(id);
const sel = $("sel");
MONTHS.forEach((m, i) => sel.add(new Option(m.label, i)));

function show(i) {
  const m = MONTHS[i];
  sel.value = i;
  $("prev").disabled = i === MONTHS.length - 1;
  $("next").disabled = i === 0;
  $("city").innerHTML = m.svg;
  $("stats").innerHTML = m.stats.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
  history.replaceState(null, "", "#" + m.key);
}
sel.onchange = () => show(+sel.value);
$("prev").onclick = () => show(+sel.value + 1);
$("next").onclick = () => show(+sel.value - 1);
show(Math.max(0, MONTHS.findIndex(m => "#" + m.key === location.hash)));
</script>
</body>
</html>
"""


def month_stats(month, counts):
    active = [d for d in sorted(counts) if counts[d]]
    streak = best_streak = 0
    for d in sorted(counts):
        streak = streak + 1 if counts[d] else 0
        best_streak = max(best_streak, streak)
    best = max(active, key=counts.get, default=None)
    return [
        ["Commits", sum(counts.values())],
        ["Dias ativos", len(active)],
        ["Maior sequência", f"{best_streak} {'dia' if best_streak == 1 else 'dias'}"],
        ["Melhor dia", f"{best:02d}/{month:02d} ({counts[best]})" if best else "—"],
    ]


def generate_html(all_data, today, last_active=None):
    months = []
    for key in sorted(all_data, reverse=True):
        year, month = map(int, key.split("-"))
        counts = all_data[key]
        months.append({
            "key": key,
            "label": f"{MESES[month - 1]} {year} · {plural(sum(counts.values()))}",
            "stats": month_stats(month, counts),
            "svg": generate_svg(year, month, counts, today, last_active),
        })
    data = json.dumps(months, ensure_ascii=False).replace("</", "<\\/")
    return PAGE.replace("__USER__", GITHUB_USER).replace("__DATA__", data)


# ---------------------------------------------------------------- caminhos procedurais

def generate_procedural_paths_svg():
    TILE = 24
    COLS = 33
    ROWS = 11

    def slide_dest(grid, cx, cy, dx, dy):
        tx, ty = cx, cy
        while True:
            nx, ny = tx + dx, ty + dy
            if not (0 <= nx < COLS and 0 <= ny < ROWS):
                break
            if grid[ny][nx] == 0:
                break
            tx, ty = nx, ny
        return tx, ty

    def slide_cells(cx, cy, tx, ty):
        dx = 0 if tx == cx else (1 if tx > cx else -1)
        dy = 0 if ty == cy else (1 if ty > cy else -1)
        cells, x, y = [], cx, cy
        while (x, y) != (tx, ty):
            x += dx; y += dy
            cells.append((x, y))
        return cells

    def carve_maze():
        W, H = COLS, ROWS
        g = [[0]*W for _ in range(H)]
        room_cells = [(c, r) for r in range(1, H, 2) for c in range(1, W, 2)]
        in_maze = set()
        start = random.choice(room_cells)
        in_maze.add(start)
        g[start[1]][start[0]] = 1

        frontiers = []
        def add_frontiers(rc):
            c, r = rc
            for dc, dr in [(2,0),(-2,0),(0,2),(0,-2)]:
                nc, nr = c+dc, r+dr
                if 0 < nc < W and 0 < nr < H and (nc,nr) not in in_maze:
                    frontiers.append(((c+dc//2, r+dr//2), (nc, nr)))

        add_frontiers(start)
        while frontiers:
            random.shuffle(frontiers)
            wall, nxt = frontiers.pop()
            if nxt in in_maze:
                continue
            in_maze.add(nxt)
            g[nxt[1]][nxt[0]] = 1
            g[wall[1]][wall[0]] = 1
            add_frontiers(nxt)

        wall_candidates = [(c, r) for r in range(1, H-1) for c in range(1, W-1) if g[r][c] == 0]
        random.shuffle(wall_candidates)
        n_extra = max(6, len(wall_candidates) * 18 // 100)
        opened = 0
        for c, r in wall_candidates:
            if opened >= n_extra:
                break
            neighbors_open = sum(
                1 for dc, dr in [(1,0),(-1,0),(0,1),(0,-1)]
                if 0 <= c+dc < W and 0 <= r+dr < H and g[r+dr][c+dc] == 1
            )
            if neighbors_open >= 2:
                g[r][c] = 1
                opened += 1
        return g

    def build_room():
        for attempt in range(150):
            grid = carve_maze()
            all_stops = set()
            for r in range(1, ROWS-1):
                for c in range(1, COLS-1):
                    if grid[r][c] == 1:
                        for dx, dy in [(1,0),(-1,0),(0,1),(0,-1)]:
                            if grid[r+dy][c+dx] == 0:
                                all_stops.add((c, r))
                                break
                                
            adj = {p: [] for p in all_stops}
            for (cx, cy) in all_stops:
                for dx, dy in [(1,0),(-1,0),(0,1),(0,-1)]:
                    tx, ty = slide_dest(grid, cx, cy, dx, dy)
                    if (tx, ty) != (cx, cy) and (tx, ty) in all_stops:
                        adj[(cx, cy)].append(((tx, ty), slide_cells(cx, cy, tx, ty)))

            index = 0
            indices, lowlink = {}, {}
            on_stack = set()
            stack, sccs = [], []

            def strongconnect(v):
                nonlocal index
                indices[v] = index
                lowlink[v] = index
                index += 1
                stack.append(v)
                on_stack.add(v)

                for dest, _ in adj.get(v, []):
                    if dest not in indices:
                        strongconnect(dest)
                        lowlink[v] = min(lowlink[v], lowlink[dest])
                    elif dest in on_stack:
                        lowlink[v] = min(lowlink[v], indices[dest])

                if lowlink[v] == indices[v]:
                    scc = []
                    while True:
                        w = stack.pop()
                        on_stack.remove(w)
                        scc.append(w)
                        if w == v:
                            break
                    sccs.append(scc)

            for p in all_stops:
                if p not in indices:
                    strongconnect(p)

            sccs.sort(key=len, reverse=True)
            if not sccs or len(sccs[0]) < 8:
                continue

            best_scc = set(sccs[0])
            min_c = min(c for c, r in best_scc)
            max_c = max(c for c, r in best_scc)
            min_span = 20 if attempt < 40 else 14
            if (max_c - min_c) < min_span:
                continue

            scc_adj = {}
            for p in best_scc:
                scc_adj[p] = [(dest, cells) for dest, cells in adj[p] if dest in best_scc]

            crossed_cells = set()
            for src, edges in scc_adj.items():
                crossed_cells.add(src)
                for dest, cells in edges:
                    crossed_cells.add(dest)
                    crossed_cells.update(cells)

            new_grid = [row[:] for row in grid]
            for r in range(ROWS):
                for c in range(COLS):
                    if (c, r) not in crossed_cells:
                        new_grid[r][c] = 0

            valid = True
            for p in best_scc:
                for (dest, cells) in scc_adj[p]:
                    dx = 0 if dest[0] == p[0] else (1 if dest[0] > p[0] else -1)
                    dy = 0 if dest[1] == p[1] else (1 if dest[1] > p[1] else -1)
                    t_dest = slide_dest(new_grid, p[0], p[1], dx, dy)
                    if t_dest != dest:
                        valid = False
                        break
                if not valid:
                    break
            
            if not valid:
                continue

            start = random.choice(list(best_scc))
            all_coins = set(crossed_cells) - {start}
            coins = set(all_coins)
            path = [start]
            cur = start
            
            while coins:
                queue = [(cur, [])]
                visited = {cur}
                found = None
                while queue:
                    pos, steps = queue.pop(0)
                    for dest, cells in scc_adj.get(pos, []):
                        if any(c in coins for c in cells):
                            found = steps + [pos, dest]
                            break
                        if dest not in visited:
                            visited.add(dest)
                            queue.append((dest, steps + [pos]))
                    if found:
                        break
                if not found:
                    break
                for i in range(len(found) - 1):
                    p1, p2 = found[i], found[i+1]
                    for cell in slide_cells(p1[0], p1[1], p2[0], p2[1]):
                        coins.discard(cell)
                    path.append(p2)
                cur = found[-1]

            min_coins = 40 if attempt < 40 else 25
            min_path = 12 if attempt < 40 else 8
            if len(all_coins) >= min_coins and len(path) >= min_path:
                return new_grid, path, start[0], start[1], all_coins

        raise RuntimeError("Failed to generate procedural room")

    num_rooms = 3
    rooms = []
    for _ in range(num_rooms):
        grid, path, start_x, start_y, coins = build_room()
        rooms.append({
            "grid": grid,
            "path": path,
            "start": (start_x, start_y),
            "coins": list(coins)
        })
        
    v = 10.0
    pause = 0.12

    room_durations = []
    for r_data in rooms:
        path = r_data["path"]
        raw_durations = []
        for i in range(len(path) - 1):
            x1, y1 = path[i]
            x2, y2 = path[i+1]
            d = abs(x2 - x1) + abs(y2 - y1)
            raw_durations.append(d / v + pause)
        total_raw = sum(raw_durations) if raw_durations else 1.0
        room_durations.append(0.4 + total_raw + 0.8)

    total_duration = sum(room_durations)
    
    styles = []
    keyframe_animations = []
    
    accumulated_time = 0.0
    for idx, r_data in enumerate(rooms):
        path = r_data["path"]
        grid = r_data["grid"]
        start_x, start_y = r_data["start"]
        room_duration = room_durations[idx]
        room_start_time = accumulated_time
        room_end_time = accumulated_time + room_duration
        accumulated_time += room_duration
        
        timeline = []
        cur_t = 0.4
        timeline.append({"time": cur_t, "x": start_x, "y": start_y, "scale": (1.0, 1.0), "dir": (1, 0)})
        
        dots_collected = {}
        
        for i in range(len(path) - 1):
            x1, y1 = path[i]
            x2, y2 = path[i+1]
            dx = x2 - x1
            dy = y2 - y1
            d = abs(dx) + abs(dy)
            dir_norm = (1 if dx > 0 else (-1 if dx < 0 else 0), 1 if dy > 0 else (-1 if dy < 0 else 0))
            
            slide_dur = d / v
            pause_dur = pause
            
            if x1 == x2:
                step = 1 if y2 > y1 else -1
                for cy in range(y1 + step, y2 + step, step):
                    dist = abs(cy - y1)
                    t_collect = cur_t + (dist / d) * slide_dur
                    if (x1, cy) not in dots_collected:
                        dots_collected[(x1, cy)] = t_collect
            else:
                step = 1 if x2 > x1 else -1
                for cx in range(x1 + step, x2 + step, step):
                    dist = abs(cx - x1)
                    t_collect = cur_t + (dist / d) * slide_dur
                    if (cx, y1) not in dots_collected:
                        dots_collected[(cx, y1)] = t_collect
                        
            cur_t += slide_dur
            timeline.append({"time": cur_t, "x": x2, "y": y2, "scale": (1.0, 1.0), "dir": dir_norm})
            
            if dx != 0:
                sq_x, sq_y = 0.8, 1.2
                st_x, st_y = 1.1, 0.95
            else:
                sq_x, sq_y = 1.2, 0.8
                st_x, st_y = 0.95, 1.1
                
            timeline.append({"time": cur_t + 0.04, "x": x2, "y": y2, "scale": (sq_x, sq_y), "dir": dir_norm})
            timeline.append({"time": cur_t + 0.08, "x": x2, "y": y2, "scale": (st_x, st_y), "dir": dir_norm})
            
            cur_t += pause_dur
            timeline.append({"time": cur_t, "x": x2, "y": y2, "scale": (1.0, 1.0), "dir": dir_norm})
            
        room_start_pct = (room_start_time / total_duration) * 100.0
        room_end_pct = (room_end_time / total_duration) * 100.0
        
        player_kf = []
        for step in timeline:
            t_abs = room_start_time + step["time"]
            pct = (t_abs / total_duration) * 100.0
            px = step["x"] * TILE + TILE / 2
            py = step["y"] * TILE + TILE / 2
            sx, sy = step["scale"]
            player_kf.append(f"      {pct:.2f}% {{ transform: translate({px}px, {py}px) scale({sx}, {sy}); opacity: 1; }}")
            
        player_kf_full = []
        if room_start_pct > 0:
            player_kf_full.append(f"      0.0% {{ transform: translate(0px, 0px) scale(0); opacity: 0; }}")
            player_kf_full.append(f"      {room_start_pct - 0.01:.2f}% {{ transform: translate(0px, 0px) scale(0); opacity: 0; }}")
        player_kf_full.extend(player_kf)
        if room_end_pct < 100:
            player_kf_full.append(f"      {room_end_pct:.2f}% {{ transform: translate(0px, 0px) scale(0); opacity: 0; }}")
            player_kf_full.append(f"      100.0% {{ transform: translate(0px, 0px) scale(0); opacity: 0; }}")
            
        kf_name = f"player-anim-{idx}"
        keyframe_animations.append(f"    @keyframes {kf_name} {{")
        keyframe_animations.extend(player_kf_full)
        keyframe_animations.append(f"    }}")
        styles.append(f"    #player-{idx} {{ animation: {kf_name} {total_duration:.2f}s infinite linear; }}")
        
        room_kf_name = f"room-fade-{idx}"
        room_kf = [
            f"    @keyframes {room_kf_name} {{",
            f"      0% {{ opacity: 0; pointer-events: none; }}",
        ]
        if room_start_pct > 0:
            room_kf.append(f"      {room_start_pct - 1.5:.2f}% {{ opacity: 0; pointer-events: none; }}")
        room_kf.append(f"      {room_start_pct:.2f}% {{ opacity: 1; pointer-events: auto; }}")
        room_kf.append(f"      {room_end_pct - 1.5:.2f}% {{ opacity: 1; pointer-events: auto; }}")
        room_kf.append(f"      {room_end_pct:.2f}% {{ opacity: 0; pointer-events: none; }}")
        room_kf.append(f"      100% {{ opacity: 0; pointer-events: none; }}")
        room_kf.append(f"    }}")
        keyframe_animations.extend(room_kf)
        styles.append(f"    #room-{idx} {{ animation: {room_kf_name} {total_duration:.2f}s infinite linear; }}")
        
        for (dc, dr), t_c in dots_collected.items():
            t_abs = room_start_time + t_c
            pct = (t_abs / total_duration) * 100.0
            
            dot_kf_name = f"dot-anim-{idx}-{dc}-{dr}"
            dot_kf = [
                f"    @keyframes {dot_kf_name} {{",
                f"      0% {{ transform: scale(1); opacity: 1; }}",
            ]
            if room_start_pct > 0:
                dot_kf.append(f"      {room_start_pct:.2f}% {{ transform: scale(1); opacity: 1; }}")
            dot_kf.append(f"      {pct:.2f}% {{ transform: scale(1); opacity: 1; }}")
            dot_kf.append(f"      {pct+1.0:.2f}% {{ transform: scale(0); opacity: 0; }}")
            dot_kf.append(f"      100% {{ transform: scale(0); opacity: 0; }}")
            dot_kf.append(f"    }}")
            
            keyframe_animations.extend(dot_kf)
            cx = dc * TILE + TILE / 2
            cy = dr * TILE + TILE / 2
            styles.append(f"    #dot-{idx}-{dc}-{dr} {{ animation: {dot_kf_name} {total_duration:.2f}s infinite linear; transform-origin: {cx}px {cy}px; }}")

    svg = []
    svg.append('<svg xmlns="http://www.w3.org/2000/svg" width="830" height="344" viewBox="0 0 830 344">')
    svg.append('  <defs>')
    svg.append('    <filter id="botGlow" x="-50%" y="-50%" width="200%" height="200%">')
    svg.append('      <feGaussianBlur stdDeviation="2" result="blur"/>')
    svg.append('      <feMerge>')
    svg.append('        <feMergeNode in="blur"/>')
    svg.append('        <feMergeNode in="SourceGraphic"/>')
    svg.append('      </feMerge>')
    svg.append('    </filter>')
    svg.append('    <clipPath id="gridClip">')
    svg.append('      <rect x="0" y="0" width="792" height="264" rx="4"/>')
    svg.append('    </clipPath>')
    svg.append('  </defs>')
    
    svg.append('  <style>')
    svg.extend(styles)
    svg.extend(keyframe_animations)
    svg.append('  </style>')
    
    svg.append('  <rect width="830" height="344" fill="#070b19" rx="10" stroke="#1e293b" stroke-width="1.5"/>')
    svg.append('  <rect x="1" y="1" width="828" height="42" fill="#0f172a" rx="9" stroke="#1e293b" stroke-width="0.5"/>')
    svg.append('  <text x="30" y="27" font-size="13" fill="#f8fafc" font-family="monospace" font-weight="bold">🤖 Caminhos Procedurais — Autoplay Bot</text>')
    svg.append('  <rect x="660" y="14" width="140" height="20" rx="10" fill="#1e293b" stroke="#334155" stroke-width="0.8"/>')
    svg.append('  <circle cx="673" cy="24" r="3" fill="#10b981"/>')
    svg.append('  <text x="684" y="27" font-size="9" fill="#94a3b8" font-family="monospace">AUTOPLAY BOT</text>')
    
    svg.append('  <g transform="translate(19, 48)">')
    svg.append('    <rect width="792" height="264" fill="#070b14" stroke="#1e293b" stroke-width="1.5" rx="4"/>')
    
    for idx, r_data in enumerate(rooms):
        grid = r_data["grid"]
        svg.append(f'    <g id="room-{idx}" clip-path="url(#gridClip)">')
        
        for r in range(ROWS):
            for c in range(COLS):
                val = grid[r][c]
                x = c * TILE
                y = r * TILE
                if val == 0:
                    svg.append(f'      <rect x="{x}" y="{y}" width="24" height="24" fill="#0d1527" stroke="#1e293b" stroke-width="0.8" rx="3"/>')
                    svg.append(f'      <rect x="{x+2}" y="{y+2}" width="20" height="20" fill="none" stroke="#152238" stroke-width="0.5" rx="2"/>')
                elif val == 1:
                    if (c, r) in r_data["coins"]:
                        svg.append(f'      <circle id="dot-{idx}-{c}-{r}" cx="{x+12}" cy="{y+12}" r="2.5" fill="#f59e0b"/>')
                        
        svg.append(f'      <g id="player-{idx}" filter="url(#botGlow)">')
        svg.append('        <rect x="-9" y="-9" width="18" height="18" rx="4" fill="#0f172a" stroke="#38bdf8" stroke-width="1.4"/>')
        svg.append('        <circle cx="-5" cy="-5" r="1.2" fill="#38bdf8" opacity="0.8"/>')
        svg.append('        <circle cx="5" cy="-5" r="1.2" fill="#38bdf8" opacity="0.8"/>')
        svg.append('        <circle cx="-5" cy="5" r="1.2" fill="#38bdf8" opacity="0.8"/>')
        svg.append('        <circle cx="5" cy="5" r="1.2" fill="#38bdf8" opacity="0.8"/>')
        svg.append('        <circle cx="0" cy="0" r="3.5" fill="#38bdf8"/>')
        svg.append('        <circle cx="0" cy="0" r="1.5" fill="#f0f9ff"/>')
        svg.append('      </g>')
        svg.append('    </g>')
        
    svg.append('  </g>')
    
    svg.append('  <rect x="19" y="48" width="792" height="264" fill="none" stroke="#1e293b" stroke-width="1.5" rx="4"/>')
    svg.append('  <text x="415" y="331" text-anchor="middle" font-size="9" fill="#64748b" font-family="monospace">🏙️ Quarteirões Urbanos • 🧭 Algoritmo Conexo SCC • ⚡ Resolução em Tempo Real</text>')
    svg.append('</svg>')
    
    return "\n".join(svg)

def generate_tomb_svg():
    return generate_procedural_paths_svg()

def load_existing_data(output_dir):
    """Histórico já publicado, com os dias convertidos para int."""
    raw = None
    try:
        with open(os.path.join(output_dir, "data.json"), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        try:
            raw = json.loads(subprocess.check_output(
                ["git", "show", "origin/stats:data.json"], stderr=subprocess.DEVNULL))
        except (OSError, ValueError, subprocess.CalledProcessError):
            pass
    if not isinstance(raw, dict):
        return {}
    return {key: {int(d): n for d, n in days.items()} for key, days in raw.items()}


def write(output, name, content):
    with open(os.path.join(output, name), "w", encoding="utf-8") as f:
        f.write(content)


def main():
    today = datetime.datetime.now(TZ).date()
    output = "dist"
    os.makedirs(output, exist_ok=True)

    # Parte do histórico publicado: meses fora da janela de busca são preservados.
    all_data = load_existing_data(output)
    repos = fetch_repos()
    for i in range(MONTHS_BACK):
        y, m = divmod(today.year * 12 + today.month - 1 - i, 12)
        m += 1
        key = f"{y}-{m:02d}"
        old, new = all_data.get(key), commits_by_day(y, m, repos)
        if new is None and old is None:
            if i == 0:
                sys.exit("Nenhuma fonte de commits respondeu; mantendo a cidade já publicada.")
            print(f"  {key}: sem dados, tentando de novo na próxima execução")
            continue
        old, new = old or {}, new or {}
        all_data[key] = {d: max(old.get(d, 0), new.get(d, 0))
                         for d in range(1, calendar.monthrange(y, m)[1] + 1)}
        print(f"  {key}: {plural(sum(all_data[key].values()))}")

    last_active = max((datetime.date(*map(int, key.split("-")), d)
                       for key, days in all_data.items() for d, n in days.items() if n), default=None)
    cur = f"{today:%Y-%m}"
    write(output, "data.json", json.dumps(all_data, sort_keys=True))
    write(output, "skyline_v3.svg", generate_svg(today.year, today.month, all_data[cur], today, last_active))
    write(output, "index.html", generate_html(all_data, today, last_active))

    # Sorteio de labirinto pode falhar; isso não deve impedir a cidade de ser publicada.
    try:
        procedural_svg = generate_procedural_paths_svg()
    except RuntimeError as e:
        print(f"  aviso: {e}", file=sys.stderr)
    else:
        for name in ("tomb_v1.svg", "caminhos_v1.svg", "caminhos_v2.svg", "caminhos_v3.svg"):
            write(output, name, procedural_svg)

    print("Concluído!")


if __name__ == "__main__":
    main()
