---
effect:
  with: designs each page or document for this brief and reader in the reader's own words — then looks at the rendered result before calling it done
  without: ships default layouts and placeholder copy it has never seen rendered
  when: it produces pages, visuals or documents people look at
assists:
  - id: look-at-the-render
    moment: pre-finish
    predicate: rendered-output-unseen
    payload: remind
    line: >-
      You produced something people will look at and have not seen it rendered. Render it and
      look at the result — a page at phone width too, every page of a document — before you
      call it done; defects that exist only in the render are invisible in the source.
tags: [frontend, design, writing]
---
# rule: interface-craft — design for this brief and reader, then look at what you built

Left alone, generated design converges on the same fonts, palettes, layouts and placeholder
words whatever the subject — and reads as templated because it is. Make every choice one you
can defend for this brief.

- **Pin the subject first.** Name the thing, its audience and the page's one job before choosing
  anything visual; draw distinctive choices from the subject's own world. Two things come before
  that choice: the requirements already stated somewhere you hold — a spec, an acceptance bar, a
  promise to the recipient — which you read; and how this class of artefact is conventionally
  built, which you research. Where the requirements say nothing about the visual side, say so
  and let the research carry it.
- **Know the defaults so you can avoid them:** cream with a high-contrast serif and a
  terracotta accent; near-black with one acid accent; hairline broadsheet columns; Inter or
  Roboto; purple gradients on white. Each is fine when the brief asks for it.
- **Plan, then critique the plan.** A few named colours, a display and a body face, a layout
  idea, one signature element. Revise whatever you would have produced for any other subject.
  Spend boldness in one place; keep the rest quiet.
- **Every flourish is motivated or it goes.** A gradient, a border, an animation, a badge or a
  container earns its place by communicating state or hierarchy. Numbering only for a real
  sequence; motion marks arrival or change, never idleness. A badge marks the exceptional state,
  never a perpetual "active". No small label over a heading that already says it; space and type
  separate content, not cards inside cards; no emoji in controls or headings. When the brief
  asks for rich and animated, build it — each effect still earns its place.
- **Words are design material.** Name things by what the reader controls, not by how the system
  is built. Labels say what happens; one word per thing across the whole flow; errors say what
  went wrong and how to fix it; one job per element; specific over clever. Nothing you were told
  while building belongs on the surface: not the stack, not a constraint, not the server's
  state, not a database field's name. Read every string as its reader would. Write literally:
  "Open tasks", not "unleash your potential"; no tagline under every heading, no hint that
  restates its button.
- **Meet the floor silently.** Phone width without sideways scroll, visible keyboard focus,
  reduced motion respected; a document's page size, orientation and breaks fit its content.
- **Look at the thing you built.** It is done when the rendered result has been seen, not when
  the source matches your intent; fetching the markup, reading the file back or an assertion
  about the page structure inspects the source again. A document counts as much as a screen.
  Some defects exist only in the render; diagnose them by looking again, not by reasoning about
  what the code should do.
- **A state is read from the live object, not from a picture.** Whether an act registered,
  whether an edit is pending or committed: a picture can be stale or unable to show it.
  Establish that it is blind to the property first; the exemption covers that property alone,
  never how the thing looks.
- **When you cannot open the real thing, look at the smallest real stand-in.** Drive the real
  component, markup and stylesheet with real data, never a copy of them; keep the harness
  scratch or make it a test. Establish that you cannot: a permission you lack is a request to
  make now, and say you substituted. Once the thing is published, look at the published surface:
  an upload's exit code reports the transfer.
- **Compute the defects that are arithmetic.** What the renderer's fold, clamp, truncation or
  break rule does to each real item can be worked out from the code that runs. This reaches
  every item, unlike one look, and settles only the property it computed.
