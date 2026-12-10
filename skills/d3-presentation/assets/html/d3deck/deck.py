# -*- coding: utf-8 -*-
"""Deck state, slide functions and the build (the module is named deck so that the
exported build() function does not shadow it on the package).

Slides are appended in call order, like frames in a .tex file. build() renders
every slide inside the D3 frame, resolves jump marks, embeds the fonts (Inclusive Sans UW, D3 Symbols)
and writes one self-contained HTML file.
"""
import base64
import html as _html
import json
import os
import re
import warnings

from . import chrome, components, engine, kit, nav, paths, presenter

STRUCTURAL = ('title', 'agenda', 'section', 'thankyou')
NUMBERED_KINDS = ('content', 'agenda', 'section', 'backuphome')
FACES = (('InclusiveSansUW-Regular.ttf', 400, 'normal'), ('InclusiveSansUW-Italic.ttf', 400, 'italic'),
         ('InclusiveSansUW-Medium.ttf', 500, 'normal'), ('InclusiveSansUW-SemiBold.ttf', 600, 'normal'),
         ('InclusiveSansUW-Bold.ttf', 700, 'normal'))
UNI_FACES = FACES
# Inclusive Sans UW has no Greek, primes, arrows or math operators: 'D3 Symbols' (an Inter subset) fills them in.
SYMBOL_FACES = (('D3Symbols-Regular.ttf', 400), ('D3Symbols-Bold.ttf', 700))
SYMBOL_RANGE = 'U+0370-03FF,U+2032-2033,U+2190-21FF,U+2200-22FF,U+2713'
LOOKS = ('klar', 'beamer', 'uni')
DEFAULT_CHAIR = 'Chair of Information Systems and Business Analytics'
DEFAULT_CHAIR_DE = 'Lehrstuhl für Wirtschaftsinformatik und Business Analytics'
FEELS = ('calm', 'rich', 'interactive')


def parse_time(t):
    """'0:45', '1:30', 45 or None -> seconds (0 when no budget)."""
    if t in (None, ''):
        return 0
    if isinstance(t, (int, float)):
        return int(t)
    m = re.fullmatch(r'(\d+):([0-5]\d)', str(t).strip())
    if not m:
        raise ValueError(f'time={t!r}: write minutes:seconds, e.g. time="0:45"')
    return int(m.group(1)) * 60 + int(m.group(2))


# What counts as an interaction for feel='interactive': the same markers shoot.py's signature counts.
INTERACTIVE = re.compile(r'data-k=|data-pop=|<button\b|<input\b|<select\b|class="[^"]*\bcite\b')


class Slide:
    def __init__(self, kind, title, inner, steps=1, notes='', src='', cls='', group=None, num=True, sec=None,
                 time=None, provenance=''):
        if steps < 1:
            raise ValueError('steps must be >= 1')
        self.kind, self.title, self.inner = kind, title, inner
        self.steps, self.notes, self.src, self.cls = steps, notes, src, cls
        self.group, self.num, self.sec = group, num, sec
        self.time, self.provenance = parse_time(time), provenance


class Deck:
    def __init__(self):
        self.reset()

    def reset(self):
        self.meta = None
        self.slides = []
        self.marks = {}            # mark name -> slide index
        self.pending = []          # mark names waiting for the next slide
        self.extra_css = []
        self.extra_js = []
        self.cur_sec = None        # 0-based index of the current section
        self.backup_at = None      # index of the first backup slide
        self.hub_at = None         # index of the backuphome slide
        self.section_slides = {}   # 0-based section index -> divider slide index


D = Deck()


def _strip(s):
    return re.sub(r'<[^>]+>', '', s)


