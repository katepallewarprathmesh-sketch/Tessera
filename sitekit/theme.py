"""One design language for the public pages.

The look is borrowed from how a hardware company with something real actually writes a web
page: almost nothing on it. A warm near-black ground, a display serif for the few sentences
that matter, a single amber accent, hairline rules instead of boxes, and a small uppercase
navigation that says what each route is. The density lives one click in, on the pages that
measure things; the front of the site is four sentences and a route list.

Two rules keep this honest while the pages keep growing:

  * the theme is a separate stylesheet appended after each page's own rules, so a page's
    bespoke components (the inference demo, the diagrams, the tables) keep working and only
    the type, colour and rhythm move. A page that needs an exception declares it, in the
    page, rather than forking the theme;
  * the theme carries a version, and every page carries the marker. A page that was not
    restyled when the theme moved fails the site check instead of drifting quietly.

    python3 tools/restyle_site.py      # write the theme into every page
"""

from __future__ import annotations

VERSION = "v3"

MARK = f"<!-- theme:{VERSION} -->"

# The routes, in the order they are offered. One name per page, lowercase mono, the way a
# company site reads when the pages are the product rather than the marketing.
ROUTES = (
    ("index.html", "demo"),
    ("design.html", "hardware"),
    ("silicon.html", "silicon"),
    ("genesis.html", "genesis"),
    ("writing.html", "writing"),
)

# Warm near-black instead of cool blue-black: the accents below (amber, cyan, green, violet)
# are semantic -- they mean activation, weight, accumulator, output -- so the ground moves
# rather than the meaning.
TOKENS = """
  :root{
    --bg:#100a07; --panel:#160e09; --panel2:#1b120c;
    --line:rgba(246,241,232,.14); --line2:rgba(246,241,232,.08);
    --ink:#f7f2e9; --dim:#b6a89a; --dim2:#82756a;
    --acc:#e39443; --gold:#d97706; --conv:#93b9ea; --w:#5cc9e8; --a:#e39443;
    --out:#bda6f2; --ok:#93d9a8; --bad:#e57366;
    --serif:"Iowan Old Style","Palatino Linotype",Palatino,"Book Antiqua",Georgia,serif;
    --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
    --sans:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  }
"""

