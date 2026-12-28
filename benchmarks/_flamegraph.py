"""Zero-dependency Brendan Gregg / Go pprof interactive SVG & HTML FlameGraph writer.

Generates:
  - `.folded` stack files (`f1;f2;f3 value`) compatible with `flamegraph.pl`,
    Speedscope, and `pprof`.
  - Self-contained interactive `.svg` FlameGraphs (click-to-zoom, hover details
    bar, regex search + matched-% summary, warm flame color palette).
  - Multi-profile `index.html` (`go tool pprof -http` style switcher across
    CPU, Alloc Objects, Alloc Space, and In-Use Space across benchmark targets).
"""

import hashlib
from html import escape
import json
from pathlib import Path


def write_folded(path: Path, stacks: list, scale: float = 1.0) -> None:
    lines = []
    for frames, val in stacks:
        scaled = val * scale
        if frames and scaled > 0:
            lines.append(f"{';'.join(frames)} {scaled:.4f}")
    lines.sort()
    path.write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')


def build_flame_tree(stacks: list) -> dict:
    root = {'name': 'root', 'val': 0.0, 'self': 0.0, 'children': {}}
    for frames, raw_val in stacks:
        val = float(raw_val)
        if not frames or val <= 0:
            continue
        root['val'] += val
        cur = root
        for frame in frames:
            ch = cur['children'].get(frame)
            if ch is None:
                ch = {'name': frame, 'val': 0.0, 'self': 0.0, 'children': {}}
                cur['children'][frame] = ch
            ch['val'] += val
            cur = ch
        cur['self'] += val
    return root


def _flatten_tree(node: dict, depth: int, x0: float, total: float, out: list) -> int:
    max_d = depth
    children = sorted(node['children'].values(), key=lambda c: c['name'])
    cx = x0
    for ch in children:
        w = ch['val'] / total if total > 0 else 0.0
        if w >= 0.0004:
            out.append({
                'name': ch['name'],
                'depth': depth,
                'x': round(cx, 6),
                'w': round(w, 6),
                'val': ch['val'],
                'self': ch['self'],
            })
            sub_d = _flatten_tree(ch, depth + 1, cx, total, out)
            if sub_d > max_d:
                max_d = sub_d
        cx += w
    return max_d


def _flame_color(name: str) -> str:
    h = int(hashlib.md5(name.encode('utf-8')).hexdigest()[:8], 16)
    v1, v2 = (h & 0xFF) / 255.0, ((h >> 8) & 0xFF) / 255.0
    if name.startswith('maat/maat.py') or name.startswith('maat/validations.py'):
        r, g, b = int(230 + 22 * v1), int(155 + 55 * v2), int(30 + 25 * v1)
    elif name.startswith('maat/adaptors/'):
        r, g, b = int(225 + 28 * v1), int(78 + 65 * v2), int(42 + 30 * v1)
    elif name.startswith('benchmarks/'):
        r, g, b = int(110 + 40 * v1), int(148 + 45 * v2), int(195 + 35 * v1)
    else:
        r, g, b = int(205 + 45 * v1), int(110 + 80 * v2), int(45 + 40 * v2)
    return f'rgb({r},{g},{b})'


