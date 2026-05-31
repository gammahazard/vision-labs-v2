# Dashboard Nav Component + Radar Mobile Styling — Design Spec

**Date:** 2026-05-31
**Status:** Approved (brainstorming phase)
**Scope:** Small refactor + targeted mobile styling. ~9 files touched, no backend changes.

---

## Summary

Two related dashboard frontend improvements rolled into one change:

1. **Refactor the hardcoded `<nav class="navbar">` block in 7 HTML pages into a single client-side JS component** (`services/dashboard/static/js/core/nav.js`). Adding a future tab becomes a one-line edit in `nav.js` instead of touching every page.
2. **Make `/radar.html` mobile-friendly** so it's usable on a phone while walking around the radar's FOV. Also make the navbar itself mobile-friendly across all pages.

---

## Motivation

When Phase 2 of the radar work landed (`#105`), adding the new `🛰️ Radar` link required editing six HTML files identically — a smell the user flagged. The navbar HTML is duplicated across seven pages (`index`, `cameras`, `single`, `ai`, `telegram`, `monitoring`, `radar`). Future tab additions, label changes, or reordering would require the same fan-out edit.

Separately, `/radar.html` is the first page in the dashboard that's likely to be used away from a desk — you'd open it on your phone while physically positioning the radar. Today the page works on mobile but is cramped: header band overflows, dot labels can collide, navbar scrolls awkwardly.

Bundling both into one PR because they touch the same files (`nav.js` + every HTML page) and the navbar mobile work logically belongs with the nav refactor.

---

## Goals

- **Single source of truth for the navbar** — `_NAV_LINKS` constant in `nav.js`. Adding a future tab is one line.
- **Each page declares only its identity** — `<nav class="navbar" data-active="<key>"></nav>`. No copied HTML.
- **Existing camera-dropdown enhancement preserved** — runs against the freshly-rendered DOM.
- **Mobile-friendly navbar** across all pages — narrow screens get horizontal scroll on the link list.
- **Mobile-friendly radar page** — header band stacks, dot labels condense.

## Non-goals

- Full mobile audit of every dashboard page (only the navbar + radar page get touched). Other pages stay desk-only for now.
- Hamburger menus, tab dropdowns, or other interactive navbar UX. Horizontal scroll is the bar.
- Server-side templating (Jinja). Pure static-file architecture stays.
- Tests for the JS — matches existing dashboard JS treatment (no JS tests anywhere in the repo). Manual smoke after restart.

---

## Architecture

```
Before:
  index.html, cameras.html, single.html, ai.html, telegram.html,    Hardcoded
  monitoring.html, radar.html                                       <nav>…</nav>
       │                                                                 │
       └────────── nav.js (enhances camera dropdown) ───────────────────┘

After:
  index.html, cameras.html, single.html, ai.html, telegram.html,
  monitoring.html, radar.html
       │                  └─ <nav class="navbar" data-active="..."></nav>
       │
       └────────── nav.js
                    │
                    ├─ _NAV_LINKS (source of truth: 7 entries)
                    ├─ renderNav() → injects HTML into <nav data-active>
                    └─ existing camera dropdown enhancement (unchanged,
                       runs against rendered DOM)

  css/style.css → @media (max-width: 700px) rules for narrow-screen navbar
```

**Render timing:** `renderNav()` runs synchronously inside a `<script>` tag placed near the top of `<body>` — it executes before paint, eliminating any flash of unstyled content. The existing camera-dropdown logic runs later (current `DOMContentLoaded` hook) and operates on the rendered navbar.

---

## Components

### 1. `services/dashboard/static/js/core/nav.js` (modified)

Adds two pieces to the existing camera-dropdown file:

```javascript
// Source of truth for dashboard tabs. Add a tab = add a line here.
const _NAV_LINKS = [
    {key: "home",       href: "/",                   icon: "🏠", label: "Home"},
    {key: "detail",     href: "/single.html",        icon: "📺", label: "Detail view"},
    {key: "cameras",    href: "/cameras.html",       icon: "📹", label: "Cameras"},
    {key: "radar",      href: "/radar.html",         icon: "🛰️", label: "Radar"},
    {key: "ai",         href: "/ai.html",            icon: "🤖", label: "AI"},
    {key: "telegram",   href: "/telegram.html",      icon: "🔐", label: "Telegram"},
    {key: "monitoring", href: "/monitoring.html",    icon: "📊", label: "Monitoring"},
];

function renderNav() {
    // Finds every <nav class="navbar" data-active="..."> and injects:
    //   <div class="navbar-left">
    //     <a href="/" class="navbar-brand"><span class="navbar-logo">◉</span> Vision Labs</a>
    //     <div class="navbar-links">
    //       (one <a class="nav-link"> per _NAV_LINKS entry,
    //        with nav-link--active applied to the one whose key matches data-active)
    //     </div>
    //   </div>
    //
    // Idempotent: skips containers that already have children (so a partial
    // page render doesn't double up the navbar on subsequent calls).
}

// Run before any other content renders so the navbar lands without flashing.
renderNav();
```