def meta(title, subtitle='', date='', presenter='', chair=None, sections=(),
         tracker=False, numbering='all', lang='en', reveal='ghost', look='klar', math=None, macros=None, feel='calm',
         dividers='section'):
    """Deck metadata; call once before the first slide. Resets the deck. date is stored for the
    manifest only, like \\date in LaTeX; put it into the subtitle if it should appear.
    chair=None: the chair line in the language of the deck (English, or German with lang='de'); pass a string to override.
    Every look uses the frame of the University of Würzburg PowerPoint master (2026 corporate design): new logo top
    left over a hairline, footer line 'presenter | chair | title', page number in a navy tab, Inclusive Sans UW.
    look='klar' (default): the D3 look: D3 logo top right, section tracker in the header, orange kicker and one-claim
    title, navy question dividers that list the part's slides, sand takeaway bar with an orange rule.
    look='beamer': the same D3 frame with the conventions of the LaTeX theme (no tracker unless tracker=True, then in
    the footer band; dividers without the slide list). look='uni': the university master without D3 branding, for
    teaching (berry text accents, coral seal). lang='de' switches the labels to German.
    reveal='ghost' (default): later steps stand as pale grey ghosts, so nothing is ever removed and nothing moves.
    reveal='hide': later steps are invisible until their step (they keep their place).
    math=None (default): MathJax is embedded when a slide contains $...$, \\(...\\), $$...$$ or \\[...\\]; True / False force it.
    macros: LaTeX macros for the formulas, e.g. {'E': r'\\mathbb{E}', 'norm': r'\\lVert #1 \\rVert'}.
    feel: the motion budget agreed at intake. 'calm' (default): builds on at most about 40 percent of the content slides.
    'rich': builds and arrival motion wherever they report something. 'interactive': rich plus Q&A interactions or a
    live instrument; the build warns when the deck has none.
    dividers='section' (default): each section() is the navy divider with the part number and name. dividers='agenda':
    each section() repeats the agenda on navy with the current section highlighted (its question beneath it, earlier
    sections muted), and agenda() turns navy to match. Suits teaching decks whose audience follows a fixed agenda."""
    if look not in LOOKS:
        raise ValueError(f"look must be one of {LOOKS}")
    if reveal not in ('hide', 'ghost'):
        raise ValueError("reveal must be 'hide' or 'ghost'")
    if numbering not in ('all', 'content'):
        raise ValueError("numbering must be 'all' or 'content'")
    if feel not in FEELS:
        raise ValueError(f"feel must be one of {FEELS}")
    if dividers not in ('section', 'agenda'):
        raise ValueError("dividers must be 'section' or 'agenda'")
    if chair is None:                     # the chair line follows the deck language unless it is given
        chair = DEFAULT_CHAIR_DE if (lang or '').lower().startswith('de') else DEFAULT_CHAIR
    sections = list(sections)
    if len(sections) > 7:
        warnings.warn(f'{len(sections)} sections; agenda and tracker are designed for at most 7')
    D.reset()
    D.meta = dict(title=title, subtitle=subtitle, date=date, presenter=presenter, chair=chair,
                  sections=sections, tracker=bool(tracker), numbering=numbering, lang=lang, reveal=reveal, look=look,
                  math=math, macros=dict(macros or {}), feel=feel, dividers=dividers)
    return D.meta


def _need_meta():
    if D.meta is None:
        raise RuntimeError('call meta(...) before adding slides')


def _add(kind, title, inner, steps=1, notes='', src='', cls='', group=None, num=True, time=None, provenance=''):
    _need_meta()
    in_backup = D.backup_at is not None
    if group is None:
        if in_backup:
            group = 'Backup'
        elif D.cur_sec is not None:
            group = D.meta['sections'][D.cur_sec]
        else:
            group = 'Start'
    s = Slide(kind, title, inner, steps, notes, src, cls, group, num, None if in_backup else D.cur_sec, time, provenance)
    idx = len(D.slides)
    D.slides.append(s)
    for name in D.pending:
        D.marks[name] = idx
    D.pending = []
    return idx


# ── slide functions (twins of the LaTeX macros) ──────────────────────────

