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

VERSION = "v4"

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
# The neighbour's type system, rebuilt with fonts that can be shipped. Theirs is Rephlex for
# display, Suisse for text and Suisse Mono for labels: three licensed faces, none of which can be
# redistributed. The structure is the same and the faces are open: Inter for text and display,
# because it is the same kind of neutral grotesque and it holds tight tracking at display sizes,
# and the system monospace for labels, because a label only has to be evenly spaced. The fonts are
# subset to the characters these pages use and served from media/fonts, never from a third party:
# a page that fetches a font from somebody else's server is a page that reports its readers.
FACE = """
  /* One variable file, 34 KB, weights 100 to 900, subset to the glyphs these pages set.
     The four static cuts it replaces cost 124 KB and four round trips for the same four
     weights; this is one request that also has the weights in between, which is what the
     display sizes want. Served from media/fonts, never from anybody else's server. */
  @font-face{font-family:"Inter";font-style:normal;font-weight:100 900;font-display:swap;
    src:url("media/fonts/inter-var.woff2") format("woff2")}
  /* The display face the neighbour sets their headlines in is a high contrast serif, in
     uppercase, tracked at -0.04em and led at 0.9. Theirs is licensed, so this is Instrument
     Serif: open, 13 KB subset, and the same temperament at 60 to 96 px. */
  @font-face{font-family:"Instrument Serif";font-style:normal;font-weight:400;font-display:swap;
    src:url("media/fonts/instrument-serif.woff2") format("woff2")}
  /* Metric-matched fallbacks. Until the two files above land, text is laid out in a system
     face and reflowed when the real one arrives -- at 414 px that moved everything below the
     headline by 41 px after paint. These faces carry Inter's advance widths (574 against
     Arial's 524 for the same string, so 109.5%) and Instrument Serif's (698 against Times's
     840 at 40 px, so 83%), so the fallback occupies the same box and the headline breaks on
     the same words -- measured, not guessed: at 73% it wrapped to four lines and the page
     still moved. */
  @font-face{font-family:"Inter fallback";src:local("Arial"),local("Helvetica Neue"),local("Helvetica");
    size-adjust:109.5%;ascent-override:100%;descent-override:25%;line-gap-override:0%}
  @font-face{font-family:"Serif fallback";src:local("Times New Roman"),local("Liberation Serif"),local("Georgia");
    size-adjust:83%;ascent-override:99%;descent-override:31%;line-gap-override:0%}
"""

TOKENS = """
  :root{
    --bg:#100a07; --panel:#160e09; --panel2:#1b120c; --void:#080504;
    --gutter:60px; --maxw:1320px;
    --line:rgba(246,241,232,.14); --line2:rgba(246,241,232,.08);
    --ink:#f7f2e9; --dim:#b6a89a; --dim2:#8d8074;
    --acc:#e39443; --gold:#d97706; --conv:#93b9ea; --w:#5cc9e8; --a:#e39443;
    --out:#bda6f2; --ok:#93d9a8; --bad:#e57366;
    --serif:"Instrument Serif","Serif fallback","Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
    --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
    --sans:"Inter","Inter fallback","Helvetica Neue",Helvetica,Arial,system-ui,-apple-system,sans-serif;
    --display:"Inter","Helvetica Neue",Helvetica,Arial,system-ui,sans-serif;
    --track-tight:-.022em; --track-label:.16em;
    --track-display:-.04em; --track-statement:-.045em; --track-mono:-.02em;
  }
"""

