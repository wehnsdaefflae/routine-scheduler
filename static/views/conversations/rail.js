// The conversation's right rail: which sections it has, in what order, what fills each, and the one
// teardown they need. In order: goals, phases, children, files, background, branches, artifacts,
// scripts. There is no browser section: the console's browser dock shows it on every page.

import { createArtifacts } from "/static/components/files/artifacts.js";
import { createFileActivity } from "/static/components/rail/file-activity.js";
import { createPhaseGraph } from "/static/components/rail/phase-graph.js";
import { createRail } from "/static/components/rail/rail.js";
import { mountRunScripts } from "/static/components/rail/scripts.js";
import { createSubRunTree } from "/static/components/rail/subrun-tree.js";
import { el } from "/static/lib/util.js";
import { createBackgroundTasks } from "/static/views/conversations/bg-tasks.js";
import { mountBranchSection } from "/static/views/conversations/branch-rail.js";
import { mountGoalsSection } from "/static/views/conversations/goals-rail.js";

/** Build the rail into `host`. `branchBody` comes from the caller, because the header is rendered first
 *  and its lineage read fills that section. Returns the sections the thread drives, the refresh a
 *  finished reply owes them, and `stop()`, every teardown in one call. */
export function buildConversationRail(host, { slug, detail, isLive, family, branchBody }) {
  host.replaceChildren();
  const rail = createRail(host);
  const runUrl = detail.run_id ? `/api/runs/${detail.run_id}` : null;
  mountGoalsSection(rail, detail);
  const graphBody = rail.add("phases", el("div", {}));
  const treeBody = runUrl && rail.add("children", el("div", {}));
  const filesBody = runUrl && rail.add("files", el("div", {}));
  const tasksBody = rail.add("background", el("div", { class: "bg-tasks" }));
  mountBranchSection(rail, branchBody, family);
  const artifactsBody = rail.add("artifacts", el("div", {}));

  const phaseGraph = createPhaseGraph(graphBody, {
    graphUrl: `/api/conversations/${slug}/phasegraph`,
    ...(runUrl ? { statsUrl: `${runUrl}/phases` } : {}) });
  const subRunTree = runUrl && createSubRunTree(treeBody, { treeUrl: `${runUrl}/tree`, isLive });
  const fileActivity = runUrl && createFileActivity(filesBody, { url: `${runUrl}/files` });
  const artifacts = createArtifacts(artifactsBody, { slug });
  const scripts = mountRunScripts(rail, { slug, base: "conversations" });
  const bgTasks = createBackgroundTasks(tasksBody, { slug, rail,
    openArtifact: (path) => artifacts.openPath(path) });
  bgTasks.paint(detail.background);

  return {
    phaseGraph, subRunTree, fileActivity, artifacts, bgTasks,
    refreshAfterReply() {
      artifacts.refresh();
      subRunTree?.refresh();
      fileActivity?.refresh();
      scripts.refresh();
    },
    stop() {
      bgTasks.stop();
      artifacts.destroy();
      subRunTree?.stop();
      scripts.stop();
    },
  };
}