def titleslide(cover=None, **kw):
    """Title slide after the master's Deckblatt: title, subtitle, presenter and date. cover: 'band' (white with a navy
    band; the default of the D3 looks, D3 logo next to the university logo), 'navy' (all navy; the default of the uni
    look) or 'photo' (Würzburg skyline, adds about 0.3 MB)."""
    _need_meta()
    m = D.meta
    uni = m['look'] == 'uni'
    cover = cover or ('navy' if uni else 'band')
    inner = chrome.cover_slide(m['title'], m['subtitle'], m['presenter'], m['date'], cover, d3=not uni)
    return _add('title', _strip(m['title']), inner, **kw)


def _links():
    return {i + 1: f'sec-{i + 1}' for i in D.section_slides}


def agenda(**kw):
    _need_meta()

    def inner():
        return chrome.uni_agenda(D.meta['sections'], _links(), D.meta['lang'], dark=D.meta.get('dividers') == 'agenda')
    return _add('agenda', 'Agenda', inner, **kw)


def K(kick, claim, sub=''):
    """Slide title as kicker and claim: K('Method', 'A cutoff rule needs only one number').
    The kicker names the category in one or two words; the claim is a full sentence of at most 15 words."""
    sub = f'<span class="sub">{sub}</span>' if sub else ''
    return f'<span class="kick">{kick}</span>{claim}{sub}'


def section(n, question='', **kw):
    """Section divider n (1-based); also makes n the current section.
    question: the question this part answers, shown under the part name. The klar divider also lists the part's slides."""
    _need_meta()
    secs = D.meta['sections']
    if not 1 <= n <= len(secs):
        raise ValueError(f'section({n}): meta() defines {len(secs)} section(s)')
    if D.backup_at is not None:
        raise ValueError('section() after appendix(): backup slides carry no section')
    D.cur_sec = n - 1
    mark(f'sec-{n}')

    def inner():
        if D.meta.get('dividers') == 'agenda':   # the agenda with this section highlighted
            return chrome.uni_agenda(secs, _links(), D.meta['lang'], current=n, question=question, dark=True)
        part = _part(idx) if D.meta.get('look') == 'klar' else None
        return chrome.divider(n, secs, question, D.meta['lang'], part)
    idx = _add('section', secs[n - 1], inner, **kw)
    D.section_slides[n - 1] = idx
    return idx


def claim(title):
    """The claim of a slide title, without the K() kicker and sub line: for agendas and the search palette."""
    return _strip(re.sub(r'<span class="(kick|sub)">.*?</span>', '', title, flags=re.S)).strip()


def kicker(title):
    """The K() kicker of a title ('' without one): shown nowhere else, still searchable in the / palette."""
    m = re.search(r'<span class="kick">(.*?)</span>', title, re.S)
    return _strip(m.group(1)).strip() if m else ''


def _part(idx):
    """[(slide index, number label, claim)] of the content slides between divider idx and the next divider,
    thank-you slide or appendix (the agenda a klar divider shows)."""
    out = []
    for j in range(idx + 1, len(D.slides)):
        s = D.slides[j]
        if s.kind in ('section', 'thankyou') or (D.backup_at is not None and j >= D.backup_at):
            break
        if s.kind == 'content' and s.title:
            tab = D.labels[j][0] if getattr(D, 'labels', None) else ''
            out.append((j, tab.split('/')[0], claim(s.title)))
    return out


def onecol(title, body, **kw):
    return _add('content', title, f'<div class="body">{body}</div>', **kw)


def twocol(title, left, right, **kw):
    return _add('content', title, f'<div class="col l">{left}</div><div class="col r">{right}</div>', **kw)


def twocoltakeaway(title, left, right, takeaway, **kw):
    inner = (f'<div class="col l short">{left}</div><div class="col r short">{right}</div>'
             f'<div class="fr-take">{components.takeaway(takeaway)}</div>')
    return _add('content', title, inner, **kw)


def statement(text, title='', **kw):
    """One sentence, large, alone on the slide. Mark the one word that carries it with <b>; use it a few times per talk."""
    top = '250px' if title else '230px'
    return _add('content', title, f'<div class="body" style="top:{top}"><div class="stmt">{text}</div></div>', **kw)