COMMON = """
  /* ---------------------------------------------------------------- theme %(v)s
     Ground, type and rhythm. Every page's own components keep their rules; this sits after
     them and only moves the colour, the display face and the space between things. */
  body{
    background:
      radial-gradient(1400px 760px at 8%% -18%%, #241509 0%%, transparent 62%%),
      radial-gradient(1200px 640px at 99%% -10%%, #231309 0%%, transparent 58%%),
      var(--bg);
    color:var(--ink);
    font-family:var(--sans);
    font-size:17.5px;
    padding:0 var(--gutter);
  }
  .wrap{max-width:var(--maxw);margin:0 auto}
  /* a phone reads a lede at 1.14 the way it reads a caption: the reference's 20/21 is a
     three-line lede in a wide column, which is not the same object as eleven lines at 390 px */
  @media (max-width:1280px){:root{--gutter:32px}}
  @media (max-width:760px){:root{--gutter:22px}}

  /* Figures are read against each other on every page here -- cycles against cycles, MHz
     against MHz -- so they are set in tabular figures. Proportional digits make a column of
     numbers look hand-set: this is the cheapest premium detail on the site and the one a
     reader feels without being able to name. */
  body{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1,"ss01" 1}
  b,strong,table,.m,.mono,.stat,.num,.sn,.sv,.badge{font-variant-numeric:tabular-nums}

  /* inline links: one accent, a hairline underline that sits close to the baseline, and a
     hover that thickens the rule instead of changing the colour twice */
  a{text-underline-offset:2.5px;text-decoration-thickness:1px}
  a:hover{text-underline-offset:2.5px;text-decoration-thickness:1px}
  ::selection{background:rgba(227,148,67,.28);color:var(--ink)}

  /* Small text is where this site keeps its evidence -- the note under a table, the caption
     under a drawing, the basis line under a number. At 12 to 13 px it needs a reading leading:
     1.45 is a caption, 1.68 is a paragraph, and these are paragraphs. */
  .m,.sub,.note,.s,figcaption,.basis,footer{line-height:1.68}
  /* and a paragraph that runs wider than about 68 characters stops being read: the measure is
     capped rather than left to the container, which is a detail nobody names and everybody feels */
  .sub,.m,p{max-width:68ch}

  /* navigation: small uppercase mono, no pills, one accent for the page you are on */
  .pageNav{
    /* its own layer, above the hero band: the band is a canvas with a negative inset and an
       isolated header, so without this it paints over the navigation and a bus line through a
       nav item reads as a strikethrough. Caught in a screenshot, then by a pixel check. */
    position:relative;z-index:3;
    display:flex;gap:22px;align-items:baseline;flex-wrap:wrap;
    font-family:var(--mono);font-size:13px;letter-spacing:-.01em;text-transform:uppercase;
    padding:20px 0 16px;margin:0;border-bottom:1px solid var(--line);background:none;
  }
  .pageNav .mark2{
    font-family:var(--mono);font-size:13px;letter-spacing:.06em;text-transform:uppercase;
    color:var(--ink);margin:0 12px 0 0;padding:0;
  }
  .pageNav a, .pageNav a:hover{
    border:0;background:none;border-radius:0;padding:0;margin:0;
    font-size:13px;letter-spacing:-.01em;color:var(--dim2);text-decoration:none;
    transition:color .15s;
  }
  .pageNav a:hover{color:var(--ink)}
  /* no pills, on any viewport: the older page sheets gave the current item a filled box, which
     only became visible once the links grew a 44 px padding on a phone */
  .pageNav a[aria-current]{color:var(--acc);background:none;border:0}
  .pageNav .tail{margin-left:auto;color:var(--dim2);letter-spacing:-.01em}

  /* the one accent, on the small label above a heading */
  .kicker{
    font-family:var(--mono);font-size:12px;letter-spacing:var(--track-mono);text-transform:uppercase;
    color:var(--acc);margin:0 0 20px;line-height:1;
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
  /* The neighbour's display type, on all four of the counts they set it by: a high contrast
     serif, in uppercase, tracked at -0.04em, led at 0.9. An earlier pass had a neutral
     grotesque in sentence case, which was the opposite decision on every one of them.
     The faces are open ones that can be shipped -- Instrument Serif for display, Inter for
     text, the system monospace for labels -- because theirs cannot be. */
  h1{font-family:var(--serif);font-weight:400;text-transform:uppercase;
     letter-spacing:var(--track-display);line-height:.92}
  h2.sec{display:block;align-items:initial;gap:0;font-family:var(--mono);font-weight:400;
    text-transform:uppercase;font-size:clamp(21px,2.7vw,33px);line-height:1.02;
    letter-spacing:var(--track-statement);margin:0 0 24px;max-width:32ch;color:var(--ink)}
  body{font-family:var(--sans);letter-spacing:0;line-height:1.55;font-size:16px}
  p{max-width:70ch}
  .sub,.lede{font-size:18px;line-height:1.35;color:var(--dim);max-width:64ch}
  strong,b{font-weight:600}
  h2.sec span{display:block;font-family:var(--mono);font-size:12px;letter-spacing:var(--track-mono);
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
  /* ------------------------------------------------------------------ scale
     The reference composes its display type against the viewport (96 px at 0.90 leading and
     -0.04 em at 1440) and sets its lede at reading size (20 px on 21 px). Ours topped out at
     96 px on the document pages and 58 px in the demo hero, with a 16 px lede: the page was
     built to a 1120 px column and the type never left it. */
  /* rooms, not bands: a section is one idea and it gets the height to be read as one */
  section{padding:96px 0}

  /* ------------------------------------------------------- mono as a display face
     On the reference the product name is the mono face at 66 px: the one typographic move on
     that page that says hardware company rather than magazine. Each route here gets its own
     masthead line in that voice, above the serif headline. */
  .masthead{
    font-family:var(--mono);font-weight:400;text-transform:uppercase;
    font-size:clamp(30px,4.2vw,62px);line-height:.94;letter-spacing:-.045em;
    color:var(--ink);margin:0 0 20px;display:block;
  }
  .masthead span{color:var(--dim2)}
  /* the small label above it keeps its old job, and loses the tracking fight */
  .masthead + .kicker{margin-top:0}

  /* ------------------------------------------------------------ the onward action
     A hairline box, no radius, mono uppercase, an arrow that moves. 44 px tall so the touch
     floor and the type agree. */
  .cta{
    display:inline-flex;align-items:center;gap:14px;min-height:44px;
    border:1px solid var(--line);border-radius:0;padding:0 20px;margin:8px 0 0;
    font-family:var(--mono);font-size:12px;letter-spacing:.16em;text-transform:uppercase;
    color:var(--ink);text-decoration:none;transition:border-color .18s,color .18s;
  }
  .cta i{font-style:normal;transition:transform .18s;color:var(--acc)}
  .cta:hover{border-color:var(--acc);color:var(--ink)}
  .cta:hover i{transform:translateX(3px)}

  /* ------------------------------------------------------------- the kinetic band
     One repeated line of words, translated on a 60 s linear clock, masked at both ends. Words
     only: a number moving past at speed is a number without its tier, which this repository
     does not publish. Under prefers-reduced-motion it is one static line, not a slower one. */
  .band{
    position:relative;overflow:hidden;border-top:1px solid var(--line2);
    border-bottom:1px solid var(--line2);margin:0;padding:22px 0;
    -webkit-mask-image:linear-gradient(90deg,transparent,#000 8%%,#000 92%%,transparent);
    mask-image:linear-gradient(90deg,transparent,#000 8%%,#000 92%%,transparent);
  }
  .bandIn{
    display:flex;width:max-content;gap:0;animation:bandDrift 60s linear infinite;
    font-family:var(--mono);text-transform:uppercase;letter-spacing:-.02em;
    font-size:clamp(26px,3.4vw,52px);line-height:1;color:var(--dim2);
  }
  .bandIn b{font-weight:400;color:var(--ink)}
  .bandIn s{text-decoration:none;color:var(--acc);padding:0 22px}
  @keyframes bandDrift{from{transform:translate3d(0,0,0)}to{transform:translate3d(-50%%,0,0)}}
  @media (prefers-reduced-motion:reduce){
    .bandIn{animation:none;transform:none;width:auto;flex-wrap:wrap;gap:0 18px}
    .bandIn [data-dup]{display:none}
  }

  /* -------------------------------------------------------- the full-bleed panel
     The reference's product panel: type at the left in a narrow measure, one large object at
     the right, a hairline between them, the whole thing on black. Here the object is a drawing
     that is generated from the design, which is the only kind of object this repository can
     show at that size and still defend. */
  .panelSplit{
    display:grid;grid-template-columns:minmax(280px,32%%) 1fr;
    background:var(--void);border:1px solid var(--line2);margin:0;
    min-height:min(70vh,620px);
  }
  .panelSplit .side{
    padding:44px 40px;display:flex;flex-direction:column;justify-content:space-between;
    border-right:1px solid var(--line2);gap:32px;
  }
  .panelSplit .side .k{font-family:var(--mono);font-size:12px;letter-spacing:var(--track-label);
    text-transform:uppercase;color:var(--dim2);margin:0 0 14px}
  .panelSplit .side h3{
    font-family:var(--mono);font-weight:400;text-transform:uppercase;
    font-size:clamp(34px,3.6vw,56px);line-height:.95;letter-spacing:-.05em;
    color:var(--ink);margin:0 0 16px;
  }
  .panelSplit .side p{font-size:16px;line-height:1.22;color:var(--dim);margin:0;max-width:34ch}
  .panelSplit .figure{display:grid;place-items:center;padding:32px;min-width:0}
  /* the drawing keeps its own frame on a page, but inside the panel the panel is the frame:
     two nested borders read as a widget dropped into a card rather than an object on black */
  .panelSplit .diagramWrap{border:0;background:none;padding:0;box-shadow:none}
  .panelSplit .figure svg,.panelSplit .figure canvas{max-width:100%%;height:auto}
  @media (max-width:900px){
    .panelSplit{grid-template-columns:1fr}
    .panelSplit .side{border-right:0;border-bottom:1px solid var(--line2);padding:32px 24px}
    .panelSplit .figure{padding:20px}
  }

  /* A phone is not a small desktop: the route list is the only navigation on the site, so on a
     coarse pointer each link gets a 44 px target instead of the 20 px line box it has when the
     type alone is the box. Measured before and after (20 px tall, 31 px wide on "demo"). */
  @media (max-width:760px),(pointer:coarse){
    .pageNav{gap:2px 10px;row-gap:0}
    .pageNav a{display:inline-flex;align-items:center;justify-content:center;
               min-width:44px;min-height:44px;padding:0 6px;margin:-6px 0}
    .pageNav .mark2{margin-right:2px}
    button,.btn,[role="button"].pill{min-height:40px}
  }
  /* A four column table on a 390 px phone has columns narrower than its longest word, and a
     word that will not break spills into the cell beside it: measured on design.html, where
     "utilisation" needed 81 px in a 60 px box, so the label overlapped its neighbour. Hyphens
     and a last-resort break keep every glyph inside its own cell, and the scan for cells wider
     than their box now reports zero at both widths. */
  @media (max-width:760px){
    table{font-size:11px}
    th,td{hyphens:auto;overflow-wrap:anywhere;white-space:normal}
    .k,.n,.panelHead span,.panelHead b{hyphens:auto;overflow-wrap:break-word}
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
  header.hero{padding:96px 0 72px;border-bottom:1px solid var(--line2);
              min-height:min(78vh,720px);display:flex;flex-direction:column;justify-content:center}
  h1{
    font-family:var(--serif);font-weight:400;text-transform:uppercase;
    font-size:clamp(44px,8.2vw,116px);line-height:.9;letter-spacing:-.04em;
    margin:0 0 32px;max-width:20ch;color:var(--ink);text-wrap:balance;
  }
  h1 em{font-style:normal;color:var(--ink)}
  .lede{
    font-family:var(--sans);font-size:20px;line-height:1.14;letter-spacing:-.01em;color:#e6dccd;
    max-width:58ch;margin:0;
  }
  .lede b{color:#fff;font-weight:600}
  h2{
    display:block;font-family:var(--mono);font-weight:400;text-transform:uppercase;
    font-size:clamp(20px,2.5vw,31px);line-height:1.04;letter-spacing:var(--track-statement);
    color:var(--ink);margin:0 0 24px;max-width:34ch;
  }
  h2 span{
    display:block;font-family:var(--mono);font-size:12px;letter-spacing:var(--track-mono);
    text-transform:uppercase;color:var(--acc);margin:0 0 12px;line-height:1.4;
  }
  .card h3{font-size:15px;font-weight:600;letter-spacing:-.005em}
  .card p{font-size:14.5px;line-height:1.5;color:var(--dim)}
  .note{font-size:13.5px;color:var(--dim);line-height:1.6;margin-top:18px;max-width:80ch}
  ul.plain{font-size:14px;line-height:1.8;color:var(--dim)}
"""

