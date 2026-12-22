# Mixsmith design system

Mixsmith should feel like a creative music product: warm, playful, smooth, and precise where
precision matters. It is not an analytics dashboard and not a cluttered DAW. This document is
the reference for anyone, human or coding agent, who adds or changes frontend UI.

The live reference is the playground at `/design`, available in development builds only
(`npm run dev`, then open http://localhost:5173/design). Every component on that page is the real
shared component.

## Philosophy

- **Music first.** Tracks, waveforms, and sound lead; chrome stays quiet. Color carries meaning
  (which instrument, which track), not decoration.
- **Soft, tactile surfaces.** Rounded cards sit on a dark canvas and are told apart by tone,
  spacing, and soft shadows, not by borders.
- **Precise where it counts.** Timelines, faders, knobs, and meters stay exact, readable, and
  keyboard-operable. Visual effects never move audio content away from its real position.
- **Honest.** Meters read real audio, progress bars show real progress (or an honest
  indeterminate state), and features the backend does not support are labelled as such.
- **Calm motion.** Short, springy, responsive. Motion never blocks input and switches off when
  the user asks for reduced motion.

## Where things live

| Path | What |
| --- | --- |
| `frontend/src/styles/tokens.css` | All design tokens: palette, semantic colors, track colors, radius, spacing, type, shadow, motion. Dark on `:root`, light under `[data-theme="light"]`. |
| `frontend/src/styles/base.css` | Reset, typography scale classes, layout helpers, reduced-motion rules. |
| `frontend/src/styles/ui.css` | Shared component styles (buttons, fields, segmented controls, sliders, knobs, menus, dialogs, toasts, progress, tags, states). |
| `frontend/src/styles/layout.css` | App shell: sidebar, page header, mobile bar. |
| `frontend/src/styles/{projects,studio,effects,assistant,playground}.css` | Feature sheets. |
| `frontend/src/styles/global.css` | Imports everything in order. |
| `frontend/src/design/` | JS side of the system: `motion.ts` (presets), `trackColors.ts`, `icons.ts`, `preferences.tsx` (theme and motion), `smoothScroll.ts` (Lenis). |
| `frontend/src/components/ui/` | Shared React primitives. |

Libraries: [Motion for React](https://motion.dev/) for animation, [Radix UI](https://www.radix-ui.com/)
(the `radix-ui` package) for accessible headless primitives, [Lucide](https://lucide.dev/) icons
with our own animation layer, [Lenis](https://github.com/darkroomengineering/lenis) for smooth
scrolling on content pages, [WaveSurfer.js](https://wavesurfer.xyz/) for track waveforms, and
locally bundled fonts from Fontsource. There is no Tailwind and no CSS framework: see
[Decisions](#decisions).

## Color

Components use **semantic tokens only**. Never hardcode a hex value in a component or a feature
stylesheet; if you need a new color, add a token to `tokens.css` for both themes.

### Surfaces and text

| Token | Dark | Use |
| --- | --- | --- |
| `--bg` | `#101114` | Canvas behind everything |
| `--surface` | `#191B20` | Cards, panels, sidebar |
| `--surface-elevated` | `#24262D` | Dialogs, menus, raised cards |
| `--surface-interactive` | `#2D3038` | Inputs, secondary buttons, list rows |
| `--surface-hover` | `#33363F` | Hover state of interactive surfaces |
| `--surface-sunken` | `#0C0D10` | Slider and meter tracks, segmented control wells |
| `--border` | `#34363F` | Rare dividers (prefer spacing and tone) |
| `--fg` | `#F4F4F5` | Primary text |
| `--fg-muted` | `#A1A1AA` | Secondary text |
| `--fg-subtle` | | Placeholders, tertiary labels |

### Roles

| Token | Use |
| --- | --- |
| `--primary` (mint), `--primary-fg`, `--primary-soft`, `--primary-ink` | Brand accent, primary actions, active navigation. `-ink` is safe for text on surfaces. |
| `--secondary` (lavender), `--accent` (peach) | Supporting accents. Use sparingly; never all accents at once. |
| `--ring` | Focus outlines |
| `--selection` | Text selection, selected regions |
| `--success`, `--warning`, `--error`, `--info` (+ `-soft`) | Status. Always pair with an icon or words. |
| `--waveform`, `--waveform-muted`, `--playhead` | Audio surfaces without a track color |
| `--meter-low`, `--meter-mid`, `--meter-high`, `--meter-track` | Level meters (green below −18 dBFS, amber to −6, red above) |

The light theme (`[data-theme="light"]`) uses warm off-white surfaces, deeper accent fills so
waveforms read on white, and `-ink` variants that pass 4.5:1 contrast on white.

### Theme and preferences

`PreferencesProvider` (`design/preferences.tsx`) stores the theme (`dark` default, `light`,
`system`) and a "Reduce motion" choice in localStorage, and sets `data-theme` and `data-motion`
on `<html>`. `index.html` applies the stored theme before the first paint. Read preferences with
`usePreferences()` from `design/preferencesContext.ts`. Settings has an Appearance section;
`<ThemeToggle />` flips dark and light.

## Track colors

Each track has a color key: `mint`, `lavender`, `peach`, `sky`, `rose`, `lemon`, `aqua`, or
`coral`. By default it comes from the instrument category:

| Category | Color | Icon |
| --- | --- | --- |
| Vocals | Lavender | `mic` |
| Drums | Peach | `drum` |
| Bass | Mint | `waves` |
| Guitar | Sky | `guitar` |
| Synth | Rose | `sparkles` |
| Piano and keys | Lemon | `piano` |
| Percussion | Aqua | `activity` |
| Other | Coral | `music` |

`categoryFor(track)` uses the track's `role` when it names a category, and otherwise guesses from
the role and name ("Kick", "Lead Vox", "808"). Users can pick another color per track; the choice
is stored in localStorage on this machine (`setTrackColor`), not in the database.

Apply a color with CSS custom properties, never with inline hex:

```tsx
import { trackStyle, useTrackColors, CATEGORY_ICONS, CATEGORY_LABELS } from "../design/trackColors";

const colorOf = useTrackColors(projectId);
const { color, category } = colorOf(track);

<div className="strip" style={trackStyle(color)}>
  <Icon name={CATEGORY_ICONS[category]} label={CATEGORY_LABELS[category]} size={16} />
  <span className="type-track">{track.name}</span>
</div>
```

`trackStyle` sets `--track` (stroke and fill), `--track-soft` (tinted background), and
`--track-ink` (text-safe). Shared components already read them: sliders, knobs, progress bars,
`.tag`, `.btn-soft`, `.status-icon`, `.audio-lines`. Use the same color for a track everywhere:
waveform, clip, mixer channel, labels, selection, effect cards, assistant references, analysis.
Always show the track name and category icon next to the color.

`colorFromId(id)` gives a stable color for things without a category, such as project artwork.

## Shape and surfaces

| Token | Value | Use |
| --- | --- | --- |
| `--radius-xs` | 8px | Small controls, tooltips, swatches |
| `--radius-sm` | 12px | Inputs, dropdowns, list rows |
| `--radius-md` | 14px | Buttons, menus, toasts |
| `--radius-lg` | 22px | Cards and panels |
| `--radius-xl` | 26px | Dialogs |
| `--radius-2xl` | 30px | Floating assistant |
| `--radius-full` | pill | Tags, search fields, round play buttons |

Elevation: `--shadow-1` (resting), `--shadow-2` (raised, hover), `--shadow-3` (dialogs, menus,
toasts), `--shadow-glow` (primary hover). Separate areas with gaps and tone rather than borders.
Not everything is a pill: technical controls keep compact, precise shapes.

## Spacing

A 4px scale: `--space-1` (4px), `-2` (8), `-3` (12), `-4` (16), `-5` (20), `-6` (24), `-8` (32),
`-10` (40), `-12` (48), `-16` (64). Pages use `-8` to `-10` between sections, cards use `-6`
padding, dense studio panels `-2` to `-3`.

## Typography

- Interface: **Plus Jakarta Sans** (variable, bundled with `@fontsource-variable/plus-jakarta-sans`).
- Values: **JetBrains Mono** (variable, bundled) for LUFS, dB, Hz, BPM, timestamps, and mixer
  values. Use `.tech` (or `.num`), which also turns on tabular numerals.

| Class | Size | Use |
| --- | --- | --- |
| `.type-display` | 2.5rem / 650 | Page heroes |
| `.type-title`, `h1` | 1.75rem | Page titles |
| `.type-section`, `h2` | 1.125rem | Section titles |
| `.type-body` | 0.9375rem | Body text |
| `.type-label` | 0.8125rem / 550 | Labels |
| `.type-caption` | 0.75rem, muted | Captions, metadata |
| `.type-track` | 0.8125rem / 650 | Track names |
| `.eyebrow` | 0.6875rem caps | Small section labels |

Avoid text under 11px and heavy weights; headings use 650, not bold.

## Motion

Tokens (CSS in `tokens.css`, JS in `design/motion.ts`):

| Token | Duration | Use |
| --- | --- | --- |
| micro | 140ms | Hover, press, toggles, icon animations |
| standard | 220ms | Fades, menus, tooltips |
| layout | 320ms | Panels expanding, list reflow |
| page | 360ms | Route enter |

Springs: `spring.snappy` (buttons, pills), `spring.soft` (panels, dialogs, sidebar),
`spring.layout` (shared layout: tab indicators, reorder). Variants: `fade`, `fadeUp`, `scaleIn`,
`stagger(each)`, `page`, `collapse`, `overlay`, `dialog`, `toast`, `lift`, and `inView` props for
scroll reveals.

```tsx
import { motion, AnimatePresence } from "motion/react";
import { collapse, spring } from "../design/motion";

<AnimatePresence initial={false}>
  {open && (
    <motion.div variants={collapse} initial="collapsed" animate="expanded" exit="collapsed">
      ...
    </motion.div>
  )}
</AnimatePresence>
```

Rules:

- Never delay an action until an animation ends. Page transitions are enter-only.
- Never animate audio clip positions, the playhead, or meters with tweens: they follow real
  audio time, written straight to the DOM each frame (`useAnimationFrame`).
- Use `layoutId` for indicators that glide between options (`Tabs`, `SegmentedControl`, sidebar).
- `<MotionConfig reducedMotion="user">` (or `"always"` when the user chose Reduce motion) turns
  off transform and layout animations; base.css shortens CSS animations to nothing.
- Floating Radix surfaces (tooltip, menu, popover) animate with CSS on `data-state`.

## Animated icons

`<Icon name="play" />` renders a Lucide icon with a named micro-animation (`nudge`, `pop`,
`spin`, `wiggle`, `drop`, `rise`, `fly`, `beat`, `sway`, `pulse`, `tilt`). The animation plays
when the surrounding button, link, tab, or menu item is hovered or focused, or loops while
`active` (for example the play icon during playback or an icon during processing). Idle icons
never animate. Names and default animations live in `design/icons.ts`; see all of them on the
playground. Sizes: 15 to 16 in dense controls, 17 to 18 by default, 20 to 24 for feature icons.

Give an icon a `label` only when it stands alone without a text or `aria-label` on its control.

## Smooth scrolling

`useSmoothScroll` (Lenis) runs on content pages only: projects, settings, the playground, and
other pages inside the content layout. It is off in the studio and when motion is reduced. Any
scroll container that must keep native scrolling gets `data-lenis-prevent`: timelines, waveform
containers, mixers, horizontal track lists, drop zones, chat history, and dialogs (dialogs are
excluded automatically). Scroll reveals use `<Reveal>`, `<Stagger>`, and `<StaggerItem>`.

## Components

All in `frontend/src/components/ui/` unless noted. Prefer these over new markup.

| Component | Notes |
| --- | --- |
| `Button`, `ButtonLink` | `variant`: `primary`, `secondary` (default), `soft` (track tint), `ghost`, `danger`, `ghost-danger`; `size`: `sm`, `md`, `lg`; `icon`, `iconEnd`, `loading`, `block`. |
| `IconButton` | Required `label` (accessible name and tooltip), `variant` default `ghost`, `active` loops the icon. Use `aria-pressed` for toggles. |
| `Icon` | See above. |
| `Tabs`, `TabPanel` | Radix tabs with a gliding pill. |
| `SegmentedControl` | Single choice (view mode, theme); `iconOnly` for compact toggles. |
| `Slider` | Radix slider with `onPreview` (while moving) and `onCommit` (gesture end), `defaultValue` on double-click, `origin` for center-anchored ranges, horizontal or vertical. Use it for faders. |
| `Knob` | Rotary `role="slider"`: drag, Shift for fine, arrows, Page Up/Down, Home/End, double-click reset, `log` for frequencies, `ariaLabel` for a fuller accessible name ("Compressor threshold"). |
| `Switch`, `Checkbox` | Radix, labelled. |
| `Dialog` | Radix dialog plus Motion; `title`, `description`, `footer`, `size`. |
| `Menu`, `MenuItem`, `MenuLabel`, `MenuSeparator`, `Popover` | Radix dropdown and popover. |
| `Tooltip`, `TooltipProvider` | Hints only; the trigger keeps its own name. |
| `ToastProvider`, `useToast` | Confirm finished work ("Export ready"). Errors that need action stay next to their control. |
| `Progress` | Leave `value` out for an honest indeterminate state. |
| `Skeleton`, `AudioLines` | Loading placeholders and the indeterminate "working" indicator. |
| `SearchField` | Rounded search with clear button and Escape to clear. |
| `Reveal`, `Stagger`, `StaggerItem` | Scroll and load reveals on content pages. |
| `ThemeToggle` | Dark and light switch. |
| `components/Status.tsx` | `Loading`, `ErrorMessage`, `EmptyState` (with optional `icon`). |
| `components/FormField.tsx` | `InputField`, `TextAreaField`, `SelectField` with labels, hints, and errors. |

Feature components (projects library, studio transport, timeline, mixer, effects editor,
assistant panel) live in `components/projects/` and `components/studio/` and are built from
these primitives.

Utility classes: `.card`, `.card-elevated`, `.tag` (+ `.tag-neutral`), `.status-dot`
(`data-status="ok|warn|error"`), `.tech`, `.eyebrow`, `.muted`, `.stack`, `.row`, `.swatches`.

## Accessibility

- Every control has a visible label or an `aria-label`; icon-only buttons go through
  `IconButton`, which requires one.
- Visible focus everywhere (`:focus-visible` uses `--ring`). Do not remove outlines.
- Status and track identity never rely on color alone: add an icon, a label, or text.
- Sliders and knobs are keyboard-operable and announce formatted values (`aria-valuetext`).
- Dialogs and menus come from Radix (focus trap, Escape, roles).
- Errors use `role="alert"`; progress uses `role="progressbar"` or `role="status"`.
- Respect reduced motion (system setting or the Settings switch).
- Check contrast in both themes when adding tokens; text uses `--fg`, `--fg-muted`, or `-ink`.

## Performance

Audio playback comes first.

- Meters, the playhead, and time readouts write to the DOM in `requestAnimationFrame` loops and
  run only while playing; they never re-render React every frame.
- Waveforms use WaveSurfer with cached peaks (canvas). Heavy visuals belong on canvas or SVG.
- Animate `transform` and `opacity`. Limit `backdrop-filter` to overlays.
- Hidden or idle components do not animate; icon loops only run while `active`.
- Clean up every animation loop, observer, and Lenis instance in effect cleanups.
- Do not add animation or component libraries beyond the ones listed above.

## Decisions

- **No Tailwind, shadcn/ui, or Animate UI registry.** The project rule is plain CSS on design
  tokens (see AGENTS.md). shadcn/ui and Animate UI components are copy-in code that depends on
  Tailwind classes, a `cn` helper, and `@/` path aliases. We use the same foundations they use,
  Radix primitives and Motion, styled with our tokens. Animated icons follow Animate UI's idea
  (Lucide shapes that move on interaction) with a CSS animation layer, so idle icons cost nothing.
- **Track colors are local preferences.** Custom colors live in localStorage because the track
  model has no color field and this work did not change the backend.
- **Fonts are bundled** (Fontsource), so nothing is fetched from the internet.

## Checklist for contributors

1. Use tokens and shared components; add a token (both themes) before adding a color.
2. Color by track with `trackStyle`, and add the name and icon next to it.
3. Keep precision surfaces native: no Lenis, no tweened positions, `data-lenis-prevent` on
   scroll containers.
4. Use motion presets from `design/motion.ts`; keep it short and never blocking.
5. Show real data only. No fake meters, progress, or metadata. Label unsupported features.
6. Check keyboard use, focus, screen reader names, reduced motion, and both themes.
7. Add new primitives to the playground (`pages/DesignSystemPage.tsx`) and to this document.
8. Run `npm run lint && npm run format:check && npm run typecheck && npm run build`.