COMMON = """
  /* ---------------------------------------------------------------- theme %(v)s
     Ground, type and rhythm. Every page's own components keep their rules; this sits after
     them and only moves the colour, the display face and the space between things. */
  body{
    background:
      radial-gradient(1200px 660px at 10%% -16%%, #21140b 0%%, transparent 62%%),
      radial-gradient(1000px 560px at 98%% -8%%, #20130a 0%%, transparent 58%%),
      var(--bg);
    color:var(--ink);
    font-family:var(--sans);
    padding:0 20px 0;
  }
  .wrap{max-width:1120px;margin:0 auto}

  /* navigation: small uppercase mono, no pills, one accent for the page you are on */
  .pageNav{
    display:flex;gap:26px;align-items:baseline;flex-wrap:wrap;
    font-family:var(--mono);font-size:11px;letter-spacing:.14em;text-transform:uppercase;
    padding:20px 0 16px;margin:0;border-bottom:1px solid var(--line);background:none;
  }
  .pageNav .mark2{
    font-family:var(--mono);font-size:11px;letter-spacing:.26em;text-transform:uppercase;
    color:var(--ink);margin:0 12px 0 0;padding:0;
  }
  .pageNav a, .pageNav a:hover{
    border:0;background:none;border-radius:0;padding:0;margin:0;
    font-size:11px;letter-spacing:.14em;color:var(--dim2);text-decoration:none;
    transition:color .15s;
  }
  .pageNav a:hover{color:var(--ink)}
  .pageNav a[aria-current]{color:var(--acc)}
  .pageNav .tail{margin-left:auto;color:var(--dim2);letter-spacing:.14em}

  /* the one accent, on the small label above a heading */
  .kicker{
    font-family:var(--mono);font-size:11px;letter-spacing:.2em;text-transform:uppercase;
    color:var(--acc);margin:0 0 20px;
  }

  /* rules instead of boxes, and a lot more air between sections */
  section{padding:64px 0;border-bottom:1px solid var(--line2)}
  section:last-of-type{border-bottom:0}
  .card{
    background:transparent;border:1px solid var(--line);border-radius:2px;
    padding:22px 22px 20px;
  }
  .card .n{color:var(--acc);letter-spacing:.16em}
  table{margin-top:20px}
  th{color:var(--dim2);letter-spacing:.14em}
  th,td{border-bottom:1px solid var(--line2)}
  pre{background:#0b0705;border:1px solid var(--line);border-radius:2px}
  /* nothing on a document page is a floating panel: hairlines, one step, no gradients */
  .step,.pipe .step,.grid .card,.panel,.box,.stat,.kpi,.metric{
    background:transparent;border:1px solid var(--line);border-radius:2px;box-shadow:none;
  }
  /* a section heading is a small gold label and a line, whatever the page called it */
  h2.sec{display:block;align-items:initial;gap:0;font-family:var(--serif);font-weight:500;
    text-transform:uppercase;font-size:clamp(21px,2.7vw,32px);line-height:1.04;
    letter-spacing:0;margin:0 0 24px;max-width:38ch;color:var(--ink)}
  h2.sec span{display:block;font-family:var(--mono);font-size:11px;letter-spacing:.2em;
    text-transform:uppercase;color:var(--acc);margin:0 0 12px;line-height:1.4;
    background:none;border:0;border-radius:0;padding:0}
  .lede + .lede{margin-top:16px}
  .step .t,.step .sn,.step .sv{background:none}
  .step .t,.step .sn{color:var(--acc)}
  /* a wide table on a phone scrolls inside its own box rather than pushing the page */
  .tblwrap{overflow-x:auto;-webkit-overflow-scrolling:touch}

  /* ---------------------------------------------------------------- interaction
     Three rules, and they exist because the site broke each of them once.

     * a thing that is clickable says so with a pointer, never with a question mark. A `help`
       cursor on the architecture diagram read as "unknown" on a page whose whole job is to
       look known, and it made seven blocks look like footnotes instead of controls.
     * every interactive thing takes a visible focus ring, because a page that can only be
       read with a mouse is a page half the readers cannot use.
     * hover and focus move one step, in 140 ms, and stop moving entirely when the reader has
       asked for less motion. */
  a,button,summary,[tabindex]{
    transition:color .14s ease,background-color .14s ease,border-color .14s ease,
               opacity .14s ease,box-shadow .14s ease;
  }
  a:focus-visible,button:focus-visible,summary:focus-visible,[tabindex]:focus-visible{
    outline:2px solid var(--acc);outline-offset:3px;border-radius:2px;
  }
  /* an svg group cannot show an outline, so it shows the ring on its own shapes instead */
  svg [tabindex]{cursor:pointer}
  svg [tabindex]:focus-visible{outline:none}
  svg [tabindex]:focus-visible rect,svg [tabindex]:focus-visible .blk{
    stroke:var(--acc);stroke-width:1.6;
  }
  svg [tabindex]:hover rect{filter:brightness(1.16)}
  .entry:hover .t,.home a:hover .h{color:var(--acc)}
  @media (prefers-reduced-motion:reduce){
    a,button,summary,[tabindex]{transition:none}
    *{animation-duration:.001ms!important;animation-iteration-count:1!important}
  }
  @media (max-width:600px){
    table{font-size:11.5px}
    th,td{padding:7px 6px}
    th{letter-spacing:.06em}
    h1{font-size:clamp(27px,8.4vw,40px)}
  }
  footer{border-top:1px solid var(--line2);margin-top:8px;padding:26px 0 40px;
    color:var(--dim2);font-size:12px;line-height:1.8;letter-spacing:.02em}
  footer a{color:var(--dim);text-decoration:none}
  footer a:hover{color:var(--acc)}
""" % {"v": VERSION}

# A document page gets the display treatment: the section heading is the small gold label
# plus a large serif line, which is the whole visual signature. A dashboard page keeps its
# compact headings, because a dense panel is not a brochure.
DOC = """
  header.hero{padding:72px 0 56px;border-bottom:1px solid var(--line2)}
  h1{
    font-family:var(--serif);font-weight:500;text-transform:uppercase;
    font-size:clamp(32px,5.1vw,64px);line-height:.98;letter-spacing:-.01em;
    margin:0 0 24px;max-width:32ch;color:var(--ink);text-wrap:balance;
  }
  h1 em{font-style:normal;color:var(--ink)}
  .lede{
    font-family:var(--sans);font-size:19px;line-height:1.45;color:#e0d7c9;
    max-width:68ch;margin:0;
  }
  .lede b{color:#fff;font-weight:600}
  h2{
    display:block;font-family:var(--serif);font-weight:500;text-transform:uppercase;
    font-size:clamp(21px,2.7vw,32px);line-height:1.04;letter-spacing:0;
    color:var(--ink);margin:0 0 24px;max-width:38ch;
  }
  h2 span{
    display:block;font-family:var(--mono);font-size:11px;letter-spacing:.2em;
    text-transform:uppercase;color:var(--acc);margin:0 0 12px;line-height:1.4;
  }
  .card h3{font-size:15px;font-weight:600;letter-spacing:-.005em}
  .card p{font-size:13.5px;line-height:1.65;color:var(--dim)}
  .note{font-size:13px;color:var(--dim);line-height:1.75;margin-top:18px;max-width:80ch}
  ul.plain{font-size:14px;line-height:1.8;color:var(--dim)}
"""