# the demo page is a dashboard: same ground and nav, its own compact headings
APP = """
  header{position:relative;isolation:isolate;padding-top:8px}
  /* The machine behind the band is drawn on a canvas, not filmed: it costs no decoder, it
     is sharp at any pixel ratio, and it is a function of one clock so it never stalls
     waiting for a keyframe. It sits under the text, it never takes a click, it stops when
     it scrolls out of view, and a reader who has asked for less motion gets one composed
     still instead of an animation they did not ask for. */
  .heroLoop{
    position:absolute;inset:0 -20px auto -20px;width:calc(100% + 40px);height:340px;
    z-index:-1;opacity:.42;pointer-events:none;display:block;
    mask-image:linear-gradient(180deg,transparent 0%,rgba(0,0,0,.55) 15%,rgba(0,0,0,.42) 58%,
                               transparent 100%);
    -webkit-mask-image:linear-gradient(180deg,transparent 0%,rgba(0,0,0,.55) 15%,
                                      rgba(0,0,0,.42) 58%,transparent 100%);
  }
  @media (prefers-reduced-motion:reduce){.heroLoop{opacity:.34}}
  @media (max-width:760px){.heroLoop{height:240px;opacity:.34}}

  /* the film: it has a voice now, so it is a video the reader starts. A page that talks before
     it is asked to is the rudest thing on the web, so: no autoplay, the browser's own controls,
     a poster where the play button lands, and captions on by default. The drawing code still
     owns the picture -- media/launch.mp4 is that code, sampled. */

  .film{margin:44px 0 0;border-top:1px solid var(--line);padding:26px 0 0}
  /* the label sits above the heading, the way every other section on the site is labelled:
     side by side on one baseline they read as one crowded line */
  .filmHead{display:block;margin:0 0 18px}
  .filmKicker{display:block;margin:0 0 10px}
  .filmKicker{font-family:var(--mono);font-size:11px;letter-spacing:var(--track-label);
              text-transform:uppercase;color:var(--acc)}
  .filmHead h2{font-family:var(--mono);font-size:clamp(17px,1.9vw,24px);margin:0;max-width:52ch;
               letter-spacing:-.035em;color:var(--ink);text-transform:uppercase;line-height:1.05}
  .filmFrame{margin:0;border:1px solid var(--line);border-radius:2px;background:#0b0705;
             overflow:hidden}
  .filmVideo{display:block;width:100%;height:auto;aspect-ratio:16/9;background:#0b0705;
             color-scheme:dark}
  /* the voice is machine speech and the page says so out loud, beside the frame. A caption that
     admits the one thing a viewer might otherwise have to guess is worth more than the frame it
     sits under: it is the difference between a demo and a lie about a demo. */
  .filmNote{display:block;margin:0;padding:13px 16px;border-top:1px solid var(--line2);
            font-family:var(--sans);font-size:13.5px;line-height:1.55;color:var(--dim);
            max-width:82ch}
  .filmNote b{color:var(--ink);font-weight:600}
  /* the transcript is the film for a reader who cannot hear it, and the same words with their
     tiers for a reader who wants to check them: both, in one place, closed until asked for */
  .filmTranscript{margin:16px 0 0;border-top:1px solid var(--line);padding:14px 0 0}
  .filmTranscript summary{cursor:pointer;font-family:var(--mono);font-size:11px;
                          letter-spacing:var(--track-label);text-transform:uppercase;
                          color:var(--acc);list-style:none}
  .filmTranscript summary::-webkit-details-marker{display:none}
  .filmTranscript summary::before{content:"+ ";color:var(--acc)}
  .filmTranscript[open] summary::before{content:"\2212 "}
  .filmTranscript ol{margin:16px 0 0;padding:0;list-style:none;max-width:74ch}
  .filmTranscript li{display:grid;grid-template-columns:58px 1fr;gap:0 16px;padding:0 0 12px}
  .filmTranscript li + li{padding-top:12px;border-top:1px solid var(--line2)}
  .filmTranscript .at{font-family:var(--mono);font-size:11px;letter-spacing:.06em;
                      color:var(--acc);padding-top:4px}
  .filmTranscript .said{font-family:var(--sans);font-size:16px;line-height:1.6;color:var(--ink);
                        letter-spacing:-.01em}
  .filmTranscript .tier{display:block;margin-top:5px;font-family:var(--mono);font-size:11px;
                        letter-spacing:.04em;color:var(--dim2)}
  @media (max-width:640px){
    /* the frame stays 16 by 9: a phone playing it is a phone playing a landscape film, which is
       what it is. The words are here, at 16 px, instead of shrunk to four. */
    .filmTranscript li{grid-template-columns:44px 1fr;gap:0 12px}
    .filmTranscript .said{font-size:15px}
  }
  /* Cards hug their own content. Stretching a short card to the height of a long neighbour
     put a band of empty card at its foot -- 110 px of nothing inside a border -- which is the
     thing that read as "a large unnecessary block". Uneven bottoms are honest; dead space is
     not. */
  .stateGrid{align-items:start}
  .stateGrid > .card > .stateBody{flex:0 0 auto}
  .stateGrid > .card > .stateNote{margin-top:0}
  /* A panel header is one line in every state: when the label on the right is long enough to
     wrap, the header grows by a line, and a phase label that shortens at the end of a pass
     shrinks it again -- the figure below then steps down and back up mid-run. */
  .panelHead{flex-wrap:nowrap;min-height:38px}
  .panelHead > *{min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  @media (max-width:560px){
    .panelHead{font-size:9.5px;letter-spacing:.08em}
    .panelHead b{letter-spacing:.02em}
  }
  /* A control whose label changes width moves everything after it. These three labels do
     change -- run inference becomes pause, thin becomes medium, 400 cyc/s becomes 40 -- so
     each one keeps its widest width and only its ink changes. */
  #play{min-width:11.5em;justify-content:center}
  #brushTxt{min-width:4.6em}
  #speedTxt{min-width:5.6em;text-align:right}
  /* the caption under the figure: a line of numbers that never wraps, and a sentence that
     wraps the same way in every phase. When either of those was free to change, the four
     stat boxes below stepped up and down on every tile of the pass. */
  .caption{display:flex;flex-direction:column;gap:5px;min-height:calc(1.55em * 1 + 1.55em * 3 + 26px)}
  .capNow{font-family:var(--mono);font-size:11.5px;line-height:1.55;color:#9fb3c6;
          white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .capNow b{color:#ffe9a8}
  .capWhy{font-size:11.5px;line-height:1.55;color:#7f93a6;height:calc(1.55em * 3);
          display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
  .capNow .hl,.capWhy .hl{color:var(--acc)}
  /* the mesh's own status line: in the document, not drawn into the bitmap */
  .meshHead{display:flex;justify-content:space-between;align-items:baseline;gap:10px;
            white-space:nowrap;
            font-family:var(--mono);font-size:10px;letter-spacing:.12em;text-transform:uppercase;
            color:var(--dim2);padding:0 2px 8px}
  .meshHead b{color:var(--ok);font-weight:600;letter-spacing:.06em;white-space:nowrap}
  .meshHead b:empty{display:none}
  /* The three demo panels: each keeps its own height and its own rhythm. Stretching all
     three to the tallest and then spacing their blocks out left bands of dead space inside
     the short ones, which reads as a broken layout rather than as air. Both side columns give
     width to the middle one, where the numbers are. */
  .cols{align-items:start}
  /* three panels only where there is room for three: the page's own breakpoints put the
     output panel under the other two below 1081 px, and a single column below 701 */
  @media (min-width:1081px){.cols{grid-template-columns:300px minmax(0,1fr) 360px}}
  .cols > .card{display:flex;flex-direction:column;justify-content:flex-start;gap:10px}
  .cols > .card > *{margin-top:0}
  /* a label that ends in an ellipsis is a label that was set too big for its box: these
     wrap to two lines instead, which is the whole job of a label */
  #confGrid.empty{display:block;padding:0 11px 12px}
  .ro{min-height:36px}
  .ro .c{white-space:nowrap;font-size:8px}
  #confGrid .cgEmpty{font-family:var(--mono);font-size:10.5px;line-height:1.5;color:var(--dim2);
                     max-width:30em}
  /* the flow arrows were set in a hair darker than the panel and read as dust; they are the
     only thing saying which stage feeds which, so they get the accent, held down */
  .arrow{color:#7f8f9e;font-size:15px;line-height:1}
  .dpb .n{font-size:9px;letter-spacing:.08em;line-height:1.2;min-height:2.3em;
          white-space:normal;overflow:visible;text-overflow:clip;display:flex;align-items:flex-end}
  .chipStat .k{font-size:9.5px;letter-spacing:.08em;line-height:1.2;
               white-space:normal;overflow:visible;text-overflow:clip}
  .dp{grid-template-columns:repeat(auto-fit,minmax(82px,1fr))}
  .chips{grid-template-columns:repeat(auto-fit,minmax(64px,1fr))}
  h1{font-family:var(--serif);font-weight:400;text-transform:uppercase;
     font-size:clamp(34px,4.9vw,58px);line-height:.94;letter-spacing:var(--track-display);
     color:var(--ink);max-width:18ch}
  h1 em{font-style:normal;color:var(--acc)}
  h2{font-family:var(--mono);font-size:12px;letter-spacing:var(--track-mono);color:var(--dim2);
     text-transform:uppercase}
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


# ------------------------------------------------ phone rules, emitted last on purpose
# The three genre sheets kept overtaking each other's media blocks: a base rule written later in
# the stack beat a phone rule written earlier, which is how a 20 px lede survived on a 390 px
# screen twice. This block is appended after every genre, so there is one place a phone rule can
# live and no way for it to lose on source order.
TAIL = """
  @media (max-width:900px){
    header.hero{min-height:0;padding:64px 0 48px}
    .lede,.sub{font-size:18.5px;line-height:1.34;letter-spacing:0;max-width:46ch}
    .masthead{font-size:clamp(26px,7.4vw,40px);margin-bottom:14px}
    h1{font-size:clamp(34px,10.4vw,54px);line-height:.94}
    section{padding:64px 0}
  }
"""

def style_tag(kind: str) -> str:
    """The stylesheet for a page: common ground first, then the page's own genre."""
    # every genre is the document stack plus its own additions: a page does not get to skip
    # the display type just because it is a list
    extra = {"doc": DOC, "app": APP, "writing": DOC + WRITING}.get(kind, DOC)
    return (f'{MARK}\n<style id="theme">' + FACE + TOKENS + COMMON + extra + TAIL + "</style>")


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