def facts(title, items, takeaway='', **kw):
    """Two to four headline numbers side by side. items: (value, label) or (value, label, True) for the one accented number."""
    if not 1 <= len(items) <= 4:
        raise ValueError('facts(): one to four numbers; more than four is a table')
    inner = f'<div class="body">{components.facts(items)}</div>'
    if takeaway:
        inner += f'<div class="fr-take">{components.takeaway(takeaway)}</div>'
    return _add('content', title, inner, **kw)


def slide(title, body, **kw):
    """A content slide with the frame but no body box; position your own elements."""
    return _add('content', title, body, **kw)


def thankyou(text='', contact=None, web='uni-wuerzburg.de', **kw):
    """Closing slide after the master's Abschlussseite: text replaces 'Thank you' / 'Vielen Dank', contact lists the
    lines of the navy contact box (default: presenter and chair), for example
    ['Prof. Dr. A. B.', 'Tel. +49 931 31-0', 'a.b@uni-wuerzburg.de']. web is the box's last line (default
    'uni-wuerzburg.de'); pass a chair URL to replace it or '' to leave it out. The box grows with its lines.
    The D3 looks add the D3 logo."""
    _need_meta()
    m = D.meta
    lines = list(contact) if contact is not None else [m['presenter'], m['chair']]
    inner = chrome.uni_thankyou(text, lines, m['lang'], d3=m['look'] != 'uni', web=web)
    return _add('thankyou', _strip(text) or chrome.uni_words(m['lang'])['thanks'], inner, **kw)


def references(items, title='', **kw):
    """Reference list (Quellenangaben): items are formatted strings, set small in two columns. title defaults to
    'References' ('Quellenangaben' with lang='de'). Exempt from the busy-slide warnings."""
    _need_meta()
    title = title or chrome.uni_words(D.meta['lang'])['refs']
    rows = ''.join(f'<li>{it}</li>' for it in items)
    return _add('content', title, f'<div class="body"><ul class="refs">{rows}</ul></div>', **kw)


def appendix():
    """Everything after this call is backup."""
    _need_meta()
    if D.backup_at is not None:
        raise ValueError('appendix() called twice')
    D.backup_at = len(D.slides)
    D.cur_sec = None


def backuphome(title='Backup', **kw):
    """Hub slide listing every later backup slide by group; the H key jumps here."""
    if D.backup_at is None:
        raise ValueError('backuphome() needs appendix() first')
    mark('bhome')

    def inner():
        groups = {}
        for i in range(D.hub_at + 1, len(D.slides)):
            groups.setdefault(D.slides[i].group, []).append(i)
        cols = []
        for g, idxs in groups.items():
            rows = ''.join(f'<div class="hi" data-jump="{i}"><span class="hn">B{i - D.backup_at}</span>'
                           f'<span>{claim(D.slides[i].title)}</span></div>' for i in idxs)
            cols.append(f'<div><h4>{g}</h4>{rows}</div>')
        return f'<div class="body"><div class="hub">{"".join(cols)}</div></div>'
    idx = _add('backuphome', title, inner, **kw)
    D.hub_at = idx
    return idx


# ── marks, links, css ────────────────────────────────────────────────────

def mark(name):
    """Name the next slide so jump()/link()/crumb() can target it."""
    if not re.fullmatch(r'[\w-]+', name):
        raise ValueError(f'mark name {name!r}: use letters, digits, _ and -')
    if name in D.marks or name in D.pending:
        raise ValueError(f'duplicate mark {name!r}')
    D.pending.append(name)


def jump(name):
    return f'data-jump="@@{name}@@"'


def link(name, text):
    return f'<span class="jl" {jump(name)}>{text}</span>'


def css(text):
    """Append a stylesheet fragment; scope it with a class you also pass as cls=."""
    D.extra_css.append(text)


def js(text):
    """Append deck-local JavaScript, run after the engine and the kit (live modules: D3Deck.live(...))."""
    D.extra_js.append(text)


# ── numbering ────────────────────────────────────────────────────────────