_SVG_SCRIPT = """<![CDATA[
(function() {
  const svg = document.documentElement;
  const frames = Array.from(svg.querySelectorAll('.fg-node'));
  const details = svg.getElementById('fg-details');
  const matchTxt = svg.getElementById('fg-match');
  const resetBtn = svg.getElementById('fg-reset');
  const searchBtn = svg.getElementById('fg-search');
  const X_PAD = 10;
  const W_TOT = parseFloat(svg.getAttribute('data-plot-w'));
  const UNIT = svg.getAttribute('data-unit');
  const TOTAL = parseFloat(svg.getAttribute('data-total'));

  function fmt(v) {
    return v >= 100 ? v.toFixed(1) : v.toFixed(3);
  }

  function layout(zx, zw, zdepth) {
    frames.forEach(function(g) {
      const x = parseFloat(g.getAttribute('data-x'));
      const w = parseFloat(g.getAttribute('data-w'));
      const d = parseInt(g.getAttribute('data-d'), 10);
      const rect = g.querySelector('rect');
      const txt = g.querySelector('text');
      if (x + w <= zx + 1e-7 || x >= zx + zw - 1e-7) {
        g.style.display = 'none';
        return;
      }
      const clX = Math.max(x, zx);
      const clW = Math.min(x + w, zx + zw) - clX;
      const px = X_PAD + ((clX - zx) / zw) * W_TOT;
      const pw = Math.max(0.8, (clW / zw) * W_TOT);
      g.style.display = 'block';
      g.style.opacity = d < zdepth ? '0.55' : '1';
      rect.setAttribute('x', px.toFixed(2));
      rect.setAttribute('width', Math.max(0.5, pw - 0.8).toFixed(2));
      const full = g.getAttribute('data-name');
      const maxChars = Math.floor((pw - 6) / 6.6);
      if (maxChars >= 3) {
        txt.setAttribute('x', (px + 3).toFixed(2));
        txt.textContent = full.length > maxChars ? full.slice(0, maxChars - 1) + '…' : full;
      } else {
        txt.textContent = '';
      }
    });
  }

  frames.forEach(function(g) {
    g.addEventListener('mouseenter', function() {
      const nm = g.getAttribute('data-name');
      const v = parseFloat(g.getAttribute('data-val'));
      const s = parseFloat(g.getAttribute('data-self'));
      const cp = TOTAL > 0 ? (v / TOTAL * 100).toFixed(1) : '0.0';
      const fp = TOTAL > 0 ? (s / TOTAL * 100).toFixed(1) : '0.0';
      details.textContent = nm + '  —  cum: ' + fmt(v) + ' ' + UNIT + ' (' + cp + '%),  flat: ' + fmt(s) + ' ' + UNIT + ' (' + fp + '%)';
    });
    g.addEventListener('click', function() {
      const x = parseFloat(g.getAttribute('data-x'));
      const w = parseFloat(g.getAttribute('data-w'));
      const d = parseInt(g.getAttribute('data-d'), 10);
      resetBtn.style.display = (d === 0 && w >= 0.9999) ? 'none' : 'block';
      layout(x, w, d);
    });
  });

  resetBtn.addEventListener('click', function() {
    resetBtn.style.display = 'none';
    layout(0, 1, 0);
  });

  searchBtn.addEventListener('click', function() {
    const term = window.prompt('Search frames (regex or substring, empty to clear):', '');
    if (term === null) return;
    if (!term.trim()) {
      frames.forEach(function(g) {
        const r = g.querySelector('rect');
        r.setAttribute('fill', g.getAttribute('data-fill'));
      });
      matchTxt.textContent = '';
      return;
    }
    let re;
    try { re = new RegExp(term, 'i'); } catch (e) { re = new RegExp(term.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&'), 'i'); }
    const intervals = [];
    frames.forEach(function(g) {
      const r = g.querySelector('rect');
      if (re.test(g.getAttribute('data-name'))) {
        r.setAttribute('fill', 'rgb(230,0,230)');
        const x = parseFloat(g.getAttribute('data-x'));
        const w = parseFloat(g.getAttribute('data-w'));
        intervals.push([x, x + w]);
      } else {
        r.setAttribute('fill', g.getAttribute('data-fill'));
      }
    });
    intervals.sort(function(a, b) { return a[0] - b[0]; });
    let covered = 0, curS = -1, curE = -1;
    intervals.forEach(function(iv) {
      if (iv[0] > curE) {
        if (curE > curS) covered += (curE - curS);
        curS = iv[0]; curE = iv[1];
      } else if (iv[1] > curE) {
        curE = iv[1];
      }
    });
    if (curE > curS) covered += (curE - curS);
    matchTxt.textContent = 'Matched: ' + (covered * 100).toFixed(1) + '%';
  });

  layout(0, 1, 0);
})();
]]>"""


def render_flamegraph_svg(title: str, subtitle: str, unit: str, stacks: list, width: int = 1200) -> str:
    root = build_flame_tree(stacks)
    total = root['val']
    nodes = [{
        'name': f'all ({total:.1f} {unit})',
        'depth': 0,
        'x': 0.0,
        'w': 1.0,
        'val': total,
        'self': 0.0,
    }]
    max_depth = _flatten_tree(root, 1, 0.0, total, nodes) if total > 0 else 1
    row_h = 20
    top_pad, bot_pad, x_pad = 66, 36, 10
    plot_w = width - 2 * x_pad
    height = top_pad + (max_depth + 1) * row_h + bot_pad
    base_y = height - bot_pad - row_h

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" '
        f'data-plot-w="{plot_w}" data-unit="{escape(unit)}" data-total="{total:.6f}" '
        f'style="font-family:ui-monospace,SFMono-Regular,Menlo,monospace;background:#fdfbf7;border:1px solid #e5e0d5;border-radius:6px">',
        f'<rect width="{width}" height="{height}" fill="#fdfbf7" rx="6"/>',
        f'<text x="{width / 2:.0f}" y="24" text-anchor="middle" font-size="15" font-weight="700" fill="#1c1917">{escape(title)}</text>',
        f'<text x="{width / 2:.0f}" y="42" text-anchor="middle" font-size="12" fill="#57534e">{escape(subtitle)}</text>',
        '<g id="fg-reset" style="cursor:pointer;display:none">'
        '<rect x="12" y="12" width="88" height="22" rx="4" fill="#e7e5e4" stroke="#a8a29e"/>'
        '<text x="56" y="27" text-anchor="middle" font-size="12" fill="#1c1917">Reset Zoom</text></g>',
        f'<g id="fg-search" style="cursor:pointer">'
        f'<rect x="{width - 84}" y="12" width="72" height="22" rx="4" fill="#e7e5e4" stroke="#a8a29e"/>'
        f'<text x="{width - 48}" y="27" text-anchor="middle" font-size="12" fill="#1c1917">Search</text></g>',
        f'<text id="fg-match" x="{width - 96}" y="27" text-anchor="end" font-size="12" font-weight="600" fill="#a21caf"></text>',
    ]

    for n in nodes:
        y = base_y - n['depth'] * row_h
        fill = 'rgb(245,190,95)' if n['depth'] == 0 else _flame_color(n['name'])
        cp = (n['val'] / total * 100.0) if total > 0 else 0.0
        fp = (n['self'] / total * 100.0) if total > 0 else 0.0
        tip = f"{n['name']} — cum: {n['val']:.2f} {unit} ({cp:.1f}%), flat: {n['self']:.2f} {unit} ({fp:.1f}%)"
        out.append(
            f'<g class="fg-node" style="cursor:pointer" data-name="{escape(n["name"])}" '
            f'data-d="{n["depth"]}" data-x="{n["x"]}" data-w="{n["w"]}" '
            f'data-val="{n["val"]:.6f}" data-self="{n["self"]:.6f}" data-fill="{fill}">'
            f'<title>{escape(tip)}</title>'
            f'<rect x="{x_pad}" y="{y}" width="1" height="{row_h - 1}" fill="{fill}" rx="1.5"/>'
            f'<text x="{x_pad + 3}" y="{y + 14}" font-size="12" fill="#18181b"></text></g>'
        )

    out.append(
        f'<text id="fg-details" x="{x_pad}" y="{height - 11}" font-size="12" fill="#292524">'
        f'Hover a frame for flat/cum metrics; click any frame to zoom.</text>'
    )
    out.append(f'<script>{_SVG_SCRIPT}</script></svg>')
    return '\n'.join(out)


