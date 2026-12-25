// The run page's RAIL: which sections it has, in which order, and what fills them. What the run made
// and what it answered for arrive open, the rest folded. A section only some runs have is added once a
// read finds something to put in it: a card that is always there and always empty teaches a reader to
// skip the place it would matter.

import { createArtifacts, isDeliverable } from "/static/components/files/artifacts.js";
import { mountDeliverables } from "/static/components/files/deliverables.js";
import { createFileActivity } from "/static/components/rail/file-activity.js";
import { createPhaseGraph } from "/static/components/rail/phase-graph.js";
import { createRail } from "/static/components/rail/rail.js";
import { mountRunScripts } from "/static/components/rail/scripts.js";
import { createSubRunTree } from "/static/components/rail/subrun-tree.js";
import { wireTurnLinks } from "/static/components/transcript/turn-link.js";
import { wireRunRail } from "/static/lib/resizable.js";
import { TERMINAL } from "/static/lib/states.js";
import { el } from "/static/lib/util.js";
import { mountRunAccounting } from "/static/views/run/accounting.js";
import { mountClaimAudit } from "/static/views/run/claim-audit.js";
import { mountRunJob } from "/static/views/run/job.js";
import { ladderStrip } from "/static/views/run/ladder-strip.js";
import { mountPromptSegments } from "/static/views/run/prompt-segbar.js";

const FOLDED = ["files", "phases", "children", "prompt", "claims", "scripts"];
const FILE_KINDS = new Set(["read_file", "view_image", "write_file", "edit_file"]);
const WRITE_KINDS = new Set(["write_file", "edit_file"]);

/**
 * Build the rail of run `runId` of `slug` into `view`. What is read by run id starts at once;
 * `openHome(detail)` adds what depends on the run's home once its detail is known. `onEvent(ev)` and
 * `onState(s)` take what the live tail carries, each refreshing only what it can have changed;
 * `stop()` ends every read.
 */
export function createRunRail(view, { slug, runId, isLive }) {
  const host = el("details", { class: "run-rail", open: true },
    el("summary", { class: "small" }, "What this run made"));
  view.append(host);
  wireRunRail(host, "right");
  const rail = createRail(host, { closedByDefault: FOLDED });
  // a phase and a child row each link to the turn they name; one listener on the view serves both
  const turnHref = wireTurnLinks(view, runId);
  const [artifactsBody, filesBody, phasesBody, childrenBody, goalBody] =
    ["artifacts", "files", "phases", "children", "goal"].map((name) => rail.add(name, el("div", {})));

  const children = createSubRunTree(childrenBody, {
    treeUrl: `/api/runs/${runId}/tree`, isLive, turnHref });
  const files = createFileActivity(filesBody, { url: `/api/runs/${runId}/files` });
  const pollers = [children,
    ...[mountPromptSegments, mountDeliverables, mountClaimAudit]
      .map((mount) => mount(rail, { runId, isLive, host }))];
  let phases = null, artifacts = null, accounting = null;

  /** The cards of the directory the run works in: a routine's or a conversation's. */
  function openWorkdir(base) {
    pollers.push(mountRunScripts(rail, { slug, base }));
    phases = createPhaseGraph(phasesBody, { graphUrl: `/api/${base}/${slug}/phasegraph`,
      statsUrl: `/api/runs/${runId}/phases`, turnHref });
    artifacts = createArtifacts(artifactsBody, { slug, base });
  }

  return {
    openHome(detail) {
      if (detail.home === "background") {
        phasesBody.append(el("div", { class: "faint small" },
          "detached background task — its result is delivered to the owning conversation"));
      } else openWorkdir(detail.home === "conversation" ? "conversations" : "routines");
      // Only a routine has a goal and jobs: a conversation's spine is the plan it writes itself, and a
      // detached task answers to its owner.
      if (detail.home === "routine") {
        accounting = mountRunAccounting(goalBody, { slug, runId, detail });
        pollers.push(mountRunJob(rail, { slug, runId, isLive }));
      } else rail.toggle("goal", false);
      if (detail.ladder) rail.add("oversight", el("div", {}, ladderStrip(detail.ladder)));
    },
    onEvent(ev) {
      if (ev.type === "child_start" || ev.type === "child_end") children.poke();
      if (ev.type !== "observation") return;
      const { kind, path, error } = ev.payload || {};
      if (WRITE_KINDS.has(kind) && !error && isDeliverable(path)) artifacts?.poke();
      if (FILE_KINDS.has(kind)) files.poke();
    },
    onState(s) {
      phases?.setPhase(s.phase);
      if (!TERMINAL.has(s.state)) return;
      artifacts?.refresh();
      children.refresh();
      files.refresh();
      accounting?.runEnded();
    },
    stop() {
      for (const poller of pollers) poller.stop();
      artifacts?.destroy();
    },
  };
}