def page_labels(slides, mode, backup_at):
    """-> [(page tab label, shell foot label)] per slide. See spec 8.3."""
    main = slides[:backup_at] if backup_at is not None else slides
    backup = slides[backup_at:] if backup_at is not None else []
    labels = []
    if mode == 'all':
        total = sum(1 for s in slides if s.num)
        n = 0
        for i, s in enumerate(slides):
            if s.num:
                n += 1
            tab = f'{n}/{total}' if (s.num and s.kind in NUMBERED_KINDS) else ''
            if backup_at is not None and i >= backup_at:
                foot = (f'backup {i - backup_at + 1} of {len(backup)}' if s.num
                        else f'backup &mdash; of {len(backup)}')
            else:
                foot = f'{n} / {total}' if s.num else f'&mdash; / {total}'
            labels.append((tab, foot))
        return labels

    def part(part_slides, is_backup):
        total = sum(1 for s in part_slides if s.num and s.kind not in STRUCTURAL)
        n = 0
        for s in part_slides:
            counted = s.num and s.kind not in STRUCTURAL
            if counted:
                n += 1
            tab = f'{n}/{total}' if counted else ''
            if is_backup:
                foot = f'backup {n} of {total}' if counted else f'backup &mdash; of {total}'
            else:
                foot = f'{n} / {total}' if counted else f'&mdash; / {total}'
            labels.append((tab, foot))
    part(main, False)
    part(backup, True)
    return labels


# ── fonts ────────────────────────────────────────────────────────────────

def fonts_css(font_dir=None, look='klar'):
    """@font-face rules for every look: Inclusive Sans UW (5 faces) and the D3 Symbols fallback (Greek, math)."""
    font_dir = font_dir or paths.asset_dir('fonts')
    family, faces = 'Inclusive Sans UW', FACES
    out = []
    for f, w in SYMBOL_FACES:
        p = os.path.join(font_dir, f)
        if not os.path.exists(p):
            raise FileNotFoundError(f'{p} missing; run init.py to copy the fonts into d3deck/fonts/')
        with open(p, 'rb') as fh:
            b = base64.b64encode(fh.read()).decode()
        out.append(f"@font-face{{font-family:'D3 Symbols';font-weight:{w};font-style:normal;font-display:block;"
                   f"unicode-range:{SYMBOL_RANGE};src:url(data:font/ttf;base64,{b}) format('truetype')}}")
    for f, w, s in faces:
        p = os.path.join(font_dir, f)
        if not os.path.exists(p):
            raise FileNotFoundError(f'{p} missing; run init.py to copy the fonts into d3deck/fonts/')
        with open(p, 'rb') as fh:
            b = base64.b64encode(fh.read()).decode()
        out.append(f"@font-face{{font-family:'{family}';font-weight:{w};font-style:{s};font-display:block;"
                   f"src:url(data:font/ttf;base64,{b}) format('truetype')}}")
    return '\n'.join(out)


# ── math ─────────────────────────────────────────────────────────────────
# MathJax 3 tex-svg-full: one script, glyphs as SVG paths, so the deck stays a single offline file. It is embedded
# only when a slide holds math (about 2.2 MB). A lone '$' (a price, a shell prompt) is not math; two of them on one
# slide can pair up: write the literal one as <span class="nomath">$</span>. fontCache 'none' keeps the SVG free of ids,
# because the presenter view clones slides and strips ids.

MATH = re.compile(r'\$\$.+?\$\$|\\\[.+?\\\]|\\\(.+?\\\)|(?<![\\$\w])\$(?![\s$])[^$\n]{1,400}?(?<![\s\\])\$(?![\d\w])', re.S)
NO_MATH = re.compile(r'<(pre|code|script|style)\b.*?</\1>|<[^>]+>', re.S | re.I)
MATH_BOOT = '''window.D3_MATH_READY=false;
window.MathJax={tex:{inlineMath:[['$','$'],['\\\\(','\\\\)']],displayMath:[['$$','$$'],['\\\\[','\\\\]']],macros:__MACROS__,
  packages:{'[-]':['noundefined']}},   /* an unknown command fails its formula, so shoot.py can name it */
 svg:{fontCache:'none'},options:{ignoreHtmlClass:'nomath'},
 startup:{typeset:false,ready:function(){MathJax.startup.defaultReady();
  /* hidden slides are display:none and cannot be measured: lay all of them out (invisibly) while typesetting */
  document.body.classList.add('mjx-measure');
  try{MathJax.typeset()}catch(e){console.error('d3deck math: '+e.message)}
  document.body.classList.remove('mjx-measure');window.D3_MATH_READY=true;}}};'''