def write_flamegraph_bundle(out_dir: Path, slug: str, title: str, unit: str, stacks: list, total_ops: int) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    per_op_stacks = [(frames, val / total_ops) for frames, val in stacks if val > 0]
    folded_path = out_dir / f'{slug}.folded'
    svg_path = out_dir / f'{slug}.svg'
    write_folded(folded_path, per_op_stacks)
    total_per_op = sum(v for _, v in per_op_stacks)
    subtitle = f'{total_per_op:.2f} {unit} total across {total_ops} ops (click frame to zoom, Search to highlight)'
    svg_path.write_text(render_flamegraph_svg(title, subtitle, unit, per_op_stacks), encoding='utf-8')
    return {
        'slug': slug,
        'title': title,
        'unit': unit,
        'total_per_op': round(total_per_op, 3),
        'svg_file': svg_path.name,
        'folded_file': folded_path.name,
        'tree': build_flame_tree(per_op_stacks),
    }


def write_pprof_index_html(out_dir: Path, profiles: list) -> Path:
    items_json = json.dumps([
        {'slug': p['slug'], 'title': p['title'], 'unit': p['unit'], 'svg_file': p['svg_file'], 'total': p['total_per_op']}
        for p in profiles
    ])
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Maat pprof FlameGraphs</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #18181b; color: #f4f4f5; }}
  header {{ display: flex; flex-wrap: wrap; align-items: center; gap: 12px; padding: 12px 18px; background: #27272a; border-bottom: 1px solid #3f3f46; }}
  header h1 {{ font-size: 15px; margin: 0; font-weight: 600; color: #fbbf24; }}
  select {{ background: #18181b; color: #f4f4f5; border: 1px solid #52525b; border-radius: 6px; padding: 6px 10px; font-size: 13px; }}
  .meta {{ font-family: ui-monospace, Menlo, monospace; font-size: 12px; color: #a1a1aa; margin-left: auto; }}
  main {{ padding: 14px; }}
  object {{ width: 100%; min-height: 78vh; border: none; border-radius: 6px; background: #fdfbf7; }}
</style>
</head>
<body>
<header>
  <h1>Maat pprof FlameGraph Viewer</h1>
  <label style="font-size:13px">Profile: <select id="sel"></select></label>
  <span class="meta" id="meta"></span>
</header>
<main><object id="viewer" type="image/svg+xml"></object></main>
<script>
const PROFILES = {items_json};
const sel = document.getElementById('sel');
const viewer = document.getElementById('viewer');
const meta = document.getElementById('meta');
PROFILES.forEach(function(p, i) {{
  const opt = document.createElement('option');
  opt.value = i;
  opt.textContent = p.title + ' (' + p.total + ' ' + p.unit + ')';
  sel.appendChild(opt);
}});
function show(idx) {{
  const p = PROFILES[idx];
  if (!p) return;
  viewer.setAttribute('data', p.svg_file);
  meta.textContent = p.svg_file + '  |  total: ' + p.total + ' ' + p.unit;
}}
sel.addEventListener('change', function() {{ show(parseInt(sel.value, 10)); }});
if (PROFILES.length) show(0);
</script>
</body>
</html>
"""
    idx_path = out_dir / 'index.html'
    idx_path.write_text(html, encoding='utf-8')
    return idx_path