The existing IIFE wrapping the camera-dropdown logic stays — it just runs after `renderNav()` and operates on the rendered DOM.

### 2. `services/dashboard/static/css/style.css` (modified)

Append a small block of media queries for the navbar:

```css
/* Mobile-friendly navbar — horizontal scroll on narrow viewports. */
@media (max-width: 700px) {
    .navbar-links {
        overflow-x: auto;
        flex-wrap: nowrap;
        scrollbar-width: none;          /* Firefox */
    }
    .navbar-links::-webkit-scrollbar { display: none; }
    .nav-link {
        white-space: nowrap;
        padding: 6px 10px;
        font-size: 13px;
    }
    .navbar-brand { font-size: 14px; }
}
```

(Existing `.navbar` rules stay untouched.)

### 3. Seven HTML pages (modified)

Each page's existing hardcoded `<nav class="navbar">` block (~14 lines) collapses to:

```html
<nav class="navbar" data-active="<page-key>"></nav>
```

Where `<page-key>` is one of the seven `_NAV_LINKS[].key` values. Examples:
- `index.html` → `data-active="home"`
- `cameras.html` → `data-active="cameras"`
- `single.html` → `data-active="detail"`
- `ai.html` → `data-active="ai"`
- `telegram.html` → `data-active="telegram"`
- `monitoring.html` → `data-active="monitoring"`
- `radar.html` → `data-active="radar"`

Each page must also load `js/core/nav.js` if it doesn't already (most do).

### 4. `radar.html` mobile media query (modified, scoped inline)

Append to the inline `<style>` block in `radar.html`:

```css
@media (max-width: 700px) {
    .radar-header {
        flex-wrap: wrap;
        gap: 8px;
    }
}
```

Plus a tiny change in `radar.js` to shorten dot labels on narrow screens: check `window.innerWidth <= 700` once when drawing each label and skip the `T0:` prefix if narrow. (Single-target case is most readable without the prefix anyway.)

### 5. `CHANGELOG.md` (modified)

One-line entry under `[Unreleased]/Changed`:

```markdown
- **Shared navbar component** — navbar HTML moved to `js/core/nav.js` source-of-truth; per-page navbar = one `<nav data-active="...">` line. Adds horizontal-scroll on narrow screens. *Requires dashboard restart (static asset re-fetch).*
```

---

## Data flow

No runtime data changes. Page load:

1. Browser fetches HTML for the page.
2. `<nav class="navbar" data-active="<key>">` arrives empty.
3. `<script src="js/core/nav.js">` loads (synchronously in `<head>` or top of `<body>`).
4. `renderNav()` runs immediately, finds the empty nav, injects the full markup with the right tab marked active.
5. Browser paints with the navbar already populated.
6. Existing IIFE waits for `DOMContentLoaded` then attaches the camera-dropdown enhancement to the (now rendered) Detail-view link.

Performance: nav.js is already loaded on every page. The added code is ~50 lines. No new network requests; no new dependencies.

---

## Error handling

| Failure | Behavior |
|---|---|
| Page has `<nav class="navbar">` without `data-active` | Render anyway; no tab is marked active. (Equivalent to a "general" page like setup.html if we ever decide to give it the nav.) |
| Page has `<nav class="navbar" data-active="wrong-key">` | Render the full navbar with NO tab marked active. No tab matches an unknown key — that's the correct behavior; the page is logically "no current tab." |
| `nav.js` fails to load (network error) | Page renders without a navbar. Equivalent to today's "all static files unreachable" failure mode; not a new failure surface. |
| Multiple `<nav class="navbar">` elements on one page | All get rendered. Idempotent — same content in each. (No page has multiple today; this just doesn't break if one is added.) |

---

## Testing

No new pytest. JS tests are out-of-scope per the repo's existing pattern (no JS tests anywhere in the dashboard).

**Manual verification** after dashboard restart:

1. Open each of the seven pages (Home, Detail, Cameras, Radar, AI, Telegram, Monitoring). Navbar renders correctly on each.
2. The correct tab is highlighted (`nav-link--active` class applied to the page's own link).
3. Click each navbar link from each page — navigation works.
4. Detail-view dropdown still works (the camera-dropdown enhancement on `<a href="/single.html">`).
5. Resize browser to 375px width (or open DevTools mobile emulation). Navbar gracefully horizontal-scrolls; link labels stay readable.
6. On the radar page at mobile width: header band wraps (status pill drops to second line if needed); dot labels condense (no "T0:" prefix); canvas still renders the polar grid correctly.

---

## Phase ??? (future, not in this spec)

- Full mobile audit of remaining dashboard pages (Cameras grid, AI chat, Monitoring panels). Each has its own desktop-only assumptions to revisit.
- Real responsive nav: hamburger menu collapse on truly narrow screens (≤400px). Skip for now since horizontal scroll covers the 400–700px range adequately.
- Server-side rendering of the navbar via Jinja2 — if we ever introduce templates for other reasons, the navbar can migrate naturally.
