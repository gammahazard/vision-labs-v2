# Dashboard Nav Component + Radar Mobile Implementation Plan

> Executes the design in `docs/superpowers/specs/2026-05-31-dashboard-nav-component-design.md`. Steps use checkbox syntax.

**Goal:** Move the navbar HTML into `js/core/nav.js` as a source-of-truth template, migrate all 7 dashboard pages, add mobile styling for both the navbar (all pages) and `/radar.html` specifically.

**Architecture:** Client-side render. `_NAV_LINKS` constant + `renderNav()` function in `nav.js` populate `<nav class="navbar" data-active="<key>">` placeholders on each page. Modal-backdrop handler in `nav.js` stays unchanged.

**Tech Stack:** Plain JS + CSS. No framework, no new dependencies, no tests (matches existing JS treatment).

**Branch:** `feat/dashboard-nav-component`. Single PR at the end.

---

## File Structure

**Modified:**
```
services/dashboard/static/js/core/nav.js              (+ _NAV_LINKS + renderNav; preserve dropdown + modal logic)
services/dashboard/static/css/style.css                (+ @media navbar rules for narrow screens)
services/dashboard/static/index.html                  (hardcoded navbar → <nav data-active="home">)
services/dashboard/static/cameras.html                (→ <nav data-active="cameras">)
services/dashboard/static/single.html                 (→ <nav data-active="detail">)
services/dashboard/static/ai.html                     (→ <nav data-active="ai">)
services/dashboard/static/telegram.html               (→ <nav data-active="telegram">)
services/dashboard/static/monitoring.html             (→ <nav data-active="monitoring">)
services/dashboard/static/radar.html                  (→ <nav data-active="radar"> + inline @media block)
services/dashboard/static/js/pages/radar.js           (condense dot labels on narrow viewports)
CHANGELOG.md                                          (one line under [Unreleased]/Changed)
```

---

## Task 1: Refactor `nav.js` (add `_NAV_LINKS` + `renderNav`)

**Files:**
- Modify: `services/dashboard/static/js/core/nav.js`

- [ ] **Step 1:** Inside the existing IIFE in `nav.js`, immediately after the `"use strict"` line, add the `_NAV_LINKS` constant and the `renderNav()` function. Wire `renderNav()` to run before `init()` (existing camera-dropdown setup).

- [ ] **Step 2:** Verify with browser-side console that `renderNav()` is idempotent — running it twice on the same page produces one navbar, not two.

- [ ] **Step 3:** Commit.

---

## Task 2: CSS — mobile navbar rules

**Files:**
- Modify: `services/dashboard/static/css/style.css`

- [ ] **Step 1:** Append a `@media (max-width: 700px)` block with `.navbar-links { overflow-x: auto; ... }` and tightened `.nav-link` padding/font-size. No changes outside the media query — desktop appearance stays identical.

- [ ] **Step 2:** Commit.

---

## Task 3: Migrate all 7 pages to the placeholder navbar

**Files:**
- Modify: `services/dashboard/static/index.html`
- Modify: `services/dashboard/static/cameras.html`
- Modify: `services/dashboard/static/single.html`
- Modify: `services/dashboard/static/ai.html`
- Modify: `services/dashboard/static/telegram.html`
- Modify: `services/dashboard/static/monitoring.html`
- Modify: `services/dashboard/static/radar.html`

- [ ] **Step 1:** For each page, replace the existing `<nav class="navbar"> ... </nav>` block with `<nav class="navbar" data-active="<key>"></nav>`.

- [ ] **Step 2:** Bump the `?v=` cache-buster on `js/core/nav.js` script tag in each page (one notch up from current value, e.g. `?v=4` → `?v=5`). This forces browsers to re-fetch the updated nav.js.

- [ ] **Step 3:** Commit.

---

## Task 4: radar.html mobile inline media query + radar.js label condense

**Files:**
- Modify: `services/dashboard/static/radar.html`
- Modify: `services/dashboard/static/js/pages/radar.js`

- [ ] **Step 1:** Append to the `<style>` block in `radar.html` an `@media (max-width: 700px) { .radar-header { flex-wrap: wrap; gap: 8px; } }` rule.

- [ ] **Step 2:** In `radar.js`'s `drawTargets()` helper, check `window.innerWidth <= 700` once per render. If true, draw labels without the `T0:` prefix (just `(x, y)`).

- [ ] **Step 3:** Commit.

---

## Task 5: CHANGELOG entry

**Files:**
- Modify: `CHANGELOG.md`

- [ ] **Step 1:** Add one line under `[Unreleased]/Changed` (or create the group if absent): "Shared navbar component — navbar HTML moved to js/core/nav.js source-of-truth; per-page navbar = one `<nav data-active="...">` line. Adds horizontal-scroll on narrow screens."

- [ ] **Step 2:** Commit.

---

## Task 6: Restart dashboard + manual smoke + PR

**Files:** None modified.

- [ ] **Step 1:** `docker compose restart dashboard` and confirm "Dashboard ready" in logs.

- [ ] **Step 2:** In the browser, hard-refresh each of the 7 pages (Ctrl+Shift+R to bust the JS cache). Confirm navbar renders correctly on each, with the right tab marked active.

- [ ] **Step 3:** Click the Detail-view link from each page. Camera dropdown should open (existing behavior preserved).

- [ ] **Step 4:** Resize browser to ~375px width. Confirm navbar horizontal-scrolls and stays readable.

- [ ] **Step 5:** On `/radar.html` at narrow width, confirm header band wraps and dot labels condense.

- [ ] **Step 6:** Run `ruff check .` and `pytest -q`. Both green (no Python changes; this just confirms we didn't break anything by accident).

- [ ] **Step 7:** Push branch, create PR, watch CI, squash-merge if green.

---

## Self-Review

**Spec coverage:**
- `_NAV_LINKS` + `renderNav` → Task 1 ✓
- Mobile-friendly navbar across all pages → Task 2 ✓
- Migrate all 7 pages → Task 3 ✓
- Radar-specific mobile (header wrap + label condense) → Task 4 ✓
- CHANGELOG → Task 5 ✓
- Manual verification → Task 6 ✓

**Placeholder scan:** clean.

**Type consistency:** `_NAV_LINKS[].key` matches `data-active` attribute string across all 7 pages.

**Scope:** single coherent change, 9 modified files, one PR.
