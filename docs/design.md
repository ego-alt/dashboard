# Design

The principles every home-stack app shares, and the stylesheet rules they follow. Each app has its own theme and values; how one app does a detail lives beside its code.

## Principles

1. **Built around one thing.** Context sits beside it in drawers and panes, never replaces it. Controls live in the bars, not on the centrepiece. A view is a tab; a drawer is a toggle that never looks like one. Judge an app by its own intent.
2. **Little decoration.** Subtle effects, nothing for show, the plain option (font, icon, header). Don't dim part of a text to steer the eye.
3. **One way to do each thing.** Match an existing version; never build a second. One dropdown, icon set, button style and dialog, one set of corners. The same task looks the same everywhere, and the same thing offers the same options. Neighbouring controls share size and font; tiles in a row share a height. Text doesn't grow going down a level. One part of an app is the model for the rest.
4. **Exact spacing.** Judge by eye as well as numbers. The same gap under every header. Centre what's centred, mirror what's mirrored. Icons align to the text's top line; lists close with a bottom line. Flush with the edges on phones. No early line breaks; columns side by side end level.
5. **Space goes to content.** Bars that hold little are removed or merged; bars are thin and single-row. Rows are compact, tiles neither tall nor squashed. Bars, menus and dialogs use the content's text sizes or smaller.
6. **Remove before adding.** Cut what isn't used. A good default beats a setting. Remove the path to an awkward state instead of designing a screen for it.
7. **Show only what applies.** Menus offer what belongs where they open; settings appear only when they apply; people see only what they can use. Few options at a time. Say each thing once. Style what the browser draws (pickers, dropdowns, scrollbars, autofill, focus). Prefer a control in the app's voice over a native one that speaks differently. Keep the reader in the app; links out sit inside the opened item with ↗. Show what a tap will do; a tap anywhere closes it. The next step goes where the reader finishes. Back, Forward and tab switches return to the same place. Reserve an image's space. Hover only under `@media (hover: hover)`; small links get a 44px tap area. A figure worth reading opens on its own, and Back closes it.
8. **Design for how it's used.** Tapes is phone-first, for Android. Where the screen is the experience, gestures over buttons. Long sessions get space and comfort.
9. **Progress, errors, attention.** Don't hold people up once they've given what's needed; show progress where the result will appear. Things open where asked and never cover unrelated content. Motion runs alongside a change, consistent and physical. Report only real failures; mark stale data quietly. Notify only what can't wait.
10. **Wording.** Short and literal ("Save"), nothing cute, no repetition: a field gets a title and one hint. Name things by what they do. READMEs are professional, with no filler.

## How design work is done

Propose before changing anything visible, unless asked. Base options on well-researched products (Apple HIG, Material, Fluent, Carbon, Polaris, GOV.UK; Nielsen Norman, Baymard; the best apps in the field), not taste. Show two or three small mock-ups side by side and let the owner pick. Send desktop and phone screenshots before pushing. If a change misses, revert it cleanly.

## The dashboard

An engineering blueprint in slate: hairlines, square solid bars, small mono figures, terse labels. Pages have no title; cards use `Panel.jsx`, row actions `.btn-link`. A page of numbers goes filters, `Readings.jsx`, chart, `Table.jsx`, in one card. Status colours are Tailwind's green, amber and red. Spacing is 4, 8, 12, 16 and 24px only (`tests/test_spacing.py`).

## Stylesheet rules

Calendar, Library, Situation and Tapes each have `tokens.css` (every size and colour, its own values), `controls.css` (its one definition of buttons, inputs and the focus ring) and CSS written only in its tokens.

1. **No raw sizes or colours outside `tokens.css`**, letter-spacing, line heights and tap targets included. `em` and `%` are fine for things sized to their text. `tokens.css` sets `color-scheme`. Each app's style test fails on a raw font size (`tests/test_style_tokens.py`, or `rust/tests/style_tokens.rs` in Tapes).
2. **At most five type sizes and two typefaces.** Tokens `--text-xs`, `-sm`, `-base`, `-lg`, `-xl`, no two a pixel apart. Text the app doesn't own keeps its sizes.
3. **One spacing scale and one set of corners**, as tokens.
4. **One button definition**, in `controls.css`: main, quiet and bare. Components may place or size one, never restyle it.
5. **Shared colour role names**, with each app's own values: `--color-bg-base`, `-bg-elevated`, `-bg-inset`, `-bg-overlay`, `--color-border`, `--color-text-primary`, `-text-secondary`, `-text-muted`, `--color-accent`, `-accent-hover`, `--color-danger`, `-danger-hover`, `--color-shadow`, `--color-highlight-soft`. Apps may add their own.
6. **One breakpoint**: `@media (max-width: 640px)`.
7. **Accessible:** a visible `:focus-visible` ring, 44px touch targets on phones, motion off under `prefers-reduced-motion` (the `--dur-*` tokens go to 0), text contrast of 4.5:1, muted text included.
