# Mobile app shell (all menus, phones)

## 1. Purpose & scope

On phones (viewport <= 700px) the whole dashboard uses an app-style shell instead of the desktop sidebar squeezed into a scrolling strip. Desktop and tablet (> 700px) are unchanged: `mobile.css` is only loaded under 700px (`media` attribute) and `mobile.js` only builds its UI when the query matches.

## 2. Logic & rules

- Top app bar: large section title, date, icon actions (search, ask, refresh). Search reuses the header quick-find as a floating field. Sign out moves to the More sheet (or the header for single-tab accounts).
- Bottom tab bar: up to 4 pinned sections + More (max 5 items). Default pins: Home, Chat, Transactions, Fitness. The More sheet is a launcher grid of every section the user may see, plus Notes and Sign out. "Edit tabs" lets the user pin or unpin (min 2, max 4, never silently replaces another; stored in `localStorage` key `psb.m.pins`; bar order always follows the section order).
- Sections come from the existing sidebar buttons, so role rules still apply: samudera hides finance sections, restricted accounts (e.g. Dinda) only see their tabs, and a single-tab account gets no bar.
- Global look on phones: type tokens up one step (13px base becomes 16px), 20px card radius, 44-56px touch targets, 16px inputs (no iOS zoom), safe-area insets, toasts above the bar, side drawers become full-width, bar hides while the keyboard is open.
- Fitness uses this shell: its own section switcher is a segmented control; the full-screen workout mode hides the shell (`body.ft-run`).

## 3. Outputs / files

`dashboard/public/mobile.css`, `mobile.js` (new); `app.js` calls `Mobile.sync()` after each route change; `index.html` (viewport-fit=cover, link, script). Per-tab content still renders with each tab's own markup, restyled by the global rules above; tabs can get dedicated phone layouts (Fitness already has one) as needed.

## 4. Acceptance criteria

- No horizontal scroll on any tab at 390px (checked on all 13).
- Sidebar and desktop header are not visible on phones; desktop shows no mobile UI.
- Pins persist across reloads and never exceed 4.

## 5. Change Requests

- `2026-12-05 | Mobile view must be totally different: app-like, big buttons/fonts, and the menu must not be a horizontal scroll | decision: new phone shell (top app bar + bottom tab bar + More launcher sheet, editable pins) for every tab, global phone type/touch/card styling, Fitness moved onto it | changed: dashboard/public/{mobile.css,mobile.js,app.js,index.html,tab-fitness.js,tab-fitness-mobile.js,style.css}`
- `2026-12-05 | Fix the ugly menu (align/tidy); Transactions home needs a dropdown with type-to-search; News categories tidy | decision: (1) shell now tracks navigation itself (a cached app.js left the title on Home) and changed assets are cache-busted; (2) Transactions toolbar on phones: even grid of view tabs, full-width period/cycle, 2x2 action buttons; (3) Overview categories on phones: field that opens a full-height searchable sheet (type to filter by category or group, select/clear shown, select group, Done applies once), desktop keeps the chip strip; (4) News categories: even 2x2 grid | changed: dashboard/public/{mobile.js,mobile.css,tab-transactions.js,index.html}`