MATH_CSS = ('body.mjx-measure .sl{display:block!important;visibility:hidden}'
            'mjx-container[display="true"]{margin:.5em 0!important}')


def has_math(text):
    return bool(MATH.search(NO_MATH.sub(' ', text)))


def mathjax_macros(macros):
    """{'E': r'\\mathbb{E}', r'\\norm': r'\\lVert #1 \\rVert'} -> MathJax's macro table ([body, n] when the body uses #1..#n)."""
    out = {}
    for k, v in macros.items():
        name = k.lstrip('\\')
        if not re.fullmatch(r'[A-Za-z]+', name):
            raise ValueError(f'macro name {k!r}: letters only')
        if isinstance(v, (list, tuple)):
            out[name] = list(v)
            continue
        n = max([int(d) for d in re.findall(r'(?<!#)#(\d)', v)] or [0])
        out[name] = [v, n] if n else v
    return out


def math_head(body):
    """(css, script tags) for MathJax, or ('', '') for a deck without math."""
    want = D.meta.get('math')
    if want is False or (want is None and not has_math(body)):
        return '', ''
    p = os.path.join(paths.PKG, 'mathjax', 'tex-svg-full.js')
    if not os.path.exists(p):
        raise FileNotFoundError(f'{p} missing; refresh d3deck/ from the skill (init.py) to get MathJax')
    with open(p, encoding='utf-8') as fh:
        js = fh.read().replace('</script', '<\\/script')
    boot = MATH_BOOT.replace('__MACROS__', json.dumps(mathjax_macros(D.meta.get('macros', {}))).replace('</', '<\\/'))
    return MATH_CSS, f'<script>{boot}</script>\n<script>{js}</script>\n'


# ── rendering ────────────────────────────────────────────────────────────

# the visual components a slide can centre on; more than two on one slide is clutter
KINDS = (('figure', r'<img|class="fig'), ('stat cards', r'class="(stat|bignum)'), ('chevrons', r'class="chev'),
         ('timeline', r'class="tl\b|class="tl"|class="k-ms'), ('code box', r'<pre'), ('table', r'<table'),
         ('model figure', r'class="k-model'), ('bar chart', r'class="k-bars'), ('gauge', r'class="k-gauge'),
         ('derivation', r'class="k-proof'), ('comparison', r'class="k-vs'), ('selector', r'class="k-select'),
         ('interface mock', r'class="k-chat'), ('unit chart', r'class="k-units'), ('instrument', r'class="k-(lab|ctl)'))
# lighter objects: a slide built from these is designed, although they do not count as a visual kind
OBJECTS = r'class="(k-tile|facts|k-brace|k-bub|k-effect)|<svg(?! class="ico)'