# the demo page is a dashboard: same ground and nav, its own compact headings
APP = """
  header{padding-top:8px}
  h1{font-family:var(--serif);font-weight:500;text-transform:uppercase;
     font-size:clamp(24px,3.1vw,38px);line-height:.98;letter-spacing:-.01em;color:var(--ink)}
  h1 em{font-style:normal;color:var(--acc)}
  h2{font-family:var(--mono);font-size:11px;letter-spacing:.2em;color:var(--dim2)}
  h2 span{color:var(--acc)}
  .headline p{color:var(--dim);font-size:13.5px}
  .status{background:transparent;border:1px solid var(--line);color:var(--dim)}
  /* chrome, not data: the controls take the same hairline as the documents. The diagrams
     keep their hues, because there the colour is the meaning. */
  button,.btn{
    background:transparent;border:1px solid var(--line);border-radius:2px;color:var(--ink);
  }
  button:hover{background:rgba(246,241,232,.05);border-color:rgba(246,241,232,.3)}
  button.primary{background:rgba(227,148,67,.12);border-color:rgba(227,148,67,.5);color:#ffe9cf}
  button.primary:hover{background:rgba(227,148,67,.2)}
  .seg{background:transparent;border:1px solid var(--line);border-radius:2px}
  .seg button{border-radius:0;border:0}
  .seg button.on{background:rgba(227,148,67,.16);color:var(--ink)}
  .card{border-radius:2px}
  .brandName{letter-spacing:.22em}
"""

# the writing index: a dated list, the way a company lists what it has published
WRITING = """
  .entries{margin:34px 0 0;border-top:1px solid var(--line2)}
  .entry{
    display:grid;grid-template-columns:132px minmax(0,1fr) 150px;gap:26px;align-items:baseline;
    padding:26px 0;border-bottom:1px solid var(--line2);text-decoration:none;color:inherit;
  }
  .entry:hover .t{color:var(--acc)}
  .entry .d{font-family:var(--mono);font-size:11px;letter-spacing:.12em;text-transform:uppercase;
    color:var(--dim2)}
  .entry .t{font-family:var(--serif);font-size:clamp(19px,2.3vw,27px);line-height:1.1;
    letter-spacing:-.005em;color:var(--ink);transition:color .15s}
  .entry .s{font-size:13px;line-height:1.6;color:var(--dim);margin-top:8px;max-width:66ch}
  .entry .k{font-family:var(--mono);font-size:11px;letter-spacing:.12em;text-transform:uppercase;
    color:var(--dim2);text-align:right}
  @media (max-width:760px){.entry{grid-template-columns:1fr;gap:8px}.entry .k{text-align:left}}
  .home{display:grid;gap:0;margin-top:36px}
  .home a{display:grid;grid-template-columns:180px minmax(0,1fr);gap:26px;padding:22px 0;
    border-bottom:1px solid var(--line2);text-decoration:none;color:inherit;align-items:baseline}
  .home a:hover .h{color:var(--acc)}
  .home .h{font-family:var(--serif);font-size:22px;text-transform:uppercase;letter-spacing:.02em}
  .home p{margin:0;font-size:13.5px;color:var(--dim);line-height:1.6}
"""


def nav_html(current: str, tail: str = "") -> str:
    """The header block for one page: the mark, the routes, and the page you are on."""
    links = []
    for href, label in ROUTES:
        cur = ' aria-current="page"' if href == current else ""
        links.append(f'    <a href="{href}"{cur}>{label}</a>')
    tail_html = f'\n    <span class="tail">{tail}</span>' if tail else ""
    return '  <div class="pageNav">\n    <span class="mark2">Tessera</span>\n' + \
        "\n".join(links) + tail_html + "\n  </div>"


def style_tag(kind: str) -> str:
    """The stylesheet for a page: common ground first, then the page's own genre."""
    # every genre is the document stack plus its own additions: a page does not get to skip
    # the display type just because it is a list
    extra = {"doc": DOC, "app": APP, "writing": DOC + WRITING}.get(kind, DOC)
    return (f'{MARK}\n<style id="theme">' + TOKENS + COMMON + extra + "</style>")


def apply(html: str, page: str, kind: str, tail: str = "") -> str:
    """Put the theme and the navigation into one page's source."""
    import re

    # drop a previous theme, so restyling twice is idempotent
    html = re.sub(r"<!-- theme:v\d+ -->\s*<style id=\"theme\">.*?</style>\s*", "", html,
                  flags=re.S)
    block = style_tag(kind)
    if "</head>" not in html:
        raise SystemExit(f"{page}: no </head> to put the theme before")
    html = html.replace("</head>", block + "\n</head>", 1)

    nav = nav_html(page, tail)
    html, n = re.subn(r'<div class="pageNav">.*?</div>', nav, html, count=1, flags=re.S)
    if n == 0:
        # a page written after the theme existed has no navigation to replace: put one at the
        # top of the body, where every other page keeps it
        html = html.replace('<div class="wrap">', '<div class="wrap">\n\n' + nav, 1)
        if nav not in html:
            raise SystemExit(f"{page}: no place to put the navigation")

    if MARK not in html:
        raise SystemExit(f"{page}: theme marker missing after rewrite")
    return html
