/* 연구 노트의 마인드 맵과 구조도: 그리는 창과 작은 그림. common.js · app_dialogs.js 다음에 불러옵니다.
   기록의 mindmap 칸에 JSON 으로 저장합니다.
   nodes: { id, text, x, y, color, shape, w, h }   x · y 는 가운데. idea · text 는 글 길이에 맞춰 커져 w · h 를 쓰지 않습니다.
   images: { 이름: data:image/… }   shape 가 image 인 칸은 img 에 그 이름을 적습니다.
   links: { a, b, text, arrow, dash, route, as, bs }   arrow 0 없음 1 끝 2 양쪽 · as · bs 는 붙는 쪽(n e s w, 빈 글이면 자동). [a, b] 로 적힌 것도 읽습니다. */
const researchMap = (() => {
  const COLORS = ['--hue-none', '--hue-1', '--hue-3', '--hue-4', '--hue-5', '--hue-2'];
  // 이름, 처음 크기, 글이 들어갈 너비 · 높이의 비율
  const SHAPES = {
    idea: [t`생각`, 90, 38, 1, 1], rect: [t`처리`, 140, 60, 1, 1], round: [t`시작 · 끝`, 130, 48, 0.88, 1], diamond: [t`판단`, 160, 100, 0.6, 0.55],
    para: [t`입력 · 출력`, 150, 60, 0.76, 1], cylinder: [t`데이터`, 120, 84, 1, 0.66], ellipse: [t`원`, 120, 80, 0.74, 0.72], hexagon: [t`준비`, 150, 60, 0.78, 1],
    enc: [t`인코더`, 110, 120, 0.94, 0.6], dec: [t`디코더`, 110, 120, 0.94, 0.6], cube: [t`층 · 블록`, 120, 76, 0.86, 0.8], op: [t`연산`, 44, 44, 1, 1],
    image: [t`그림`, 240, 160, 1, 1], text: [t`글자`, 60, 30, 1, 1], group: [t`묶음`, 320, 200, 1, 1]
  };
  const AUTO = ['idea', 'text'];   // 글 길이가 곧 크기인 것
  const ROUTES = ['elbow', 'line', 'curve'];
  const MAX_NODES = 300, MAX_TEXT = 500, MAX_SIZE = 1900000;   // 서버의 Experiment.mindmap 보다 조금 작게
  const IMAGE_SIDE = 1100, IMAGE_SIZE = 260000;   // 그림 한 장: 긴 변(px), 글자 수
  const IMAGE = /^data:image\/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/]+=*$/;
  const SNAP_KEY = 'vibe_tracker_map_snap', GUIDE_KEY = 'vibe_tracker_map_guides';
  // 정렬 단추: 이름과 작은 그림
  const ALIGN = {
    left: [t`왼쪽 맞춤`, 'M2,1V17M5,4H15V7H5ZM5,11H11V14H5Z'], centerX: [t`가로 가운데 맞춤`, 'M9,1V17M3,4H15V7H3ZM5,11H13V14H5Z'], right: [t`오른쪽 맞춤`, 'M16,1V17M3,4H13V7H3ZM7,11H13V14H7Z'],
    top: [t`위쪽 맞춤`, 'M1,2H17M4,5V15H7V5ZM11,5V11H14V5Z'], centerY: [t`세로 가운데 맞춤`, 'M1,9H17M4,3V15H7V3ZM11,5V13H14V5Z'], bottom: [t`아래쪽 맞춤`, 'M1,16H17M4,3V13H7V3ZM11,7V13H14V7Z'],
    spaceX: [t`가로 간격 같게`, 'M1,2V16M17,2V16M4,6H6V12H4ZM8,6H10V12H8ZM12,6H14V12H12Z'], spaceY: [t`세로 간격 같게`, 'M2,1H16M2,17H16M6,4V6H12V4ZM6,8V10H12V8ZM6,12V14H12V12Z'],
    sameW: [t`너비 같게`, 'M2,3H16V7H2ZM2,13H16M4,11L2,13L4,15M14,11L16,13L14,15'], sameH: [t`높이 같게`, 'M3,2V16H7V2ZM13,2V16M11,4L13,2L15,4M11,14L13,16L15,14']
  };
  const LINE = 20, WRAP = 220, GRID = 10;
  const DIR = { e: [1, 0], w: [-1, 0], s: [0, 1], n: [0, -1] }, BACK = { e: 'w', w: 'e', n: 's', s: 'n' };
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const snap = (v) => Math.round(v / GRID) * GRID;
  const pen = document.createElement('canvas').getContext('2d');
  let clip = null;   // 복사한 것. 다른 맵에도 붙일 수 있습니다.

  // 저장된 글을 읽습니다. 팀 기록은 누구나 쓸 수 있으므로 모양이 맞는 것만 받습니다.
  function parse(text) {
    let raw = {};
    try { raw = JSON.parse(text || '{}') || {}; } catch (_) { /* 깨진 기록은 빈 맵으로 */ }
    const images = {};
    for (const [k, data] of Object.entries(raw.images && typeof raw.images === 'object' ? raw.images : {})) if (/^i\d{1,6}$/.test(k) && IMAGE.test(data)) images[k] = data;
    const nodes = [], ids = new Set(), place = (v) => clamp(Math.round(v), -20000, 20000);
    for (const n of Array.isArray(raw.nodes) ? raw.nodes : []) {
      if (nodes.length >= MAX_NODES) break;
      if (!n || !Number.isInteger(n.id) || ids.has(n.id) || !Number.isFinite(n.x) || !Number.isFinite(n.y)) continue;
      ids.add(n.id);
      const node = { id: n.id, text: String(n.text ?? '').slice(0, MAX_TEXT), x: place(n.x), y: place(n.y), color: Number.isInteger(n.color) && COLORS[n.color] ? n.color : 0, shape: Object.hasOwn(SHAPES, n.shape) ? n.shape : 'idea' };
      if (!AUTO.includes(node.shape)) {
        node.w = clamp(Math.round(n.w) || SHAPES[node.shape][1], 30, 4000);
        node.h = clamp(Math.round(n.h) || SHAPES[node.shape][2], 24, 4000);
      }
      if (node.shape === 'image') node.img = Object.hasOwn(images, n.img) ? n.img : '';
      nodes.push(node);
    }
    const links = [];
    for (const l of Array.isArray(raw.links) ? raw.links.slice(0, 2000) : []) {
      const [a, b] = Array.isArray(l) ? l : [l?.a, l?.b];
      if (!ids.has(a) || !ids.has(b) || a === b) continue;
      const old = Array.isArray(l) ? { arrow: 0, route: 'curve' } : l;
      links.push({ a, b, text: String(old.text ?? '').slice(0, 100), arrow: [0, 1, 2].includes(old.arrow) ? old.arrow : 0, dash: old.dash === true, route: ROUTES.includes(old.route) ? old.route : 'elbow', as: Object.hasOwn(DIR, old.as) ? old.as : '', bs: Object.hasOwn(DIR, old.bs) ? old.bs : '' });
    }
    return { nodes, links, images };
  }

  function wrap(text, width) {
    const lines = [];
    for (const part of (text || ' ').split('\n')) {
      let line = '';
      for (const word of part.split(/(?<=\s)/)) {
        if (line && pen.measureText(line + word.trimEnd()).width > width) { lines.push(line.trimEnd()); line = ''; }
        for (const ch of word) {
          if (line && pen.measureText(line + ch).width > width && ch !== ' ') { lines.push(line); line = ''; }
          line += ch;
        }
      }
      lines.push(line.trimEnd());
    }
    return lines;
  }

  const measured = new Map();
  function sizeOf(node) {
    const auto = AUTO.includes(node.shape), key = `${auto ? node.shape : node.shape + node.w + 'x' + node.h}|${node.text}`;
    if (measured.has(key)) return measured.get(key);
    pen.font = `600 14px ${getComputedStyle(document.body).fontFamily}`;
    const [, , , rw, rh] = SHAPES[node.shape];
    const lines = wrap(node.text, auto ? WRAP : Math.max(24, node.w * rw - (node.shape === 'op' ? 6 : 16)));
    const wide = Math.ceil(Math.max(...lines.map(l => pen.measureText(l).width)));
    const size = auto ? { lines, w: Math.max(56, wide + (node.shape === 'text' ? 12 : 30)), h: lines.length * LINE + (node.shape === 'text' ? 8 : 18) }
      : { lines, w: node.w, h: ['group', 'image'].includes(node.shape) ? node.h : Math.max(node.h, Math.ceil((lines.length * LINE + (node.shape === 'op' ? 0 : 12)) / rh)) };
    if (measured.size > 3000) measured.clear();
    measured.set(key, size);
    return size;
  }

  // ── 도형 ── 가운데가 (0,0)
  const poly = (...p) => `<polygon class="shape" points="${p.join(' ')}"/>`;
  function outlineOf(shape, w, h) {
    const x = w / 2, y = h / 2, box = (rx) => `<rect class="shape" x="${-x}" y="${-y}" width="${w}" height="${h}" rx="${rx}"/>`;
    const slant = Math.min(26, w / 4), taper = h * 0.2, lid = Math.min(12, h / 5), deep = Math.min(14, w / 6, h / 4);
    switch (shape) {
      case 'rect': return box(5);
      case 'round': return box(y);
      case 'group': return box(12);
      case 'image': return box(4);
      case 'diamond': return poly(0, -y, x, 0, 0, y, -x, 0);
      case 'para': return poly(-x + slant, -y, x, -y, x - slant, y, -x, y);
      case 'hexagon': return poly(-x + slant, -y, x - slant, -y, x, 0, x - slant, y, -x + slant, y, -x, 0);
      case 'enc': return poly(-x, -y, x, -y + taper, x, y - taper, -x, y);
      case 'dec': return poly(-x, -y + taper, x, -y, x, y, -x, y - taper);
      case 'ellipse': case 'op': return `<ellipse class="shape" rx="${x}" ry="${y}"/>`;
      case 'cylinder': return `<path class="shape" d="M${-x},${-y + lid} A${x},${lid} 0 0 1 ${x},${-y + lid} V${y - lid} A${x},${lid} 0 0 1 ${-x},${y - lid} Z"/><path class="crease" d="M${-x},${-y + lid} A${x},${lid} 0 0 0 ${x},${-y + lid}"/>`;
      case 'cube': return poly(-x, -y + deep, -x + deep, -y, x, -y, x, y - deep, x - deep, y, -x, y) + `<path class="crease" d="M${-x},${-y + deep} H${x - deep} V${y} M${x - deep},${-y + deep} L${x},${-y}"/>`;
      default: return box(11);
    }
  }
  // 선이 붙는 자리: 네 변의 가운데. 변이 기운 도형은 그만큼 안쪽입니다.
  function anchor(node, side) {
    const { w, h } = sizeOf(node), [dx, dy] = DIR[side];
    let inX = 0, inY = 0;
    if (node.shape === 'para') inX = Math.min(26, w / 4) / 2;
    if (['enc', 'dec'].includes(node.shape)) inY = h * 0.1;
    return { x: node.x + dx * (w / 2 - inX), y: node.y + dy * (h / 2 - inY) };
  }
  function textAt(node, i, count) {
    const { w, h } = sizeOf(node), deep = Math.min(14, w / 6, h / 4);
    if (node.shape === 'image') return [0, h / 2 + 14 + i * LINE];   // 그림의 설명은 아래에
    if (node.shape === 'group') return [-w / 2 + 14, -h / 2 + 18 + i * LINE];
    const shift = { cube: [-deep / 2, deep / 2], cylinder: [0, Math.min(12, h / 5) / 2] }[node.shape] || [0, 0];
    return [shift[0], shift[1] + (i - (count - 1) / 2) * LINE];
  }

  // ── 선 ──
  function sidesOf(a, b, link) {
    const sa = sizeOf(a), sb = sizeOf(b), dx = b.x - a.x, dy = b.y - a.y;
    const across = Math.abs(dx) - (sa.w + sb.w) / 2 >= Math.abs(dy) - (sa.h + sb.h) / 2;
    const auto = across ? (dx >= 0 ? 'e' : 'w') : (dy >= 0 ? 's' : 'n');
    return [link.as || auto, link.bs || BACK[auto]];
  }
  function elbow(p, q, ds, de, a, b) {
    // 처음 방향이 가로가 되게 돌려서 한 가지로 풉니다.
    const flip = ds[0] === 0, f = (o) => flip ? { x: o.y, y: o.x } : o;
    const [P, Q] = [f(p), f(q)], [d, e] = flip ? [[ds[1], ds[0]], [de[1], de[0]]] : [ds, de];
    const S = 20, x1 = P.x + d[0] * S, sa = sizeOf(a), sb = sizeOf(b);
    let mid;
    if (e[0]) {
      const x2 = Q.x + e[0] * S;
      if (e[0] === d[0]) { const x = d[0] > 0 ? Math.max(x1, x2) : Math.min(x1, x2); mid = [{ x, y: P.y }, { x, y: Q.y }]; }
      else if ((Q.x - P.x) * d[0] >= S) { const x = (P.x + Q.x) / 2; mid = [{ x, y: P.y }, { x, y: Q.y }]; }
      else {
        const [ha, hb, ay, by] = flip ? [sa.w, sb.w, a.x, b.x] : [sa.h, sb.h, a.y, b.y];
        const clear = Math.abs(ay - by) - (ha + hb) / 2 > 16;
        const y = clear ? (ay < by ? (ay + ha / 2 + by - hb / 2) / 2 : (by + hb / 2 + ay - ha / 2) / 2) : Math.max(ay + ha / 2, by + hb / 2) + S;
        mid = [{ x: x1, y: P.y }, { x: x1, y }, { x: x2, y }, { x: x2, y: Q.y }];
      }
    } else if ((Q.x - P.x) * d[0] > 0 && (P.y - Q.y) * e[1] > 0) mid = [{ x: Q.x, y: P.y }];
    else { const y2 = Q.y + e[1] * S; mid = [{ x: x1, y: P.y }, { x: x1, y: y2 }, { x: Q.x, y: y2 }]; }
    const all = [P, ...mid, Q].map(f);
    return all.filter((o, i) => !i || Math.hypot(o.x - all[i - 1].x, o.y - all[i - 1].y) > 0.5);
  }
  function routeOf(a, b, link) {
    const [as, bs] = sidesOf(a, b, link), p = anchor(a, as), q = anchor(b, bs), ds = DIR[as], de = DIR[bs];
    if (link.route === 'curve') {
      const bend = clamp(Math.hypot(q.x - p.x, q.y - p.y) / 2, 24, 160);
      const c = { x: p.x + ds[0] * bend, y: p.y + ds[1] * bend }, e = { x: q.x + de[0] * bend, y: q.y + de[1] * bend };
      return { d: `M${p.x},${p.y} C${c.x},${c.y} ${e.x},${e.y} ${q.x},${q.y}`, pts: [p, q], mid: { x: (p.x + 3 * c.x + 3 * e.x + q.x) / 8, y: (p.y + 3 * c.y + 3 * e.y + q.y) / 8 }, from: ds, to: de };
    }
    const pts = link.route === 'line' ? [p, q] : elbow(p, q, ds, de, a, b);
    let d = `M${p.x},${p.y}`;
    for (let i = 1; i < pts.length; i++) {
      const o = pts[i], next = pts[i + 1], prev = pts[i - 1];
      if (!next) { d += ` L${o.x},${o.y}`; break; }
      const l1 = Math.hypot(o.x - prev.x, o.y - prev.y), l2 = Math.hypot(next.x - o.x, next.y - o.y), r = Math.min(9, l1 / 2, l2 / 2);
      d += ` L${o.x + (prev.x - o.x) / l1 * r},${o.y + (prev.y - o.y) / l1 * r} Q${o.x},${o.y} ${o.x + (next.x - o.x) / l2 * r},${o.y + (next.y - o.y) / l2 * r}`;
    }
    const lengths = pts.slice(1).map((o, i) => Math.hypot(o.x - pts[i].x, o.y - pts[i].y));
    let rest = lengths.reduce((s, l) => s + l, 0) / 2, at = 0;
    while (at < lengths.length - 1 && rest > lengths[at]) rest -= lengths[at++];
    const k = lengths[at] ? rest / lengths[at] : 0, mid = { x: pts[at].x + (pts[at + 1]?.x - pts[at].x || 0) * k, y: pts[at].y + (pts[at + 1]?.y - pts[at].y || 0) * k };
    const toward = (o, n) => { const l = Math.hypot(n.x - o.x, n.y - o.y) || 1; return [(n.x - o.x) / l, (n.y - o.y) / l]; };
    return pts.length < 2 ? { d, pts, mid: p, from: ds, to: de } : { d, pts, mid, from: toward(p, pts[1]), to: toward(q, pts[pts.length - 2]) };
  }
  const head = (o, [x, y]) => `<polygon class="head" points="${o.x},${o.y} ${o.x + x * 11 - y * 5},${o.y + y * 11 + x * 5} ${o.x + x * 11 + y * 5},${o.y + y * 11 - x * 5}"/>`;

  function boundsOf(map) {
    const box = { x1: Infinity, y1: Infinity, x2: -Infinity, y2: -Infinity };
    const take = (x, y) => { box.x1 = Math.min(box.x1, x); box.x2 = Math.max(box.x2, x); box.y1 = Math.min(box.y1, y); box.y2 = Math.max(box.y2, y); };
    const byId = new Map(map.nodes.map(n => [n.id, n]));
    for (const n of map.nodes) { const { w, h } = sizeOf(n); take(n.x - w / 2, n.y - h / 2); take(n.x + w / 2, n.y + h / 2 + (n.shape === 'image' && n.text ? sizeOf(n).lines.length * LINE + 6 : 0)); }
    for (const l of map.links) for (const p of routeOf(byId.get(l.a), byId.get(l.b), l).pts) take(p.x, p.y);
    return map.nodes.length ? box : { x1: 0, y1: 0, x2: 0, y2: 0 };
  }

  // edit: 그리는 창에서만 필요한 것 { sel, link, over, hidden, k }. 그림은 <defs> 에 한 번만 두고 불러 써서, 끌 때 깜박이지 않습니다.
  function draw(map, edit = null) {
    const byId = new Map(map.nodes.map(n => [n.id, n])), children = new Set(map.links.map(l => l.b));
    const u = edit ? 1 / edit.k : 1, one = edit?.sel.size === 1;
    const box = (n) => {
      const { lines, w, h } = sizeOf(n), on = edit?.sel.has(n.id), auto = AUTO.includes(n.shape);
      const ports = !edit || ['group', 'text'].includes(n.shape) ? [] : n.shape === 'idea' ? ['e', 'w'] : ['e', 'w', 's', 'n'];
      return `<g class="mm-node ${n.shape}${on ? ' on' : ''}${on && one ? ' only' : ''}${n.id === edit?.over ? ' over' : ''}${n.shape === 'idea' && !children.has(n.id) ? ' root' : ''}" data-node="${n.id}" style="--tone:var(${COLORS[n.color]})" transform="translate(${n.x},${n.y})">
        ${n.shape === 'image' && n.img ? (edit ? `<use href="#mm-${n.img}" transform="translate(${-w / 2},${-h / 2}) scale(${w},${h})"/>` : `<image href="${map.images[n.img]}" x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" preserveAspectRatio="none"/>`) : ''}${outlineOf(n.shape, w, h)}${n.id === edit?.hidden ? '' : lines.map((l, i) => { const [x, y] = textAt(n, i, lines.length); return `<text x="${x}" y="${y}">${esc(l)}</text>`; }).join('')}
        ${ports.map(s => { const p = anchor(n, s); return `<g class="mm-port" data-port="${n.id}" data-side="${s}" transform="translate(${p.x - n.x + DIR[s][0] * 11 * u},${p.y - n.y + DIR[s][1] * 11 * u}) scale(${u})"><circle r="9"/><path d="M-4,0H4M0,-4V4"/></g>`; }).join('')}
        ${on && one && !auto ? [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, y]) => `<rect class="mm-size" data-size="${x},${y}" x="-5" y="-5" width="10" height="10" rx="2" style="cursor:${x === y ? 'nwse' : 'nesw'}-resize" transform="translate(${x * w / 2},${y * h / 2}) scale(${u})"/>`).join('') : ''}</g>`;
    };
    const line = (l, i) => {
      const a = byId.get(l.a), b = byId.get(l.b), r = routeOf(a, b, l), soft = a.shape === 'idea' && b.shape === 'idea';
      let label = '';
      if (l.text && edit?.hidden !== 'link' + i) {
        pen.font = `600 12px ${getComputedStyle(document.body).fontFamily}`;
        const w = pen.measureText(l.text).width + 10;
        label = `<g class="mm-label" transform="translate(${r.mid.x},${r.mid.y})"><rect x="${-w / 2}" y="-10" width="${w}" height="20" rx="5"/><text>${esc(l.text)}</text></g>`;
      }
      return `<g class="mm-link${i === edit?.link ? ' on' : ''}${l.dash ? ' dash' : ''}" data-link="${i}" style="--tone:var(${soft ? COLORS[b.color] : '--muted'})">${edit ? `<path class="hit" d="${r.d}"/>` : ''}<path class="line" d="${r.d}"/>${l.arrow ? head(r.pts[r.pts.length - 1], r.to) : ''}${l.arrow === 2 ? head(r.pts[0], r.from) : ''}${label}</g>`;
    };
    const groups = map.nodes.filter(n => n.shape === 'group').sort((a, b) => b.w * b.h - a.w * a.h);   // 큰 묶음이 뒤로
    return groups.map(box).join('') + map.links.map(line).join('') + map.nodes.filter(n => n.shape !== 'group').map(box).join('');
  }

  function thumbnail(text) {
    const map = parse(text), box = boundsOf(map);
    const w = Math.max(460, box.x2 - box.x1 + 60), h = Math.max(210, box.y2 - box.y1 + 50);
    return `<svg class="mm" viewBox="${(box.x1 + box.x2 - w) / 2} ${(box.y1 + box.y2 - h) / 2} ${w} ${h}" aria-hidden="true">${draw(map)}</svg>`;
  }

  const nameOf = (n) => n.text.replace(/\s*\n\s*/g, ' ') || SHAPES[n.shape][0];
  // 글로 옮긴 모습 (검색 · 보고서): 이어진 순서대로 들여 쓴 목록. 이미 적은 칸으로 다시 이어지면 이름만 적습니다.
  function outline(text) {
    const map = parse(text), lines = [], seen = new Set(), byId = new Map(map.nodes.map(n => [n.id, n]));
    const children = new Set(map.links.map(l => l.b));
    const walk = (n, depth, label) => {
      const again = seen.has(n.id);
      lines.push('  '.repeat(Math.min(depth, 12)) + (again ? '→ ' : '- ') + (label ? `[${label}] ` : '') + nameOf(n));
      if (again) return;
      seen.add(n.id);
      for (const l of map.links) if (l.a === n.id) walk(byId.get(l.b), depth + 1, l.text);
    };
    map.nodes.filter(n => !children.has(n.id)).forEach(n => walk(n, 0));
    map.nodes.forEach(n => { if (!seen.has(n.id)) walk(n, 0); });   // 서로 돌며 이어진 것
    return lines.join('\n');
  }

  // ── 예시 ── 칸: [모양, 글, x, y, 색, w, h] · 선: [위, 아래, 글, 더할 것] (번호는 1부터)
  const EXAMPLES = {
    flow: [t`워크플로`, () => [
      [['round', t`시작`, 0, 0, 2], ['para', t`데이터 모으기`, 0, 100, 1], ['rect', t`전처리`, 0, 200, 1], ['diamond', t`품질이 충분한가?`, 0, 320, 3], ['rect', t`모델 학습`, 0, 450, 1], ['rect', t`평가`, 0, 550, 1], ['cylinder', t`실험 기록`, 220, 550, 5], ['round', t`끝`, 0, 650, 4]],
      [[1, 2], [2, 3], [3, 4], [4, 5, t`예`], [4, 2, t`아니요`, { as: 'e', bs: 'e' }], [5, 6], [6, 7, '', { dash: true }], [6, 8]]]],
    model: [t`모델 구조`, () => [
      [['group', t`융합 블록`, 450, 14, 0, 360, 142], ['para', t`입력 영상`, 0, 0, 0, 130, 60], ['enc', t`인코더`, 180, 0, 1], ['cube', 'Conv 3×3', 360, 10, 2], ['cube', 'Attention', 530, 10, 5], ['op', '+', 690, 0, 3], ['dec', t`디코더`, 810, 0, 1], ['round', t`출력`, 980, 0, 4, 110, 48]],
      [[2, 3], [3, 4], [4, 5], [5, 6], [6, 7], [7, 8], [3, 6, t`건너뛴 연결`, { as: 'n', bs: 'n', dash: true }]]]]
  };
  function example(name) {
    const [nodes, links] = EXAMPLES[name][1]();
    return parse(JSON.stringify({
      nodes: nodes.map(([shape, text, x, y, color, w, h], i) => ({ id: i + 1, shape, text, x, y, color, w, h })),
      links: links.map(([a, b, text = '', more = {}]) => ({ a, b, text, arrow: 1, route: 'elbow', ...more }))
    }));
  }

  // 고른 그림을 저장하기 알맞게 줄여 data: 주소로 만듭니다.
  async function readImage(file) {
    const url = URL.createObjectURL(file);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      const W = img.naturalWidth || 600, H = img.naturalHeight || 400;
      let k = Math.min(1, IMAGE_SIDE / Math.max(W, H));
      for (let tries = 0; tries < 8; tries++, k *= 0.75) {
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(W * k));
        canvas.height = Math.max(1, Math.round(H * k));
        canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
        for (const quality of [0.88, 0.7]) {
          const data = canvas.toDataURL('image/webp', quality);   // webp 를 못 만드는 브라우저는 png 로 줍니다
          if (data.length <= IMAGE_SIZE && IMAGE.test(data)) return { data, w: W, h: H };
        }
      }
    } catch (_) { /* 아래에서 알립니다 */ } finally { URL.revokeObjectURL(url); }
    throw new Error(t`이 그림을 읽지 못했습니다: ${file.name || t`붙여 넣은 그림`}`);
  }

  // 화살표를 따라 층을 나눠 놓을 자리를 정합니다. down 이면 위에서 아래로. 이어진 무리끼리 따로 놓고 나란히 쌓습니다.
  function layered(nodes, links, down) {
    const ids = new Set(nodes.map(n => n.id)), out = new Map(nodes.map(n => [n.id, []])), into = new Map(nodes.map(n => [n.id, []]));
    const inside = links.filter(l => ids.has(l.a) && ids.has(l.b));
    // 되돌아가는 선은 빼고 층을 셉니다.
    const state = new Map(), next = new Map(nodes.map(n => [n.id, inside.filter(l => l.a === n.id)])), backs = new Set();
    const starts = [...nodes].sort((a, b) => inside.some(l => l.b === a.id) - inside.some(l => l.b === b.id) || (down ? a.y - b.y : a.x - b.x));
    const visit = (id) => {
      state.set(id, 1);
      for (const l of next.get(id)) {
        if (state.get(l.b) === 1) { backs.add(l); continue; }
        out.get(id).push(l.b);
        into.get(l.b).push(id);
        if (!state.has(l.b)) visit(l.b);
      }
      state.set(id, 2);
    };
    for (const n of starts) if (!state.has(n.id)) visit(n.id);
    const layer = new Map(), depth = (id) => { if (!layer.has(id)) layer.set(id, Math.max(0, ...into.get(id).map(p => depth(p) + 1))); return layer.get(id); };
    nodes.forEach(n => depth(n.id));
    const group = new Map(nodes.map(n => [n.id, n.id])), root = (id) => { while (group.get(id) !== id) id = group.get(id); return id; };
    for (const l of inside) group.set(root(l.a), root(l.b));

    const spot = new Map(), long = (n) => down ? sizeOf(n).h : sizeOf(n).w, wide = (n) => (down ? sizeOf(n).w : sizeOf(n).h) + (n.shape === 'image' && n.text && !down ? 24 : 0);
    let offset = 0;
    for (const r of new Set(starts.map(n => root(n.id)))) {
      const layers = [];
      for (const n of nodes) if (root(n.id) === r) (layers[layer.get(n.id)] ||= []).push(n);
      layers.forEach(row => row.sort((a, b) => down ? a.x - b.x : a.y - b.y));
      const rank = new Map(), number = () => layers.forEach(row => row.forEach((n, i) => rank.set(n.id, i - (row.length - 1) / 2)));
      number();
      for (let i = 0; i < 6; i++) {
        const near = i % 2 ? out : into;
        for (const row of i % 2 ? [...layers].reverse() : layers) {
          const want = new Map(row.map(n => { const ns = near.get(n.id); return [n.id, ns.length ? ns.reduce((s, id) => s + rank.get(id), 0) / ns.length : rank.get(n.id)]; }));
          row.sort((a, b) => want.get(a.id) - want.get(b.id));
          number();
        }
      }
      const breadth = Math.max(...layers.map(row => row.reduce((s, n) => s + wide(n) + 40, -40)));
      let along = 0;
      for (const row of layers) {
        const deep = Math.max(...row.map(long));
        let across = offset + (breadth - row.reduce((s, n) => s + wide(n) + 40, -40)) / 2;
        for (const n of row) {
          const c = across + wide(n) / 2;
          spot.set(n.id, down ? { x: c, y: along + deep / 2 } : { x: along + deep / 2, y: c });
          across += wide(n) + 40;
        }
        along += deep + 60;
      }
      offset += breadth + 70;
    }
    return { spot, skips: new Set(inside.filter(l => backs.has(l) || layer.get(l.b) - layer.get(l.a) > 1)), inside };
  }

  /* 그리는 창. save({ title, author, mindmap }) 가 실패하면 창을 닫지 않아 그린 것이 남습니다. */
  function open({ heading, notice, saveLabel, title = '', author = '', mindmap = '', save }) {
    const dialog = document.createElement('dialog');
    dialog.className = 'map-dialog';
    dialog.setAttribute('aria-label', heading);
    const icon = (s) => { const w = s === 'op' ? 22 : 34, h = { diamond: 26, cylinder: 26, enc: 28, dec: 28, round: 16, op: 22, group: 26 }[s] || 20; return `<svg viewBox="-19 -16 38 32" aria-hidden="true">${s === 'text' ? '<text>T</text>' : outlineOf(s, w, h)}</svg>`; };
    dialog.innerHTML = `
      <div class="map-hd">
        <input data-title maxlength="160" placeholder="${t`마인드 맵 제목`}" aria-label="${t`마인드 맵 제목`}" value="${esc(title)}">
        <input data-author maxlength="100" placeholder="${t`기록자`}" aria-label="${t`기록자`}" value="${esc(author)}">
        <button type="button" data-close>${t`닫기`}</button><button type="button" class="main" data-save>${saveLabel}</button>
      </div>
      <div class="map-bar">
        <button type="button" data-do="child">${t`+ 이어서 추가`}</button>
        <button type="button" data-do="edit">${t`글 고치기`}</button>
        <span class="swatches" role="group" aria-label="${t`색`}">${COLORS.map((c, i) => `<button type="button" data-color="${i}" style="--tone:var(${c})" aria-label="${t`색 ${i + 1}`}"></button>`).join('')}</span>
        <span class="link-tools" hidden>
          <select data-set="route" aria-label="${t`선 모양`}"><option value="elbow">${t`꺾은선`}</option><option value="line">${t`직선`}</option><option value="curve">${t`곡선`}</option></select>
          <select data-set="arrow" aria-label="${t`화살표`}"><option value="0">${t`화살표 없음`}</option><option value="1">${t`한쪽 화살표`}</option><option value="2">${t`양쪽 화살표`}</option></select>
          <label><input type="checkbox" data-set="dash"> ${t`점선`}</label>
        </span>
        <button type="button" data-do="copy">${t`복제`}</button><button type="button" data-do="remove">${t`삭제`}</button>
        <button type="button" data-do="undo">${t`되돌리기`}</button><button type="button" data-do="redo">${t`다시 하기`}</button>
        <span class="map-zoom"><button type="button" data-do="out" aria-label="${t`축소`}">−</button><button type="button" data-do="fit">${t`전체 보기`}</button><button type="button" data-do="in" aria-label="${t`확대`}">+</button></span>
        <i></i>
        <span class="align-tools" role="group" aria-label="${t`정렬`}">${Object.entries(ALIGN).map(([k, [name, d]]) => `<button type="button" data-align="${k}" title="${name}" aria-label="${name}"><svg viewBox="0 0 18 18" aria-hidden="true"><path d="${d}"/></svg></button>`).join('')}</span>
        <select data-layout aria-label="${t`자동 배치`}"><option value="">${t`자동 배치`}</option><option value="right">${t`왼쪽 → 오른쪽`}</option><option value="down">${t`위 → 아래`}</option></select>
        <button type="button" data-toggle="guides" title="${t`모눈과 맞춤선을 보입니다`}">${t`보조선`}</button><button type="button" data-toggle="snap" title="${t`끌 때 모눈과 다른 도형의 줄, 간격에 맞춥니다`}">${t`자동 보정`}</button>
        <select data-example aria-label="${t`예시 넣기`}"><option value="">${t`예시 넣기`}</option>${Object.entries(EXAMPLES).map(([k, [name]]) => `<option value="${k}">${name}</option>`).join('')}</select>
      </div>
      <div class="map-body">
        <div class="map-shapes" role="group" aria-label="${t`도형`}">${Object.entries(SHAPES).filter(([s]) => s !== 'image').map(([s, [name]]) => `<button type="button" data-shape="${s}" title="${t`누르거나 끌어다 놓기`}">${icon(s)}<span>${name}</span></button>`).join('')}<button type="button" data-image title="${t`파일을 고르거나, 그림을 끌어다 놓거나, Ctrl+V로 붙여 넣기`}"><svg viewBox="-19 -16 38 32" aria-hidden="true"><rect class="shape" x="-16" y="-12" width="32" height="24" rx="3"/><path class="crease" d="M-13,8 L-4,-3 L3,5 L7,1 L13,8 M6,-6h.1" stroke-linecap="round"/></svg><span>${t`그림`}</span></button><input type="file" accept="image/*" multiple hidden data-file></div>
        <div class="map-area"><svg class="mm" tabindex="0" role="application" aria-label="${heading}"><defs></defs><g data-stage></g></svg></div>
      </div>
      <p class="map-help">${t`도형을 누르거나 끌어다 놓기 · 두 번 누르면 글(선도) · 칸 옆 +를 누르면 이어서 추가, 끌면 연결 · 모서리로 크기 조절 · 빈 곳을 끌면 여러 개 선택(Shift로 더하기) · 오른쪽 단추로 끌면 화면 이동 · 도형을 Ctrl 누르고 끌면 복사, Shift 누르고 끌면 가로세로로만 이동 · Alt 누르고 끌거나 방향키를 누르면 보정 없이 세밀하게 · Tab 이어서 추가 · Delete 삭제 · Ctrl+C, V 복사 · Ctrl+휠 확대`}<br>${esc(notice)}</p>`;
    document.body.append(dialog);
    const get = (sel) => dialog.querySelector(sel);
    const area = get('.map-area'), svg = area.querySelector('svg'), stage = get('[data-stage]');

    let map = parse(mindmap);
    const images = map.images;   // 되돌리기 기록에는 넣지 않습니다. 저장할 때 쓰인 것만 담습니다.
    delete map.images;
    let snapOn = readStore(SNAP_KEY, true) !== false, guidesOn = readStore(GUIDE_KEY, true) !== false;
    let view = { x: 0, y: 0, k: 1 };
    let sel = new Set(), pickedLink = -1, drag = null, writing = null, saving = false, tapped = null;
    const nodeOf = (id) => map.nodes.find(n => n.id === id);
    function showImage(name) {
      svg.querySelector('defs').insertAdjacentHTML('beforeend', `<image id="mm-${name}" href="${images[name]}" width="1" height="1" preserveAspectRatio="none"/>`);
    }
    Object.keys(images).forEach(showImage);
    function keepImage(data) {
      let name = Object.keys(images).find(k => images[k] === data);
      if (name) return name;
      name = 'i' + (Math.max(0, ...Object.keys(images).map(k => Number(k.slice(1)))) + 1);
      images[name] = data;
      showImage(name);
      return name;
    }
    const only = () => sel.size === 1 ? nodeOf([...sel][0]) : null;
    const fresh = !map.nodes.length;
    if (fresh) map.nodes.push({ id: 1, text: '', x: 0, y: 0, color: 1, shape: 'idea' });
    let lastShape = map.nodes.some(n => n.shape !== 'idea') ? 'rect' : 'idea';   // 빈 곳을 두 번 눌렀을 때 생길 모양
    const text = () => JSON.stringify(map);
    const first = { map: text(), title: get('[data-title]').value, author: get('[data-author]').value };
    let steps = [first.map], at = 0;
    const dirty = () => text() !== first.map || get('[data-title]').value !== first.title || get('[data-author]').value !== first.author;

    function paint() {
      stage.setAttribute('transform', `translate(${view.x},${view.y}) scale(${view.k})`);
      let extra = '';
      if (drag?.moved && drag.mode === 'join') {
        const p = anchor(nodeOf(drag.id), drag.side);
        extra = `<path class="mm-draft" d="M${p.x},${p.y} L${drag.to.x},${drag.to.y}"/>`;
      } else if (drag?.moved && drag.mode === 'pick') {
        const { from: a, to: b } = drag;
        extra = `<rect class="mm-pick" x="${Math.min(a.x, b.x)}" y="${Math.min(a.y, b.y)}" width="${Math.abs(a.x - b.x)}" height="${Math.abs(a.y - b.y)}"/>`;
      }
      if (guidesOn) for (const g of (drag?.guides || []).filter(Boolean)) extra += `<path class="mm-guide" d="${g}"/>`;
      stage.innerHTML = draw(map, { sel, link: pickedLink, over: drag?.over, hidden: writing?.key, k: view.k }) + extra;
      const cell = view.k < 0.5 ? GRID * 8 : GRID * 2;
      area.classList.toggle('grid', guidesOn);
      area.style.backgroundSize = `${cell * view.k}px ${cell * view.k}px`;
      area.style.backgroundPosition = `${view.x}px ${view.y}px`;
      get('[data-toggle=guides]').setAttribute('aria-pressed', guidesOn);
      get('[data-toggle=snap]').setAttribute('aria-pressed', snapOn);
      for (const b of dialog.querySelectorAll('[data-align]')) b.disabled = sel.size < (b.dataset.align.startsWith('space') ? 3 : 2);
      const link = map.links[pickedLink];
      const has = (name, on) => { get(`[data-do=${name}]`).disabled = !on; };
      has('child', only() && !['group', 'text'].includes(only().shape)); has('edit', only() || link); has('remove', sel.size || link); has('copy', sel.size);
      has('undo', at > 0); has('redo', at < steps.length - 1);
      get('.swatches').hidden = Boolean(link);
      get('.link-tools').hidden = !link;
      if (link) { get('[data-set=route]').value = link.route; get('[data-set=arrow]').value = link.arrow; get('[data-set=dash]').checked = link.dash; }
      const colors = new Set([...sel].map(id => nodeOf(id).color));
      for (const b of dialog.querySelectorAll('[data-color]')) {
        b.disabled = !sel.size;
        b.setAttribute('aria-pressed', colors.size === 1 && colors.has(Number(b.dataset.color)));
      }
    }

    function commit() {
      const now = text();
      if (now !== steps[at]) {
        steps = [...steps.slice(Math.max(0, at - 99), at + 1), now];
        at = steps.length - 1;
      }
      paint();
    }
    function step(by) {
      finish();
      if (!steps[at + by]) return;
      at += by;
      map = JSON.parse(steps[at]);
      sel = new Set([...sel].filter(nodeOf));
      pickedLink = -1;
      paint();
    }
    function pick(...ids) { sel = new Set(ids); pickedLink = -1; }

    const toWorld = (e) => {
      const box = svg.getBoundingClientRect();
      return { x: (e.clientX - box.left - view.x) / view.k, y: (e.clientY - box.top - view.y) / view.k };
    };
    const center = () => { const b = svg.getBoundingClientRect(); return toWorld({ clientX: b.left + b.width / 2, clientY: b.top + b.height / 2 }); };
    function zoom(k, sx = svg.clientWidth / 2, sy = svg.clientHeight / 2) {
      finish();
      k = clamp(k, 0.2, 2.5);
      view = { k, x: sx - (sx - view.x) * k / view.k, y: sy - (sy - view.y) * k / view.k };
      paint();
    }
    function fit() {
      finish();
      const b = boundsOf(map), w = svg.clientWidth, h = svg.clientHeight;
      const k = clamp(Math.min((w - 90) / (b.x2 - b.x1 || 1), (h - 70) / (b.y2 - b.y1 || 1)), 0.2, 1);
      view = { k, x: w / 2 - (b.x1 + b.x2) / 2 * k, y: h / 2 - (b.y1 + b.y2) / 2 * k };
      paint();
    }

    const room = (more = 1) => {
      if (map.nodes.length + more <= MAX_NODES) return true;
      showToast(t`한 맵에 칸을 ${MAX_NODES}개까지 넣을 수 있습니다.`, 'warn');
      return false;
    };
    const newId = () => Math.max(0, ...map.nodes.map(n => n.id)) + 1;
    const hits = (n, x, y, pad = 4) => { const s = sizeOf(n); return Math.abs(n.x - x) < s.w / 2 + pad && Math.abs(n.y - y) < s.h / 2 + pad; };
    // 그 자리의 칸. 묶음은 다른 칸이 없을 때만
    const nodeAt = (p, but) => [...map.nodes].reverse().sort((a, b) => (a.shape === 'group') - (b.shape === 'group')).find(n => n.id !== but && hits(n, p.x, p.y));

    function connect(a, b, more = {}) {
      const soft = nodeOf(a).shape === 'idea' && nodeOf(b).shape === 'idea';
      map.links.push({ a, b, text: '', arrow: soft ? 0 : 1, dash: false, route: soft ? 'curve' : 'elbow', as: '', bs: '', ...more });
    }

    function add(shape, x, y, { parent = null, grow = null, like = null } = {}) {
      if (!room()) return;
      const auto = AUTO.includes(shape), [, w, h] = SHAPES[shape];
      const node = { id: newId(), text: shape === 'op' ? '+' : '', x: auto || !snapOn ? Math.round(x) : snap(x), y: auto || !snapOn ? Math.round(y) : snap(y), color: like?.color ?? 0, shape };
      if (!auto) Object.assign(node, like?.shape === shape ? { w: like.w, h: like.h } : { w, h });
      map.nodes.push(node);
      if (parent) connect(parent.id, node.id);
      pick(node.id);
      write(node.id, true, grow);
    }

    // 이어서 추가: 고른 쪽으로, 다른 칸과 겹치지 않는 가까운 자리에 놓습니다.
    function addNext(parent, side = '') {
      if (!parent || ['group', 'text'].includes(parent.shape)) return;
      const up = map.links.find(l => l.b === parent.id), from = up && nodeOf(up.a), size = sizeOf(parent);
      const idea = parent.shape === 'idea';
      if (idea) {
        const kids = map.links.filter(l => l.a === parent.id).map(l => nodeOf(l.b)), right = kids.filter(k => k.x >= parent.x).length;
        side = from ? (parent.x < from.x ? 'w' : 'e') : right <= kids.length - right ? 'e' : 'w';
      } else side = side || (from ? BACK[sidesOf(from, parent, up)[1]] : 's');
      const shape = idea ? 'idea' : ['diamond', 'op', 'round', 'image'].includes(parent.shape) ? 'rect' : parent.shape;
      const w = idea ? 140 : shape === parent.shape ? parent.w : SHAPES[shape][1], h = idea ? 38 : shape === parent.shape ? parent.h : SHAPES[shape][2];
      const [dx, dy] = DIR[side], gap = idea ? 60 : 50;
      let x = parent.x + dx * (size.w / 2 + w / 2 + gap), y = parent.y + dy * (size.h / 2 + h / 2 + gap);
      const blocked = (x, y) => map.nodes.some(n => { const s = sizeOf(n); return n.shape !== 'group' && Math.abs(n.x - x) < (s.w + w) / 2 && Math.abs(n.y - y) < (s.h + h) / 2 + 10; });
      const [x0, y0] = [x, y];
      for (let i = 1; blocked(x, y) && i < 400; i++) { const off = (i % 2 ? 1 : -1) * Math.ceil(i / 2) * 30; if (dx) y = y0 + off; else x = x0 + off; }
      add(shape, x, y, { parent, like: parent, grow: idea ? { side: dx, edge: parent.x + dx * (size.w / 2 + gap) } : null });
    }
    function addSibling(node) {
      const up = map.links.find(l => l.b === node.id);
      addNext(up ? nodeOf(up.a) : node);
    }
    // 도형 모음에서 눌렀을 때: 화면 가운데, 겹치면 아래로
    function addShape(shape) {
      finish();
      const c = center(), [, w, h] = SHAPES[shape];
      while (shape !== 'group' && map.nodes.some(n => n.shape !== 'group' && Math.abs(n.x - c.x) < (sizeOf(n).w + w) / 2 && Math.abs(n.y - c.y) < (sizeOf(n).h + h) / 2)) c.y += 30;
      dropShape(shape, c);
    }
    function dropShape(shape, p) {
      // 아무것도 적지 않은 첫 칸은 치웁니다.
      if (map.nodes.length === 1 && map.nodes[0].shape === 'idea' && !map.nodes[0].text) map = { nodes: [], links: [] };
      lastShape = shape === 'group' ? lastShape : shape;
      add(shape, p.x, p.y);
    }

    async function addImages(files, p = center()) {
      finish();
      const pictures = [...files].filter(f => f.type.startsWith('image/'));
      if (!pictures.length) { showToast(t`그림 파일을 골라 주세요.`, 'warn'); return; }
      const added = [];
      for (const file of pictures) {
        try {
          const { data, w, h } = await readImage(file);
          if (!dialog.open || !room()) break;
          if (!added.length && map.nodes.length === 1 && map.nodes[0].shape === 'idea' && !map.nodes[0].text) map = { nodes: [], links: [] };
          const k = Math.min(1, 320 / w, 260 / h), node = { id: newId(), text: '', x: Math.round(p.x), y: Math.round(p.y), color: 0, shape: 'image', w: Math.max(30, Math.round(w * k)), h: Math.max(24, Math.round(h * k)), img: keepImage(data) };
          if (added.length) node.x = Math.round(added[added.length - 1].x + (added[added.length - 1].w + node.w) / 2 + 30);
          map.nodes.push(node);
          added.push(node);
        } catch (err) { showToast(err.message, 'error'); }
      }
      if (!added.length) return;
      finish();
      pick(...added.map(n => n.id));
      commit();
      svg.focus();
    }

    // 묶음을 옮기면 안에 든 것도 따라갑니다.
    function shift(node, x, y) {
      const dx = Math.round(x) - node.x, dy = Math.round(y) - node.y;
      for (const p of partsOf([node.id], node.shape !== 'group')) { p.node.x += dx; p.node.y += dy; }
    }
    function arrange(how) {
      let nodes = map.nodes.filter(n => sel.has(n.id));
      const inner = new Set(nodes.filter(n => n.shape === 'group').flatMap(g => partsOf([g.id]).map(p => p.node)).filter(n => !(n.shape === 'group' && sel.has(n.id) && !nodes.some(g => g !== n && g.shape === 'group' && partsOf([g.id]).some(p => p.node === n)))));
      nodes = nodes.filter(n => !inner.has(n));   // 함께 고른 묶음 안의 것은 묶음을 따라갑니다
      if (nodes.length < 2) return;
      const size = new Map(nodes.map(n => [n, sizeOf(n)]));
      const x1 = Math.min(...nodes.map(n => n.x - size.get(n).w / 2)), x2 = Math.max(...nodes.map(n => n.x + size.get(n).w / 2));
      const y1 = Math.min(...nodes.map(n => n.y - size.get(n).h / 2)), y2 = Math.max(...nodes.map(n => n.y + size.get(n).h / 2));
      const spread = (axis, len, from, to) => {
        const row = [...nodes].sort((a, b) => a[axis] - b[axis]), gap = (to - from - row.reduce((s, n) => s + size.get(n)[len], 0)) / (row.length - 1);
        let at = from;
        for (const n of row) { const c = at + size.get(n)[len] / 2; at += size.get(n)[len] + gap; axis === 'x' ? shift(n, c, n.y) : shift(n, n.x, c); }
      };
      const fixed = nodes.filter(n => !AUTO.includes(n.shape) && n.shape !== 'group');
      const widest = Math.max(...fixed.map(n => n.w)), tallest = Math.max(...fixed.map(n => sizeOf(n).h));
      ({
        left: () => nodes.forEach(n => shift(n, x1 + size.get(n).w / 2, n.y)), centerX: () => nodes.forEach(n => shift(n, (x1 + x2) / 2, n.y)), right: () => nodes.forEach(n => shift(n, x2 - size.get(n).w / 2, n.y)),
        top: () => nodes.forEach(n => shift(n, n.x, y1 + size.get(n).h / 2)), centerY: () => nodes.forEach(n => shift(n, n.x, (y1 + y2) / 2)), bottom: () => nodes.forEach(n => shift(n, n.x, y2 - size.get(n).h / 2)),
        spaceX: () => spread('x', 'w', x1, x2), spaceY: () => spread('y', 'h', y1, y2),
        // 그림은 비율을 지킵니다
        sameW: () => fixed.forEach(n => { if (n.shape === 'image') n.h = Math.round(n.h * widest / n.w); n.w = widest; }), sameH: () => fixed.forEach(n => { if (n.shape === 'image') n.w = Math.round(n.w * tallest / n.h); n.h = tallest; })
      })[how]();
      commit();
    }

    // 둘 이상 골랐으면 고른 것만, 아니면 전부. 글자와 묶음은 옮기지 않되, 묶음은 안에 있던 것에 맞춰 다시 두릅니다.
    function layout(down) {
      finish();
      const free = (n) => !['group', 'text'].includes(n.shape);
      const nodes = map.nodes.filter(n => free(n) && (sel.size < 2 || sel.has(n.id)));
      if (nodes.length < 2) return;
      const groups = map.nodes.filter(n => n.shape === 'group').sort((a, b) => a.w * a.h - b.w * b.h).map(g => [g, partsOf([g.id]).map(p => p.node).filter(n => n !== g)]);
      const before = boundsOf({ nodes, links: [] }), { spot, skips, inside } = layered(nodes, map.links, down);
      for (const n of nodes) Object.assign(n, { x: Math.round(spot.get(n.id).x), y: Math.round(spot.get(n.id).y) });
      const after = boundsOf({ nodes, links: [] }), dx = snap(before.x1 - after.x1), dy = snap(before.y1 - after.y1);
      for (const n of nodes) { n.x += dx; n.y += dy; }
      for (const l of inside) l.as = l.bs = skips.has(l) ? (down ? 'e' : 'n') : '';
      for (const [g, members] of groups) {
        if (!members.some(m => nodes.includes(m) || m.shape === 'group')) continue;
        const b = boundsOf({ nodes: members, links: [] });
        Object.assign(g, { x: Math.round((b.x1 + b.x2) / 2), y: Math.round((b.y1 + b.y2) / 2) - 9, w: Math.ceil(b.x2 - b.x1) + 40, h: Math.ceil(b.y2 - b.y1) + 58 });
      }
      commit();
      fit();
    }

    function remove() {
      finish();
      map.nodes = map.nodes.filter(n => !sel.has(n.id));
      map.links = map.links.filter((l, i) => i !== pickedLink && !sel.has(l.a) && !sel.has(l.b));
      pick();
      commit();
    }
    const usedImages = (nodes) => Object.fromEntries(nodes.filter(n => n.img).map(n => [n.img, images[n.img]]));
    const copied = (ids = sel) => { const nodes = map.nodes.filter(n => ids.has(n.id)); return JSON.stringify({ images: usedImages(nodes), nodes, links: map.links.filter(l => ids.has(l.a) && ids.has(l.b)) }); };
    // 복사한 것을 off 만큼 비켜 넣고, 옛 번호 → 새 번호를 돌려줍니다.
    function insert(from, off) {
      const add = JSON.parse(from), ids = new Map();
      if (!room(add.nodes.length)) return null;
      let id = newId();
      for (const n of add.nodes) { ids.set(n.id, id); map.nodes.push({ ...n, id: id++, x: n.x + off, y: n.y + off, ...(n.img ? { img: keepImage(add.images[n.img]) } : {}) }); }
      for (const l of add.links) map.links.push({ ...l, a: ids.get(l.a), b: ids.get(l.b) });
      return ids;
    }
    function paste(from) {
      const ids = from && insert(from, 30);
      if (!ids) return;
      pick(...ids.values());
      commit();
    }
    // 도형을 끌기 시작할 때. Ctrl 을 누르고 있으면 원래 것은 두고 복사한 것을 끕니다.
    function startMove(copy) {
      if (!sel.has(drag.id)) pick(drag.id);
      drag.parts = partsOf(sel);
      if (!copy) return;
      const ids = insert(copied(new Set(drag.parts.map(p => p.node.id))), 0);
      if (!ids) { drag.mode = 'none'; return; }
      drag.copy = true;
      drag.id = ids.get(drag.id);
      pick(...[...sel].map(id => ids.get(id)));
      drag.parts = [...ids.values()].map(nodeOf).map(node => ({ node, x: node.x, y: node.y }));
    }

    // 칸이나 선 위에 글 쓰는 곳을 겹쳐 띄웁니다. 새 생각을 비워 두고 끝내면 만들지 않은 것으로 합니다.
    // grow: 글이 길어지면 부모 쪽 가장자리는 두고 바깥으로 늘립니다.
    function write(key, isNew = false, grow = null) {
      finish();
      const link = typeof key === 'string' ? map.links[Number(key.slice(4))] : null, node = link ? null : nodeOf(key);
      if (!link && !node) return;
      const spot = () => link ? { ...routeOf(nodeOf(link.a), nodeOf(link.b), link).mid, w: Math.max(110, link.text.length * 13 + 24), h: 28 } : { x: node.x, y: node.y, ...sizeOf(node) };
      // 화면 밖에 생긴 칸은 보이게 옮깁니다.
      const s = spot(), hw = Math.min(s.w / 2 * view.k + 30, svg.clientWidth / 2), hh = Math.min(s.h / 2 * view.k + 24, svg.clientHeight / 2), sx = s.x * view.k + view.x, sy = s.y * view.k + view.y;
      view.x += clamp(sx, hw, svg.clientWidth - hw) - sx;
      view.y += clamp(sy, hh, svg.clientHeight - hh) - sy;
      const target = link || node, box = document.createElement('textarea');
      box.maxLength = link ? 100 : MAX_TEXT;
      box.value = target.text;
      box.setAttribute('aria-label', t`글`);
      box.placeholder = t`글을 적으세요`;
      writing = { key, isNew, box, target, isLink: Boolean(link) };
      const place = () => {
        const s = spot(), k = view.k, top = node?.shape === 'group', under = node?.shape === 'image';
        const w = Math.max(s.w, 120) * k, h = (top ? 40 : under ? s.lines.length * LINE + 10 : s.h) * k, lines = node ? s.lines.length : 1;
        box.style.cssText = `width:${w + 6}px;height:${h + 4}px;left:${s.x * k + view.x - w / 2 - 3}px;top:${(s.y + (under ? s.h / 2 : -s.h / 2)) * k + view.y - 2}px;font-size:${14 * k}px;line-height:${LINE * k}px;padding:${Math.max(0, (h / k - lines * LINE) / 2 - 1) * k}px ${6 * k}px 0`;
      };
      box.addEventListener('input', () => {
        target.text = link ? box.value.replace(/\n/g, ' ') : box.value;
        if (grow) node.x = Math.round(grow.edge + grow.side * sizeOf(node).w / 2);
        place();
        paint();
      });
      box.addEventListener('keydown', (e) => {
        e.stopPropagation();
        if (e.isComposing) return;   // 한글을 조합하는 중의 Enter
        if (e.key === 'Escape' || (e.key === 'Enter' && !e.shiftKey)) { e.preventDefault(); finish(); svg.focus(); }
        else if (e.key === 'Tab') { e.preventDefault(); const from = finish(); svg.focus(); if (from) addNext(from); }
        else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); get('[data-save]').click(); }
      });
      box.addEventListener('blur', () => finish());
      area.append(box);
      place();
      paint();
      box.focus();
      box.select();
    }
    function finish() {
      if (!writing) return null;
      const { key, isNew, box, target, isLink } = writing;
      writing = null;
      target.text = isLink ? box.value.replace(/\s+/g, ' ').trim() : box.value.trim();
      box.remove();
      if (!isLink && !target.text && isNew && AUTO.includes(target.shape)) {
        map.nodes = map.nodes.filter(n => n !== target);
        map.links = map.links.filter(l => l.a !== key && l.b !== key);
        sel.delete(key);
      }
      commit();
      return isLink ? null : nodeOf(key) || null;
    }

    // 함께 움직일 칸: 생각은 그 아래로 이어진 생각까지, 묶음은 안에 든 것까지. alone 이면 고른 것만(방향키).
    function partsOf(ids, alone) {
      const all = new Set(ids);
      if (!alone) for (const id of all) {
        const n = nodeOf(id);
        if (n.shape === 'idea') for (const l of map.links) if (l.a === id && nodeOf(l.b).shape === 'idea') all.add(l.b);
        if (n.shape === 'group') for (const m of map.nodes) if (m !== n && hits(n, m.x, m.y, 0) && !(m.shape === 'group' && m.w * m.h >= n.w * n.h)) all.add(m.id);
      }
      return [...all].map(id => ({ node: nodeOf(id), x: nodeOf(id).x, y: nodeOf(id).y }));
    }
    // 다른 칸의 가운데 · 가장자리나 같은 간격에 맞으면 붙고 맞춤선을 보입니다. 아니면 모눈에 맞춥니다(생각은 빼고).
    // 자동 보정을 껐거나(on) Alt 를 누르고 있으면 옮기지 않고, 딱 맞았을 때 맞춤선만 보입니다.
    function align(node, x, y, moving, on) {
      const { w, h } = sizeOf(node), near = on ? 7 / view.k : 1, guides = [], out = on && node.shape !== 'idea' ? [snap(x), snap(y)] : [x, y];
      [[x, w, 'x', 'w'], [y, h, 'y', 'h']].forEach(([v, size, axis, len], i) => {
        let best = near;
        for (const o of map.nodes) {
          if (moving.has(o)) continue;
          const os = sizeOf(o);
          for (const [mine, theirs] of [[0, o[axis]], [-size / 2, o[axis] - os[len] / 2], [size / 2, o[axis] + os[len] / 2]]) {
            const off = Math.abs(v + mine - theirs);
            if (off >= best) continue;
            best = off;
            out[i] = theirs - mine;
            const other = i ? 'x' : 'y', here = i ? x : y, from = Math.min(o[other], here) - 60, to = Math.max(o[other], here) + 60;
            guides[i] = i ? `M${from},${theirs}H${to}` : `M${theirs},${from}V${to}`;
          }
        }
        if (best < near) return;
        // 같은 줄에 있는 이웃들과 간격이 같아지는 자리
        const cross = i ? 'x' : 'y', wide = i ? 'w' : 'h', here = i ? x : y, mine = i ? w : h;
        const row = map.nodes.filter(o => !moving.has(o) && o.shape !== 'group' && Math.abs(o[cross] - here) < (sizeOf(o)[wide] + mine) / 2)
          .map(o => ({ from: o[axis] - sizeOf(o)[len] / 2, to: o[axis] + sizeOf(o)[len] / 2 })).sort((a, b) => a.from - b.from);
        row.slice(1).forEach((b, k) => {
          const a = row[k], gap = b.from - a.to;
          if (gap <= 0) return;
          const spots = [[b.to + gap + size / 2, [a.to, b.from], [b.to, b.to + gap]], [a.from - gap - size / 2, [a.from - gap, a.from], [a.to, b.from]]];
          if (gap > size) spots.push([(a.to + b.from) / 2, [a.to, (a.to + b.from - size) / 2], [(a.to + b.from + size) / 2, b.from]]);
          for (const [at, ...bars] of spots) {
            const off = Math.abs(v - at);
            if (off >= best) continue;
            best = off;
            out[i] = at;
            guides[i] = bars.map(([p, q]) => i ? `M${here - 5},${p}h10m-5,0V${q}m-5,0h10` : `M${p},${here - 5}v10m0,-5H${q}m0,-5v10`).join(' ');
          }
        });
      });
      return on ? { x: out[0], y: out[1], guides } : { x, y, guides };   // guides: [세로선, 가로선]
    }

    svg.addEventListener('pointerdown', (e) => {
      if (!e.isPrimary || e.button === 1) return;
      e.preventDefault();
      finish();
      svg.focus({ preventScroll: true });
      const hit = (name) => e.target.closest(`[data-${name}]`), port = hit('port'), size = hit('size'), node = hit('node'), link = hit('link');
      drag = { mode: 'pan', sx: e.clientX, sy: e.clientY, view: { ...view }, moved: false };
      if (e.button) { /* 오른쪽 단추는 늘 이동 */ }
      else if (port) { drag = { ...drag, mode: 'join', id: Number(port.dataset.port), side: port.dataset.side, to: toWorld(e) }; pick(drag.id); }
      else if (size) { const n = only(), [cx, cy] = size.dataset.size.split(',').map(Number), s = sizeOf(n); drag = { ...drag, mode: 'size', n, cx, cy, fx: n.x - cx * s.w / 2, fy: n.y - cy * s.h / 2 }; }
      else if (node) {
        const id = Number(node.dataset.node);
        drag.tap = 'node' + id;
        drag = { ...drag, mode: 'move', id };
        pickedLink = -1;
        if (e.shiftKey) { drag.toggle = true; drag.tap = ''; }   // 끌지 않고 떼면 선택에 더하거나 뺍니다
        else if (!sel.has(id)) pick(id);
      } else if (link) { pick(); pickedLink = Number(link.dataset.link); drag.tap = 'link' + pickedLink; }
      else {   // 빈 곳: 끌면 네모 안의 칸을 고릅니다. 손가락은 오른쪽 단추가 없으므로 화면을 옮깁니다.
        if (!e.shiftKey) { pick(); drag.tap = 'empty'; }
        if (e.pointerType !== 'touch' || e.shiftKey) drag = { ...drag, mode: 'pick', from: toWorld(e), to: toWorld(e), had: new Set(sel) };
      }
      svg.setPointerCapture(e.pointerId);
      paint();
    });
    svg.addEventListener('pointermove', (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
      if (!drag.moved && Math.hypot(dx, dy) < 4) return;
      if (!drag.moved && drag.mode === 'move') startMove(e.ctrlKey || e.metaKey);
      drag.moved = true;
      if (drag.mode === 'pan') Object.assign(view, { x: drag.view.x + dx, y: drag.view.y + dy });
      else if (drag.mode === 'move') {
        const main = drag.parts.find(p => p.node.id === drag.id);
        const to = align(main.node, main.x + dx / view.k, main.y + dy / view.k, new Set(drag.parts.map(p => p.node)), snapOn && !e.altKey);
        let mx = to.x - main.x, my = to.y - main.y;
        if (e.shiftKey) {   // 더 많이 끈 쪽으로만
          if (Math.abs(dx) >= Math.abs(dy)) { my = 0; to.guides[1] = ''; } else { mx = 0; to.guides[0] = ''; }
        }
        drag.guides = to.guides;
        for (const p of drag.parts) Object.assign(p.node, { x: Math.round(p.x + mx), y: Math.round(p.y + my) });
      } else if (drag.mode === 'size') {
        const p = toWorld(e), { n, cx, cy, fx, fy } = drag;
        const fitTo = snapOn && !e.altKey ? snap : Math.round;
        if (n.shape === 'image') {   // 그림은 비율을 지킵니다
          drag.ratio ??= n.h / n.w;
          n.w = clamp(fitTo(Math.max((p.x - fx) * cx, (p.y - fy) * cy / drag.ratio)), Math.max(30, 24 / drag.ratio), Math.min(4000, 4000 / drag.ratio));
          n.h = Math.round(n.w * drag.ratio);
        } else {
          n.w = clamp(fitTo((p.x - fx) * cx), 30, 4000);
          n.h = clamp(fitTo((p.y - fy) * cy), 24, 4000);
        }
        const s = sizeOf(n);
        n.x = Math.round(fx + cx * s.w / 2);
        n.y = Math.round(fy + cy * s.h / 2);
      } else if (drag.mode === 'pick') {
        drag.to = toWorld(e);
        const [x1, x2] = [drag.from.x, drag.to.x].sort((a, b) => a - b), [y1, y2] = [drag.from.y, drag.to.y].sort((a, b) => a - b);
        sel = new Set([...drag.had, ...map.nodes.filter(n => { const s = sizeOf(n); return n.x - s.w / 2 >= x1 && n.x + s.w / 2 <= x2 && n.y - s.h / 2 >= y1 && n.y + s.h / 2 <= y2; }).map(n => n.id)]);
      } else if (drag.mode === 'join') { drag.to = toWorld(e); drag.over = nodeAt(drag.to, drag.id)?.id; }
      svg.classList.toggle('panning', drag.mode === 'pan');
      svg.classList.toggle('copying', Boolean(drag.copy));
      paint();
    });
    const drop = (e) => {
      if (!drag) return;
      const d = drag, before = tapped;
      drag = tapped = null;
      svg.classList.remove('panning', 'copying');
      if (e.type === 'pointercancel') { map = JSON.parse(steps[at]); sel = new Set([...sel].filter(nodeOf)); paint(); return; }
      if (d.mode === 'join') return joinTo(d);
      if (d.mode === 'move' && !d.moved) {
        if (!d.toggle) pick(d.id); else if (sel.has(d.id)) sel.delete(d.id); else sel.add(d.id);
      }
      // 복사했다가 제자리에 놓으면 겹친 것이 보이지 않으므로 없던 일로 합니다.
      if (d.copy && d.parts.every(p => p.node.x === p.x && p.node.y === p.y)) { map = JSON.parse(steps[at]); pick(); }
      // 크기를 줄여도 글보다 작아지지는 않으므로, 보이는 높이를 남깁니다.
      if (d.mode === 'size') d.n.h = sizeOf(d.n).h;
      commit();
      // 누를 때마다 그림을 다시 그려 dblclick 이 생기지 않으므로, 두 번 누른 것을 직접 봅니다.
      if (d.moved || !d.tap) return;
      if (!before || before.what !== d.tap || e.timeStamp - before.time >= 450 || Math.hypot(e.clientX - before.x, e.clientY - before.y) >= 12) {
        tapped = { what: d.tap, time: e.timeStamp, x: e.clientX, y: e.clientY };
        return;
      }
      const p = toWorld(e);
      if (d.tap === 'empty') add(lastShape, p.x, p.y); else write(d.mode === 'move' ? d.id : d.tap);
    };
    function joinTo(d) {
      const from = nodeOf(d.id), soft = from.shape === 'idea';
      if (!d.moved) return addNext(from, d.side);
      if (d.over) {
        const to = nodeOf(d.over), near = to.shape === 'idea' ? '' : Object.keys(DIR).find(s => { const p = anchor(to, s); return Math.hypot(p.x - d.to.x, p.y - d.to.y) < 18 / view.k; }) || '';
        const same = map.links.findIndex(l => l.a === d.id && l.b === d.over), back = map.links.some(l => l.a === d.over && l.b === d.id);
        if (same >= 0) { if (!soft) Object.assign(map.links[same], { as: d.side, bs: near }); }   // 이미 이은 것은 붙는 쪽만 바꿉니다
        else if (!(back && soft && to.shape === 'idea')) connect(d.id, d.over, { as: soft ? '' : d.side, bs: near });
        pick();
        pickedLink = map.links.findIndex(l => l.a === d.id && l.b === d.over);
        return commit();
      }
      if (hits(from, d.to.x, d.to.y, 0)) return commit();
      add(['diamond', 'op', 'round', 'image'].includes(from.shape) ? 'rect' : from.shape, d.to.x, d.to.y, { parent: from, like: from });
    }
    svg.addEventListener('pointerup', drop);
    svg.addEventListener('pointercancel', drop);
    svg.addEventListener('contextmenu', (e) => e.preventDefault());
    area.addEventListener('wheel', (e) => {
      e.preventDefault();
      if (writing || drag) return;
      const box = svg.getBoundingClientRect(), unit = e.deltaMode ? 32 : 1;
      if (e.ctrlKey || e.metaKey) zoom(view.k * Math.exp(-clamp(e.deltaY * unit, -120, 120) * 0.0025), e.clientX - box.left, e.clientY - box.top);
      else { view.x -= (e.shiftKey ? e.deltaY : e.deltaX) * unit; view.y -= (e.shiftKey ? 0 : e.deltaY) * unit; paint(); }
    }, { passive: false });

    // 도형 모음: 누르면 가운데에, 끌면 놓은 자리에
    const shapes = get('.map-shapes');
    let carried = null;
    shapes.addEventListener('pointerdown', (e) => {
      const button = e.target.closest('[data-shape]');
      if (!button || e.button || !e.isPrimary) return;
      carried = { shape: button.dataset.shape, x: e.clientX, y: e.clientY, icon: button.querySelector('svg'), ghost: null, id: e.pointerId };
    });
    const carry = (e) => {
      if (!carried || e.pointerId !== carried.id) return;
      if (!carried.ghost) {
        if (Math.hypot(e.clientX - carried.x, e.clientY - carried.y) < 6) return;
        carried.ghost = carried.icon.cloneNode(true);
        carried.ghost.classList.add('map-ghost');
        dialog.append(carried.ghost);
      }
      carried.ghost.style.left = `${e.clientX}px`;
      carried.ghost.style.top = `${e.clientY}px`;
    };
    const release = (e) => {
      if (!carried || e.pointerId !== carried.id) return;
      const { shape, ghost } = carried;
      carried = null;
      if (!ghost) return;   // 끌지 않았으면 click 이 처리합니다
      ghost.remove();
      const box = area.getBoundingClientRect();
      if (e.type === 'pointerup' && e.clientX > box.left && e.clientX < box.right && e.clientY > box.top && e.clientY < box.bottom) { finish(); dropShape(shape, toWorld(e)); }
    };
    window.addEventListener('pointermove', carry);
    for (const type of ['pointerup', 'pointercancel']) window.addEventListener(type, release);
    shapes.addEventListener('dragstart', (e) => e.preventDefault());
    get('[data-image]').addEventListener('click', () => get('[data-file]').click());
    get('[data-file]').addEventListener('change', (e) => { const files = [...e.target.files]; e.target.value = ''; if (files.length) addImages(files); });
    dialog.addEventListener('dragover', (e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); e.dataTransfer.dropEffect = area.contains(e.target) ? 'copy' : 'none'; } });
    dialog.addEventListener('drop', (e) => { e.preventDefault(); if (area.contains(e.target) && e.dataTransfer.files.length) addImages(e.dataTransfer.files, toWorld(e)); });
    // 복사는 표시만 클립보드에 남겨, 나중에 캡처한 그림을 붙이는 것과 구별합니다.
    const MARK = 'vibe-tracker-map';
    dialog.addEventListener('copy', (e) => { if (document.activeElement !== svg || !sel.size) return; clip = copied(); e.clipboardData.setData('text/plain', MARK); e.preventDefault(); });
    dialog.addEventListener('paste', (e) => {
      const files = [...e.clipboardData.files].filter(f => f.type.startsWith('image/'));
      if (files.length) { e.preventDefault(); addImages(files); }
      else if (document.activeElement === svg && e.clipboardData.getData('text/plain') === MARK) { e.preventDefault(); paste(clip); }
    });
    shapes.addEventListener('click', (e) => { const button = e.target.closest('[data-shape]'); if (button) addShape(button.dataset.shape); });

    const actions = {
      child: () => addNext(only()), edit: () => write(pickedLink >= 0 ? 'link' + pickedLink : only()?.id), remove, copy: () => paste(copied()),
      undo: () => step(-1), redo: () => step(1), out: () => zoom(view.k / 1.2), in: () => zoom(view.k * 1.2), fit
    };
    get('.map-bar').addEventListener('click', (e) => {
      const button = e.target.closest('button');
      if (!button) return;
      finish();
      if (button.dataset.align) arrange(button.dataset.align);
      else if (button.dataset.toggle === 'snap') { snapOn = !snapOn; writeStore(SNAP_KEY, snapOn); paint(); }
      else if (button.dataset.toggle) { guidesOn = !guidesOn; writeStore(GUIDE_KEY, guidesOn); paint(); }
      else if (button.dataset.color) { for (const id of sel) nodeOf(id).color = Number(button.dataset.color); commit(); }
      else actions[button.dataset.do]();
      if (!writing) svg.focus();
    });
    get('.link-tools').addEventListener('change', (e) => {
      const link = map.links[pickedLink], name = e.target.dataset.set;
      if (!link) return;
      link[name] = name === 'dash' ? e.target.checked : name === 'arrow' ? Number(e.target.value) : e.target.value;
      commit();
    });
    get('[data-layout]').addEventListener('change', (e) => { const way = e.target.value; e.target.value = ''; if (way) layout(way === 'down'); svg.focus(); });
    // 예시는 지금 그림의 아래에 더합니다. 빈 맵이면 그 자리에.
    get('[data-example]').addEventListener('change', (e) => {
      finish();
      const name = e.target.value, had = map.nodes.filter(n => n.text || !AUTO.includes(n.shape)).length;
      e.target.value = '';
      if (!name) return;
      const add = example(name);
      if (!room(add.nodes.length)) return;
      if (!had) map = { nodes: [], links: [] };
      const b = boundsOf(map), a = boundsOf(add), id = newId() - 1, dx = had ? b.x1 - a.x1 : 0, dy = had ? b.y2 + 80 - a.y1 : 0;
      map.nodes.push(...add.nodes.map(n => ({ ...n, id: n.id + id, x: snap(n.x + dx), y: snap(n.y + dy) })));
      map.links.push(...add.links.map(l => ({ ...l, a: l.a + id, b: l.b + id })));
      lastShape = 'rect';
      pick();
      commit();
      fit();
      svg.focus();
    });
    // Alt 를 떼면 브라우저가 메뉴로 초점을 옮기는 것을 막습니다.
    dialog.addEventListener('keyup', (e) => { if (e.key === 'Alt') e.preventDefault(); });
    dialog.addEventListener('keydown', (e) => {
      if (e.key === 'Alt') { e.preventDefault(); return; }
      const ctrl = e.ctrlKey || e.metaKey, key = e.key.toLowerCase(), node = only();
      if (ctrl && key === 's') { e.preventDefault(); get('[data-save]').click(); return; }
      if (document.activeElement !== svg || e.isComposing) return;
      const arrow = { arrowleft: 'w', arrowright: 'e', arrowup: 'n', arrowdown: 's' }[key];
      const by = e.altKey || e.shiftKey ? 1 : GRID;
      if (arrow && e.altKey) e.preventDefault();   // Alt+← 는 브라우저의 뒤로 가기
      const run = ctrl ? { z: e.shiftKey ? actions.redo : actions.undo, y: actions.redo, a: () => { pick(...map.nodes.map(n => n.id)); paint(); }, d: sel.size && actions.copy }[key]
        : arrow && sel.size ? () => { for (const p of partsOf(sel, true)) { p.node.x += DIR[arrow][0] * by; p.node.y += DIR[arrow][1] * by; } commit(); }
        : e.shiftKey && key === 'tab' ? null   // 도구 단추로 돌아갑니다
        : { tab: node && actions.child, enter: node && (() => node.shape === 'idea' ? addSibling(node) : write(node.id)), f2: (node || pickedLink >= 0) && actions.edit, delete: remove, backspace: remove }[key];
      if (run) { e.preventDefault(); run(); }
      else if (!ctrl && !e.altKey && node && (e.key.length === 1 || e.key === 'Process')) write(node.id);   // 고른 칸에 바로 적기
    });

    async function close() {
      finish();
      if (saving) return;
      if (dirty() && !await confirmDanger({ title: t`저장하지 않고 닫을까요?`, bodyHtml: `<p>${t`방금 그린 내용이 사라집니다.`}</p>`, confirmText: t`저장하지 않고 닫기` })) return;
      dialog.close();
    }
    const warn = (e) => { if (dirty() || writing) e.preventDefault(); };
    window.addEventListener('beforeunload', warn);
    // 그림 파일 창을 취소한 신호도 여기까지 올라오므로, 이 창의 것만 받습니다.
    dialog.addEventListener('cancel', (e) => { if (e.target !== dialog) return; e.preventDefault(); close(); });
    dialog.addEventListener('close', () => {
      window.removeEventListener('beforeunload', warn);
      window.removeEventListener('pointermove', carry);
      for (const type of ['pointerup', 'pointercancel']) window.removeEventListener(type, release);
      dialog.remove();
    });
    get('[data-close]').addEventListener('click', close);
    get('[data-save]').addEventListener('click', async () => {
      finish();
      if (saving) return;
      const nodes = map.nodes.filter(n => n.text || !AUTO.includes(n.shape));
      if (!nodes.length) { showToast(t`생각이나 도형을 하나 이상 넣어 주세요.`, 'error'); return; }
      const keep = new Set(nodes.map(n => n.id)), links = map.links.filter(l => keep.has(l.a) && keep.has(l.b));
      const drawn = JSON.stringify({ nodes, links, images: usedImages(nodes) });
      if (drawn.length > MAX_SIZE) { showToast(t`마인드 맵이 너무 큽니다. 그림을 줄이거나 둘로 나눠 주세요.`, 'error'); return; }
      const named = nodes.filter(n => n.text), top = named.find(n => !links.some(l => l.b === n.id)) || named[0];
      const name = get('[data-title]').value.trim() || (top ? nameOf(top).slice(0, 160) : heading);
      saving = true;
      get('[data-save]').disabled = true;
      try {
        await save({ title: name, author: get('[data-author]').value.trim(), mindmap: drawn });
        dialog.close();
      } catch (err) {
        showToast(err.message, 'error');
      } finally {
        saving = false;
        get('[data-save]').disabled = false;
      }
    });

    dialog.showModal();
    fit();
    if (fresh) { pick(1); write(1); } else svg.focus();
  }

  return { open, thumbnail, outline, count: (text) => parse(text).nodes.length };
})();