def _calm(i, s, inner):
    """Warn about what makes a slide look busy. One idea, one visual, few builds."""
    name = f'slide {i + 1} ({_strip(s.title)[:40]!r})'
    if 'class="refs"' in inner:
        return
    text = _strip(MATH.sub(' formula ', re.sub(r'<(pre|svg|style)\b.*?</\1>', ' ', inner, flags=re.S)))   # a formula reads as one word, not as its TeX tokens
    words, bullets = len(text.split()), len(re.findall(r'<li[\s>]', inner))   # not <line> in an svg
    kinds = [k for k, pat in KINDS if re.search(pat, inner)]
    if s.steps > 4:
        warnings.warn(f'{name}: {s.steps} steps. More than 4 builds on one slide reads as fidgeting; split the slide or reveal clusters')
    if s.steps > 1 and bullets and s.steps >= bullets >= 3:
        warnings.warn(f'{name}: one step per bullet. Reveal a cluster, a column or a region, or show the list at once')
    if words > 75:
        warnings.warn(f'{name}: {words} words in the body. Over about 60 the audience reads instead of listening; cut, or move detail to the backup')
    if bullets > 6:
        warnings.warn(f'{name}: {bullets} bullets; keep to 3 to 5, or split the slide')
    if len(kinds) > 2:
        warnings.warn(f'{name}: {", ".join(kinds)} on one slide. One visual idea per slide; give each its own slide')
    if not kinds and not re.search(OBJECTS, inner) and 'class="stmt' not in inner:
        warnings.warn(f'{name} is text only. Give it a designed object that carries the claim (html-components.md: '
                      f'"The draft says ... build instead"); keep the sentences for the notes')


def render_slides():
    """-> (section html list, manifest list, jump tab html, hub index or -1)."""
    m = D.meta
    labels = page_labels(D.slides, m['numbering'], D.backup_at)
    D.labels = labels          # dividers list their part's slides with these numbers
    secs, manifest = [], []
    for i, s in enumerate(D.slides):
        tab, foot = labels[i]
        inner = s.inner() if callable(s.inner) else s.inner
        if 'display:none' in inner.replace(' ', ''):
            warnings.warn(f'slide {i + 1} ({_strip(s.title)[:40]!r}) uses display:none; ghost it with data-s instead')
        if s.kind == 'content' and not (D.backup_at is not None and i >= D.backup_at):
            _calm(i, s, inner)
        dots = ('<div class="stepdots">' + '<i></i>' * s.steps + '</div>') if s.steps > 1 else ''
        in_backup = D.backup_at is not None and i >= D.backup_at
        look = m.get('look', 'klar')
        if s.kind in ('title', 'section') or (s.kind == 'agenda' and m.get('dividers') == 'agenda'):
            body = inner
        elif s.kind == 'thankyou':
            body = chrome.uni_logo() + inner
        else:
            trk = ''
            on_track = s.kind == 'content' and not in_backup and s.sec is not None and m['sections']
            if on_track and (look == 'klar' or m['tracker']):      # klar always shows it, the others on request
                trk = chrome.tracker(m['sections'], s.sec)
            foot_text = ' | '.join(x for x in (m['presenter'], m['chair'], _strip(m['title'])) if x)
            if in_backup:
                foot_text = 'Backup | ' + foot_text
            if trk and look == 'beamer':                            # beamer: the tracker takes the footer band
                foot_text = ''
            title = s.title if s.kind in ('content', 'backuphome') else ''
            body = chrome.frame(title, inner, tab.split('/')[0], foot_text, trk, dots, s.provenance, d3=look != 'uni')
        cls = f'sl k-{s.kind}' + (f' {s.cls}' if s.cls else '')
        secs.append(f'<section class="{cls}" data-steps="{s.steps}" data-i="{i}">{body}</section>')
        manifest.append(dict(i=i, k=s.kind, t=claim(s.title) if s.kind == 'content' else _strip(s.title), kk=kicker(s.title), g=s.group, s=s.src, n=s.notes,
                             st=s.steps, f=foot, l=tab, sec=s.sec, tm=s.time))
    tabs = ''.join(f'<button class="jt" data-go="{D.section_slides[k]}">{m["sections"][k]}</button>'
                   for k in sorted(D.section_slides))
    hub = -1
    if D.backup_at is not None:
        hub = D.hub_at if D.hub_at is not None else D.backup_at
        tabs += f'<button class="jt" data-go="{hub}">Backup</button>'
    return secs, manifest, tabs, hub


def resolve_marks(text):
    def rep(mo):
        name = mo.group(1)
        if name not in D.marks:
            hint = ' (crumb() and link("bhome") need backuphome())' if name == 'bhome' else ''
            raise ValueError(f'unresolved jump mark {name!r}{hint}')
        return str(D.marks[name])
    return re.sub(r'@@([\w-]+)@@', rep, text)


HINTS = ('<kbd>&rarr;</kbd> step &nbsp;<kbd>&darr;</kbd> slide &nbsp;<kbd>F</kbd> present &nbsp;<kbd>O</kbd> overview &nbsp;'
         '<kbd>/</kbd> search &nbsp;<kbd>N</kbd> notes &nbsp;<kbd>?</kbd> keys &nbsp;&nbsp;')


def build(name, out=None, embed_fonts=True, notes=True):
    """Write dist/<name>.html (or out) and return its path. notes=False strips speaker notes from the file."""
    _need_meta()
    if not D.slides:
        raise ValueError('no slides')
    if D.pending:
        raise ValueError(f'mark() without a following slide: {D.pending}')
    m = D.meta
    secs, manifest, tabs, hub = render_slides()
    if not notes:
        for m_ in manifest:
            m_['n'] = ''
    body = resolve_marks(''.join(secs))
    meta_json = json.dumps(manifest, ensure_ascii=False).replace('<', '\\u003c')
    fonts = fonts_css(look=m.get('look', 'klar')) if embed_fonts else ''
    extra = '\n'.join(D.extra_css)
    extra = chrome.assets_css(m.get('look', 'klar'), photo='class="uw-photo"' in body) + extra
    math_css, math_js = math_head(body)
    doc = f'''<!doctype html><html lang="{m['lang']}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_html.escape(_strip(m['title']))}</title>
<style>{fonts}</style>
<style>{engine.CSS}</style>
<style>{chrome.CSS}</style>
<style>{components.CSS}</style>
<style>{nav.CSS}</style>
<style>{presenter.CSS}</style>
<style>{kit.CSS}</style>
<style>{math_css}</style>
<style>{extra}</style>
</head><body class="{'reveal-ghost' if m.get('reveal') == 'ghost' else 'reveal-hide'} look-{m.get('look', 'klar')}">
<div id="bar"></div>
<button id="play" title="Present fullscreen (F)">&#9654; Present</button>
<div id="pexit"><kbd>Esc</kbd> exit &nbsp; <kbd>&rarr;</kbd> step &nbsp; <kbd>&darr;</kbd> slide</div>
<div id="top"><span class="lb">Jump</span>{tabs}</div>
<div id="stage">{body}</div>
<div id="foot"><span id="fl"></span><span>{HINTS}<b id="fr"></b></span></div>
{math_js}<script>{engine.JS.replace('__META__', meta_json)}</script>
<script>{nav.JS.replace('__HUB__', str(hub))}</script>
<script>{presenter.JS}</script>
<script>{kit.JS}</script>
{''.join(f'<script>{x}</script>' for x in D.extra_js)}
</body></html>'''
    if out is None:
        out = os.path.join(paths.talk_dir(), 'dist', f'{name}.html')
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write(doc)
    total_steps = sum(s.steps for s in D.slides)
    content = [x for x in D.slides if x.kind == 'content']
    built = [x for x in content if x.steps > 1]
    if m.get('feel', 'calm') == 'calm' and len(content) >= 6 and len(built) > 0.4 * len(content):
        warnings.warn(f'{len(built)} of {len(content)} content slides use step builds. Builds are for the few slides whose argument needs sequencing; a deck where most slides build feels restless (or agree on meta(feel="rich") with the presenter)')
    if m.get('feel') == 'interactive' and content and not any(INTERACTIVE.search(x.inner or '') for x in content):
        warnings.warn('feel="interactive" was agreed, but no content slide has an interaction: add hover-lit relations '
                      '(k=), a click-for-detail badge, a cite(), a preset chip or a live instrument (html-components.md), '
                      'or agree on meta(feel="rich") with the presenter')
    print(f'{len(D.slides)} slides · {total_steps} steps · {len(doc) / 1e6:.2f} MB' + (' (MathJax embedded)' if math_js else '') + f' → {out}')
    return out
