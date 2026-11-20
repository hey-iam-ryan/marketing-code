import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const fixture = JSON.parse(readFileSync(join(here, "fixtures/jobs.json"), "utf8"));

async function loadPlugin() {
  const registered = [];
  const React = {
    Fragment: "Fragment",
    createElement() {
      return null;
    },
    useState() {
      return [null, () => {}];
    },
    useEffect() {},
    useMemo(fn) {
      return fn();
    },
    useCallback(fn) {
      return fn;
    },
    useRef() {
      return { current: null };
    },
  };
  globalThis.window = {
    __HERMES_PLUGIN_SDK__: {
      React,
      hooks: {
        useState: React.useState,
        useEffect: React.useEffect,
        useMemo: React.useMemo,
        useCallback: React.useCallback,
        useRef: React.useRef,
      },
      components: {},
      fetchJSON() {
        return Promise.resolve(fixture);
      },
      utils: {},
    },
    __HERMES_PLUGINS__: {
      register(name, component) {
        registered.push({ name, component });
      },
      registerSlot() {},
    },
  };
  const imported = await import(pathToFileURL(join(here, "dist/index.js")).href);
  const model =
    globalThis.__MARKETING_PIPELINE_MODEL__ ||
    (imported.default && imported.default.model);
  return { model, registered };
}

const { model, registered } = await loadPlugin();
const built = model.buildModel(fixture);
const jobs = built.jobs;
const jobById = (contentId) => jobs.find((job) => job.content_id === contentId);

test("registers the tab component and exports the pure model", () => {
  assert.equal(registered.length, 1);
  assert.equal(registered[0].name, "marketing-pipeline");
  assert.equal(typeof registered[0].component, "function");
  assert.equal(typeof model.buildModel, "function");
  assert.equal(model.EMPTY_MESSAGE, "No pipeline data yet");
});

test("missing feed reports no data instead of inventing jobs", () => {
  for (const payload of [null, undefined, {}, { version: 1, ok: true, status: null, activity: null, problems: [] }]) {
    const empty = model.buildModel(payload);
    assert.equal(empty.hasData, false);
    assert.deepEqual(empty.jobs, []);
    assert.deepEqual(empty.problems, []);
  }
});

test("feed problems are kept as a small notice and do not hide the rest", () => {
  const partial = model.buildModel({
    version: 1,
    ok: false,
    status: fixture.status,
    activity: null,
    problems: [{ source: "dispatcher-activity.json", reason: "missing" }],
  });
  assert.equal(partial.hasData, true);
  assert.equal(partial.jobs.length, fixture.status.jobs.length);
  assert.deepEqual(partial.problems, [
    { source: "dispatcher-activity.json", reason: "missing" },
  ]);
});

test("merges status and activity into one card per content id", () => {
  assert.equal(jobs.length, 9);
  assert.equal(new Set(jobs.map((job) => job.content_id)).size, jobs.length);
  const queued = jobById("vn-0360");
  assert.equal(queued.title, "Video mẫu 7");
  assert.equal(queued.publish_link, "https://www.youtube.com/watch?v=abc123");
  assert.equal(queued.minutes_in_state, 5460);
  assert.equal(jobById("vn-0347").title, "Video mẫu 5");
});

test("maps every Dispatcher state to its English label, column and lane", () => {
  const expected = {
    new: ["Writing", "new"],
    text_done: ["Brand Guard", "text_done"],
    script_review: ["Awaiting script approval", "script_review"],
    rendering: ["Producing", "rendering"],
    rendered: ["Packaging", "packaged"],
    packaged: ["Packaging", "packaged"],
    package_review: ["Awaiting package approval", "package_review"],
    queued: ["Scheduled", "queued"],
    rejected: ["Rejected", "rejected"],
  };
  for (const [state, [label, column]] of Object.entries(expected)) {
    const info = model.stateInfo({ state, active: state !== "queued" && state !== "rejected" });
    assert.equal(info.label, label, state);
    assert.equal(info.column, column, state);
  }
  assert.deepEqual(
    model.COLUMNS.map((column) => column.key),
    ["new", "text_done", "script_review", "rendering", "packaged", "package_review", "queued", "rejected", "unknown"],
  );
  assert.equal(model.COLUMNS[model.COLUMNS.length - 1].label, "Unknown");
});

test("blocked job shows Blocked in the Needs you lane", () => {
  const job = jobById("vn-0344");
  const info = model.stateInfo(job);
  assert.equal(info.status, "bad");
  assert.equal(info.badge, "Blocked");
  assert.equal(info.lane, "needs");
  assert.equal(model.isFailed(job), true);
  assert.equal(model.needsAttention(job), true);
  assert.equal(job.last_error, "Brand Guard 2/5 below threshold 3");
});

test("job waiting for script approval is Needs you, not Failed", () => {
  const job = jobById("vn-0343");
  const info = model.stateInfo(job);
  assert.equal(info.status, "wait");
  assert.equal(info.badge, "Needs you");
  assert.equal(info.lane, "needs");
  assert.equal(model.isWaiting(job), true);
  assert.equal(model.isFailed(job), false);
  const approval = model.checkRows(job).find((row) => row.key === "script_approval");
  assert.equal(approval.state, "waiting");
  assert.match(approval.result, /Waiting/);
  assert.equal(model.isLongInState(job), true);
  assert.equal(model.isLongInState(jobById("vn-0347")), false);
});

test("rejected job points at the state where the Director rejected it", () => {
  const job = jobById("vn-0341");
  const info = model.stateInfo(job);
  assert.equal(info.badge, "Rejected");
  assert.equal(info.status, "bad");
  assert.equal(info.lane, "needs");
  assert.equal(model.isFailed(job), true);
  assert.equal(info.step, 3);
});

test("search matches title, card number and content id, ignoring case", () => {
  assert.equal(model.filterJobs(jobs, { query: "video mẫu 2" }).length, 1);
  assert.equal(model.filterJobs(jobs, { query: "VIDEO MẪU 2" }).length, 1);
  assert.equal(model.filterJobs(jobs, { query: "#346" }).length, 1);
  assert.equal(model.filterJobs(jobs, { query: "vn-0347" }).length, 1);
  assert.equal(model.filterJobs(jobs, { query: "mẫu" }).length, jobs.length);
  assert.equal(model.filterJobs(jobs, { query: "not-a-card" }).length, 0);
  assert.equal(model.filterJobs(jobs, { query: "  " }).length, jobs.length);
});

test("Needs me and Failed only filters use the lane split", () => {
  const needs = model
    .filterJobs(jobs, { needsMe: true })
    .map((job) => job.content_id)
    .sort();
  assert.deepEqual(needs, ["vn-0341", "vn-0343", "vn-0344", "vn-0345", "vn-0346"]);

  const failed = model
    .filterJobs(jobs, { failedOnly: true })
    .map((job) => job.content_id)
    .sort();
  assert.deepEqual(failed, ["vn-0341", "vn-0344", "vn-0345"]);

  const combined = model.filterJobs(jobs, { needsMe: true, failedOnly: true });
  assert.equal(combined.length, 3);
});

test("metrics come from the feed only", () => {
  const metrics = model.metrics(jobs, built.generatedAt);
  assert.equal(metrics.published7d, 2);
  assert.equal(metrics.needsYou, 5);
  assert.equal(metrics.approvalsWaiting, 2);
  assert.equal(metrics.failures, 3);
  assert.equal(metrics.running, 2);
  assert.equal(metrics.medianCycleSeconds, 18000);
  assert.equal(metrics.waitPct, 39);
  assert.equal(model.formatDuration(18000), "5h");
  assert.equal(model.formatDuration(5400), "1h 30m");
  assert.equal(model.formatDuration(30), "<1m");
  assert.equal(model.formatDuration(null), "Not recorded yet");
  assert.deepEqual(
    metrics.items.map((item) => item.key),
    ["published", "cycle", "needs", "running"],
  );
});

test("timeline segments come from job_events and separate waiting", () => {
  const job = jobById("vn-0343");
  const segments = model.timelineSegments(job, built.generatedAt);
  assert.equal(segments.length, 3);
  assert.equal(segments[0].state, "new");
  assert.equal(segments[0].seconds, 3600);
  assert.equal(segments[1].state, "text_done");
  assert.equal(segments[2].state, "script_review");
  assert.equal(segments[2].waiting, true);
  assert.equal(segments[2].status, "wait");
  assert.equal(
    segments.reduce((total, segment) => total + segment.seconds, 0),
    259200,
  );
  const summary = model.timelineSummary(job, built.generatedAt);
  assert.equal(summary.waitSeconds, 252000);
  assert.equal(summary.workSeconds, 7200);
  assert.equal(summary.waitPct, 97);
});

test("check rows show recorded gates and say Not recorded yet for the rest", () => {
  const rows = model.checkRows(jobById("vn-0346"));
  assert.deepEqual(
    rows.map((row) => row.key),
    ["fact_check", "brand_guard", "frame_review", "package_qa", "script_approval", "package_approval"],
  );
  for (const key of ["fact_check", "frame_review", "package_qa"]) {
    const row = rows.find((item) => item.key === key);
    assert.equal(row.state, "not_recorded");
    assert.equal(row.result, "Not recorded yet");
  }
  const script = rows.find((row) => row.key === "script_approval");
  assert.equal(script.state, "passed");
  assert.match(script.result, /Approved/);
  assert.match(script.result, /1h/);
  const packageApproval = rows.find((row) => row.key === "package_approval");
  assert.equal(packageApproval.state, "waiting");
  assert.match(packageApproval.result, /Waiting/);
});

test("Brand Guard uses the 1-5 scale from the feed", () => {
  const good = model.checkRows(jobById("vn-0346")).find((row) => row.key === "brand_guard");
  assert.equal(good.state, "passed");
  assert.match(good.result, /4\/5/);
  assert.match(good.result, /threshold 3\/5/);
  assert.doesNotMatch(good.result, /\/10/);

  const below = model.checkRows(jobById("vn-0344")).find((row) => row.key === "brand_guard");
  assert.equal(below.state, "failed");
  assert.match(below.result, /2\/5/);

  const missing = model.checkRows(jobById("vn-0347")).find((row) => row.key === "brand_guard");
  assert.equal(missing.state, "not_reached");
  assert.equal(missing.result, "Not reached");
});

test("gates ahead of the card say Not reached", () => {
  const producing = model.checkRows(jobById("vn-0345"));
  const packageApproval = producing.find((row) => row.key === "package_approval");
  assert.equal(packageApproval.state, "not_reached");
  assert.equal(packageApproval.result, "Not reached");

  const writing = model.checkRows(jobById("vn-0347"));
  assert.equal(writing.find((row) => row.key === "brand_guard").state, "not_reached");
  assert.equal(writing.find((row) => row.key === "script_approval").state, "not_reached");
  assert.equal(writing.find((row) => row.key === "package_approval").state, "not_reached");

  // The fact check runs during writing, so a producing card has passed it;
  // the packaging gates are still ahead of a card that is only rendering.
  const factCheck = producing.find((row) => row.key === "fact_check");
  assert.equal(factCheck.state, "not_recorded");
  assert.equal(factCheck.result, "Not recorded yet");
  for (const key of ["frame_review", "package_qa"]) {
    const row = producing.find((item) => item.key === key);
    assert.equal(row.state, "not_reached");
    assert.equal(row.result, "Not reached");
  }
  for (const key of ["fact_check", "frame_review", "package_qa"]) {
    const row = writing.find((item) => item.key === key);
    assert.equal(row.state, "not_reached");
    assert.equal(row.result, "Not reached");
  }

  const arrivedWithoutData = model.checkRows({
    state: "script_review",
    events: [],
    approvals: [],
  });
  const scriptApproval = arrivedWithoutData.find((row) => row.key === "script_approval");
  assert.equal(scriptApproval.state, "not_recorded");
  assert.equal(scriptApproval.result, "Not recorded yet");

  const rejected = model.checkRows(jobById("vn-0341"));
  assert.equal(rejected.find((row) => row.key === "script_approval").state, "failed");
  assert.equal(rejected.find((row) => row.key === "package_approval").state, "not_reached");
});

test("board groups cards under Dispatcher columns and lane split", () => {
  const board = model.boardView(jobs);
  assert.equal(board.length, 8);
  assert.equal(board.find((column) => column.key === "unknown"), undefined);
  const queued = board.find((column) => column.key === "queued");
  assert.equal(queued.flowing.length, 2);
  assert.equal(queued.needs.length, 0);
  const rejected = board.find((column) => column.key === "rejected");
  assert.equal(rejected.needs.length, 1);
  const packaging = board.find((column) => column.key === "packaged");
  assert.equal(packaging.flowing.length, 1);
  assert.equal(packaging.flowing[0].content_id, "vn-0348");
});

test("drawer width is clamped between a readable minimum and the viewport", () => {
  assert.equal(model.DRAWER_DEFAULT_WIDTH, 680);
  assert.equal(model.clampDrawerWidth(900, 1600), 900);
  assert.equal(model.clampDrawerWidth(200, 1600), 420);
  assert.equal(model.clampDrawerWidth(1580, 1600), 1520);
  assert.equal(model.clampDrawerWidth(800, 600), 600);
  assert.equal(model.clampDrawerWidth("wide", 1600), 680);
  assert.equal(model.clampDrawerWidth(null, 1600), 680);
});

test("column header counts follow the active filters", () => {
  const searched = model.boardView(jobs, { query: "video mẫu 2" });
  assert.equal(
    searched.reduce((total, column) => total + column.total, 0),
    1,
  );
  assert.equal(searched.find((column) => column.key === "package_review").total, 1);
  assert.equal(searched.find((column) => column.key === "new").total, 0);

  const needs = model.boardView(jobs, { needsMe: true });
  assert.equal(
    needs.reduce((total, column) => total + column.total, 0),
    5,
  );
  assert.equal(needs.find((column) => column.key === "rejected").total, 1);
  assert.equal(needs.find((column) => column.key === "queued").total, 0);

  const failed = model.boardView(jobs, { failedOnly: true });
  assert.equal(
    failed.reduce((total, column) => total + column.total, 0),
    3,
  );
  assert.equal(failed.find((column) => column.key === "new").total, 0);
});

test("WIP limits live in one model constant and mark over-limit columns", () => {
  assert.deepEqual(model.WIP_LIMITS, {
    new: 3,
    text_done: 3,
    script_review: 3,
    rendering: 2,
    package_review: 3,
  });
  const board = model.boardView(jobs);
  assert.equal(board.find((column) => column.key === "new").wip, 3);
  assert.equal(board.find((column) => column.key === "new").over, false);
  assert.equal(board.find((column) => column.key === "rendering").wip, 2);
  assert.equal(board.find((column) => column.key === "packaged").wip, null);
  assert.equal(board.find((column) => column.key === "queued").wip, null);

  const crowdedJobs = Array.from({ length: 4 }, (_, index) => ({
    content_id: "vn-busy-" + index,
    title: "Sample " + (index + 1),
    state: "new",
  }));
  const writing = model.boardView(crowdedJobs).find((column) => column.key === "new");
  assert.equal(writing.total, 4);
  assert.equal(writing.over, true);

  const filtered = model.boardView(crowdedJobs, { query: "Sample 4" });
  const writingFiltered = filtered.find((column) => column.key === "new");
  assert.equal(writingFiltered.total, 1);
  assert.equal(writingFiltered.wipTotal, 4);
  assert.equal(writingFiltered.over, true);

  const css = readFileSync(join(here, "dist/style.css"), "utf8");
  assert.match(css, /\.mp-wip-over\s*\{[^}]*--color-destructive/);
});

test("rejected job without events reports an unknown step", () => {
  const rejected = model.buildModel({
    version: 1,
    status: {
      generated_at: 1000,
      jobs: [{ content_id: "vn-no-events", state: "rejected" }],
    },
  }).jobs[0];
  const info = model.stateInfo(rejected);
  assert.equal(info.label, "Rejected");
  assert.equal(info.badge, "Rejected");
  assert.equal(info.step, null);
  assert.equal(model.stepText(rejected), "Not recorded yet");
});

test("missing or unknown state shows Unknown and stays out of WIP counts", () => {
  const builtUnknown = model.buildModel({
    version: 1,
    status: {
      generated_at: 1000,
      jobs: [
        { content_id: "vn-no-state" },
        { content_id: "vn-bad-state", state: "drafting" },
        { content_id: "vn-writing", state: "new" },
      ],
    },
  });
  for (const contentId of ["vn-no-state", "vn-bad-state"]) {
    const job = builtUnknown.jobs.find((item) => item.content_id === contentId);
    const info = model.stateInfo(job);
    assert.equal(info.label, "Unknown");
    assert.equal(info.badge, "Unknown");
    assert.equal(info.column, "unknown");
    assert.equal(info.step, null);
    assert.equal(info.status, "missing");
    assert.equal(model.needsAttention(job), false);
    assert.equal(model.isFailed(job), false);
  }
  const board = model.boardView(builtUnknown.jobs);
  assert.equal(board.length, 9);
  const unknown = board.find((column) => column.key === "unknown");
  assert.equal(unknown.total, 2);
  assert.equal(unknown.wip, null);
  const writing = board.find((column) => column.key === "new");
  assert.equal(writing.total, 1);
  assert.equal(writing.over, false);
});

test("unknown state with stopped or last_error is in the Needs you lane", () => {
  const built = model.buildModel({
    version: 1,
    status: {
      generated_at: 1000,
      jobs: [
        { content_id: "vn-stopped", stopped: true },
        { content_id: "vn-error", state: "drafting", last_error: "Pipeline blew up" },
      ],
    },
  });
  const stopped = built.jobs.find((job) => job.content_id === "vn-stopped");
  const failed = built.jobs.find((job) => job.content_id === "vn-error");
  assert.equal(model.stateInfo(stopped).badge, "Blocked");
  assert.equal(model.stateInfo(stopped).lane, "needs");
  assert.equal(model.stateInfo(failed).badge, "Failed");
  assert.equal(model.stateInfo(failed).lane, "needs");
  assert.equal(model.isFailed(stopped), true);
  assert.equal(model.isFailed(failed), true);

  const bare = model.stateInfo({ state: "drafting" });
  assert.equal(bare.badge, "Unknown");
  assert.equal(bare.lane, "flowing");

  const board = model.boardView(built.jobs).find((column) => column.key === "unknown");
  assert.equal(board.needs.length, 2);
  assert.equal(board.flowing.length, 0);
});

test("missing time in state says Not recorded yet instead of <1m", () => {
  const job = model.buildModel({
    status: { jobs: [{ content_id: "vn-no-time", state: "new" }] },
  }).jobs[0];
  assert.equal(job.minutes_in_state, null);
  assert.equal(model.minutesInState(job), null);
  assert.equal(model.stateDurationText(job), "Not recorded yet");
  assert.equal(model.isLongInState(job), false);

  const recordedZero = model.buildModel({
    status: { jobs: [{ content_id: "vn-zero", state: "new", minutes_in_state: 0 }] },
  }).jobs[0];
  assert.equal(recordedZero.minutes_in_state, 0);
  assert.equal(model.stateDurationText(recordedZero), "<1m");
  assert.equal(model.formatDuration(0), "<1m");
});

test("cards with unknown state or missing step do not break the detail views", () => {
  const built = model.buildModel({
    version: 1,
    status: {
      generated_at: 2000,
      jobs: [
        { content_id: "vn-unknown", card_number: 901 },
        { content_id: "vn-rejected", card_number: 902, state: "rejected" },
      ],
    },
  });
  for (const job of built.jobs) {
    const nodes = model.stateMachineNodes(job);
    assert.equal(nodes.length, model.MAIN_STATES.length);
    assert.equal(nodes.filter((node) => node.current).length, 0);
    assert.doesNotThrow(() => model.flowNodes(job));
    assert.doesNotThrow(() => model.stepGroups(job, built.generatedAt));
    assert.doesNotThrow(() => model.auditRows(job));
    assert.doesNotThrow(() => model.sequenceRows(job));
    assert.doesNotThrow(() => model.timelineSummary(job, built.generatedAt));
    assert.doesNotThrow(() => model.checkRows(job));
  }
});

test("check result colours are not overridden by the muted small rule", () => {
  const css = readFileSync(join(here, "dist/style.css"), "utf8");
  assert.doesNotMatch(css, /(^|\n)\.mp-check-copy small\s*\{/);
  assert.match(css, /:where\(\.mp-check-copy\) small\s*\{/);
  for (const tone of ["passed", "failed", "waiting"]) {
    assert.match(css, new RegExp("\\.mp-tone-text-" + tone + "\\s*\\{"));
  }
});

test("metrics fall back to status state counts when activity is missing", () => {
  assert.equal(built.hasJobs, true);
  const statusOnly = model.buildModel({
    version: 1,
    ok: true,
    status: fixture.status,
    activity: null,
    problems: [],
  });
  assert.equal(statusOnly.hasData, true);
  assert.equal(statusOnly.hasActivity, false);
  assert.equal(statusOnly.hasJobs, true);
  const metrics = model.metrics(
    statusOnly.jobs,
    statusOnly.generatedAt,
    statusOnly.counts,
    statusOnly.hasActivity,
  );
  assert.equal(metrics.published7d, null);
  assert.equal(metrics.needsYou, null);
  assert.equal(metrics.approvalsWaiting, 2);
  assert.equal(metrics.failures, null);
  assert.equal(metrics.running, 2);
  assert.equal(metrics.medianCycleSeconds, null);
  assert.equal(metrics.waitPct, null);
  assert.equal(metrics.items[0].value, "Not recorded yet");
  assert.match(metrics.items[0].detail, /status snapshot/);
  assert.equal(metrics.items[2].value, "Not recorded yet");
  assert.match(metrics.items[2].detail, /Not recorded yet/);

  const countsOnly = model.buildModel({
    version: 1,
    ok: true,
    status: { generated_at: 1000, counts: fixture.status.counts },
    activity: null,
    problems: [],
  });
  assert.equal(countsOnly.hasData, true);
  assert.equal(countsOnly.hasJobs, false);
  assert.deepEqual(countsOnly.jobs, []);
  const fromCounts = model.metrics(
    countsOnly.jobs,
    countsOnly.generatedAt,
    countsOnly.counts,
    countsOnly.hasActivity,
  );
  assert.equal(fromCounts.published7d, null);
  assert.equal(fromCounts.approvalsWaiting, null);
  assert.equal(fromCounts.failures, null);
  assert.equal(fromCounts.needsYou, null);
  assert.equal(fromCounts.running, null);
  assert.equal(fromCounts.items[0].value, "Not recorded yet");
  assert.equal(fromCounts.items[3].value, "—");
  assert.match(fromCounts.items[3].detail, /No cards to count/);

  const emptyActivity = model.buildModel({
    version: 1,
    ok: true,
    status: fixture.status,
    activity: { version: 1, generated_at: 1795070400, jobs: [] },
    problems: [],
  });
  assert.equal(emptyActivity.hasActivity, false);
  const fromEmptyActivity = model.metrics(
    emptyActivity.jobs,
    emptyActivity.generatedAt,
    emptyActivity.counts,
    emptyActivity.hasActivity,
  );
  assert.equal(fromEmptyActivity.published7d, null);
  assert.equal(fromEmptyActivity.failures, null);
});

test("normalizes the additive pipeline fields from the feed", () => {
  const built = model.buildModel({
    version: 1,
    activity: {
      version: 1,
      generated_at: 2000,
      jobs: [
        {
          content_id: "vn-9001",
          card_number: 901,
          state: "packaged",
          actor: "ops",
          script_hash: "sha256:aaaa",
          package_hash: "sha256:bbbb",
          videoId: null,
          publishAt: null,
          gates: {
            fact_check: {
              recorded: true,
              outcome: "passed",
              attempt: 1,
              detail: "1/1 claims with two independent sources",
              actor: "ops",
              at: 1000,
            },
            package_qa: {
              recorded: true,
              outcome: "failed",
              attempt: 2,
              detail: "2 rules · 1 errors · 0 warnings",
              actor: "ops",
              at: 1500,
            },
            frame_review: {
              recorded: true,
              outcome: "skipped",
              attempt: 1,
              detail: "skipped: disabled",
              actor: "ops",
              at: null,
            },
          },
          steps: [
            {
              id: 1,
              at: 1100,
              step: "voice",
              outcome: "ok",
              attempt: 1,
              detail: "3 scenes",
              actor: "video-factory",
            },
            {
              id: 2,
              at: 1200,
              step: "package_qa",
              outcome: "failed",
              attempt: 2,
              detail: "2 errors",
              actor: "ops",
            },
          ],
          steps_truncated: false,
          events: [],
          approvals: [],
        },
      ],
    },
  });

  const job = built.jobs[0];
  assert.equal(job.actor, "ops");
  assert.equal(job.script_hash, "sha256:aaaa");
  assert.equal(job.package_hash, "sha256:bbbb");
  assert.equal(job.steps.length, 2);
  assert.equal(job.steps[0].step, "voice");
  assert.equal(job.steps[0].actor, "video-factory");
  assert.equal(job.gates.package_qa.outcome, "failed");
  assert.equal(job.gates.package_qa.attempt, 2);
  assert.equal(job.gates.frame_review.outcome, "skipped");
  assert.equal(job.steps_truncated, false);
  assert.equal(job.video_id, null);
  assert.equal(job.publish_at, null);
});

test("check rows read the recorded gate results", () => {
  const job = {
    state: "package_review",
    events: [
      { id: 1, at: 1, from: "script_review", to: "rendering" },
      { id: 2, at: 2, from: "rendering", to: "rendered" },
      { id: 3, at: 3, from: "rendered", to: "packaged" },
      { id: 4, at: 4, from: "packaged", to: "package_review" },
    ],
    approvals: [],
    gates: {
      fact_check: {
        recorded: true,
        outcome: "passed",
        detail: "2/2 claims with two independent sources",
        attempt: 1,
      },
      frame_review: {
        recorded: true,
        outcome: "skipped",
        detail: "skipped: disabled",
        attempt: 1,
      },
      package_qa: {
        recorded: true,
        outcome: "failed",
        detail: "2 rules · 1 errors · 0 warnings",
        attempt: 2,
      },
    },
  };
  const rows = model.checkRows(job);
  const fact = rows.find((row) => row.key === "fact_check");
  assert.equal(fact.state, "passed");
  assert.match(fact.result, /Passed/);
  assert.match(fact.result, /2\/2 claims/);
  const frame = rows.find((row) => row.key === "frame_review");
  assert.equal(frame.state, "skipped");
  assert.match(frame.result, /Skipped/);
  const qa = rows.find((row) => row.key === "package_qa");
  assert.equal(qa.state, "failed");
  assert.match(qa.result, /2 rules/);
  assert.match(qa.result, /attempt 2/);
});

test("audit rows include sub-steps with actor and evidence", () => {
  const job = {
    content_id: "vn-9002",
    card_number: 902,
    state: "packaged",
    script_hash: "sha256:aaaa",
    package_hash: "sha256:bbbb",
    video_id: "abc123",
    events: [
      { id: 1, at: 10, from: null, to: "new", note: "Card created", actor: "hermes" },
    ],
    approvals: [],
    steps: [
      {
        id: 11,
        at: 20,
        step: "voice",
        outcome: "ok",
        attempt: 1,
        detail: "3 scenes",
        actor: "video-factory",
      },
      {
        id: 12,
        at: 30,
        step: "package_qa",
        outcome: "passed",
        attempt: 1,
        detail: "6 rules",
        actor: "ops",
      },
      {
        id: 13,
        at: 40,
        step: "frame_review",
        outcome: "skipped",
        attempt: 1,
        detail: "skipped: disabled",
        actor: "ops",
      },
    ],
    updated_at: 50,
  };
  const rows = model.auditRows(job);
  const voice = rows.find((row) => row.action.indexOf("Voice-over") === 0);
  assert.equal(voice.actor, "Video Factory");
  assert.equal(voice.result, "Passed");
  assert.equal(voice.evidence, "sha256:aaaa");
  assert.equal(voice.note, "3 scenes");
  const qa = rows.find((row) => row.action.indexOf("Package QA") === 0);
  assert.equal(qa.actor, "Ops");
  assert.equal(qa.evidence, "sha256:bbbb");
  const frame = rows.find((row) => row.action.indexOf("Frame review") === 0);
  assert.equal(frame.result, "Skipped");
  const created = rows.find((row) => row.action === "Card created");
  assert.equal(created.actor, "Hermes");
});

test("audit evidence uses the published video id when known", () => {
  const job = {
    content_id: "vn-9003",
    card_number: 903,
    state: "queued",
    video_id: "abc123",
    events: [
      { id: 1, at: 10, from: "package_review", to: "queued", actor: "publisher" },
    ],
    approvals: [],
    steps: [],
    updated_at: 20,
  };
  const rows = model.auditRows(job);
  const queued = rows.find((row) => row.action.endsWith("Scheduled"));
  assert.equal(queued.actor, "Publisher");
  assert.equal(queued.evidence, "abc123");
});

test("step groups read the sub-step log", () => {
  const job = jobById("vn-0345");
  const groups = model.stepGroups(job, built.generatedAt);
  const rows = groups.reduce((all, group) => all.concat(group.rows), []);
  const voice = rows.find((row) => row.label === "Voice-over");
  assert.equal(voice.status, "ok");
  assert.match(voice.note, /Passed/);
  const render = rows.find((row) => row.label === "Render video");
  assert.equal(render.status, "run");
  const frame = rows.find((row) => row.label === "Frame review");
  assert.equal(frame.status, "missing");
  assert.equal(frame.note, "Not recorded yet");
});

test("director badges summarise the Render Director round", () => {
  assert.deepEqual(model.directorBadge(jobById("vn-0348")), {
    text: "Director: changed 2/5",
    tone: "run",
  });
  assert.deepEqual(model.directorBadge(jobById("vn-0345")), {
    text: "Director: reverted",
    tone: "bad",
  });
  assert.deepEqual(model.directorBadge(jobById("vn-0346")), {
    text: "Director: skipped",
    tone: "todo",
  });
  assert.deepEqual(model.directorBadge(jobById("vn-0360")), {
    text: "Director: ok",
    tone: "ok",
  });
});

test("director detail rows use the English labels of the closed issue set", () => {
  const director = jobById("vn-0348").director;
  assert.equal(director.status, "changed");
  assert.equal(director.scenes_reviewed, 5);
  assert.equal(director.scenes_changed, 2);
  assert.deepEqual(director.issues, [
    { label: "hien_som", count: 2 },
    { label: "khac", count: 1 },
  ]);
  const rows = model.directorRows(jobById("vn-0348"));
  const byKey = Object.fromEntries(rows);
  assert.equal(byKey.Status, "changed");
  assert.equal(byKey.Scenes, "5 reviewed · 2 changed");
  assert.equal(byKey.Issues, "Shown too early ×2, Other");
  assert.equal(byKey.Model, "deepseek-v4.1-flash");
  assert.equal(byKey["Prompt version"], "render-director-v2");
  assert.equal(byKey.Checked, model.formatDateTime(1794993900));

  const skipped = Object.fromEntries(model.directorRows(jobById("vn-0346")));
  assert.equal(skipped.Issues, "None recorded");
  assert.equal(skipped.Reason, "config");

  const reverted = Object.fromEntries(model.directorRows(jobById("vn-0345")));
  assert.equal(reverted.Status, "Reverted to previous render");
  assert.equal(reverted.Reason, "render_failed");
  assert.deepEqual(
    Object.keys(model.DIRECTOR_ISSUE_LABELS).sort(),
    ["canh_dung_yen", "chu_de_hinh", "chuyen_canh_gay", "hien_som", "khac", "lo_cau_sau"],
  );
  assert.equal(model.DIRECTOR_ISSUE_LABELS.hien_som, "Shown too early");
  assert.equal(model.DIRECTOR_ISSUE_LABELS.lo_cau_sau, "Next line leaked");
  assert.equal(model.DIRECTOR_ISSUE_LABELS.canh_dung_yen, "Static scene");
  assert.equal(model.DIRECTOR_ISSUE_LABELS.chuyen_canh_gay, "Abrupt transition");
  assert.equal(model.DIRECTOR_ISSUE_LABELS.chu_de_hinh, "Text covers image");
  assert.equal(model.DIRECTOR_ISSUE_LABELS.khac, "Other");
});

test("jobs without a director block render exactly as before", () => {
  for (const contentId of ["vn-0343", "vn-0344", "vn-0347", "vn-0341"]) {
    const job = jobById(contentId);
    assert.equal(job.director, null, contentId);
    assert.equal(model.directorBadge(job), null, contentId);
    assert.deepEqual(model.directorRows(job), [], contentId);
  }
  const legacy = model.buildModel({
    version: 1,
    status: { jobs: [{ content_id: "vn-legacy", state: "rendering" }] },
  }).jobs[0];
  assert.equal(legacy.director, null);
  assert.equal(model.directorBadge(legacy), null);
});

test("unknown director status or labels never reach the UI", () => {
  const built = model.buildModel({
    version: 1,
    activity: {
      generated_at: 1000,
      jobs: [
        {
          content_id: "vn-unknown-status",
          state: "packaged",
          director: { status: "exploded", scenes_reviewed: 3 },
        },
        {
          content_id: "vn-bad-issues",
          state: "packaged",
          director: {
            status: "changed",
            scenes_reviewed: 3,
            scenes_changed: 1,
            issues: [
              { label: "khong_ton_tai", count: 2 },
              { label: "hien_som", count: 1 },
              { label: "khac", count: true },
              { label: "chu_de_hinh", count: 100000 },
            ],
          },
        },
      ],
    },
  });
  const unknown = built.jobs.find((job) => job.content_id === "vn-unknown-status");
  const bad = built.jobs.find((job) => job.content_id === "vn-bad-issues");
  assert.equal(unknown.director, null);
  assert.equal(bad.director.status, "changed");
  assert.deepEqual(bad.director.issues, [{ label: "hien_som", count: 1 }]);
  assert.equal(bad.director.scenes_changed, 1);
  assert.equal(bad.director.requests, null);
});

test("director styles exist next to the existing card and step styles", () => {
  const css = readFileSync(join(here, "dist/style.css"), "utf8");
  assert.match(css, /\.mp-card-director\s*\{/);
  assert.match(css, /\.mp-director-row\s*\{[^}]*grid-template-columns/);
});

test("a reverted round does not show the counts of the undone round", () => {
  // The feed keeps the previous record and only flips status/reason; the scene
  // counts, issue labels and model belong to the render that was thrown away.
  const director = jobById("vn-0345").director;
  assert.equal(director.status, "reverted");
  assert.equal(director.scenes_reviewed, 5);
  assert.equal(director.scenes_changed, 2);
  assert.equal(director.issues.length, 2);

  const rows = model.directorRows(jobById("vn-0345"));
  assert.deepEqual(
    rows.map((row) => row[0]),
    ["Status", "Reason", "Checked"],
  );
  const byKey = Object.fromEntries(rows);
  assert.equal(byKey.Status, "Reverted to previous render");
  assert.equal(byKey.Reason, "render_failed");
  assert.equal(byKey.Checked, model.formatDateTime(1795065540));
  assert.equal(byKey.Scenes, undefined);
  assert.equal(byKey.Issues, undefined);
  assert.equal(byKey.Model, undefined);
  assert.equal(byKey["Prompt version"], undefined);
  assert.deepEqual(model.directorBadge(jobById("vn-0345")), {
    text: "Director: reverted",
    tone: "bad",
  });

  const withoutReason = model.directorRows({
    director: { status: "reverted", reason: null, checked_at: null },
  });
  assert.deepEqual(
    withoutReason.map((row) => row[0]),
    ["Status", "Checked"],
  );
  assert.equal(Object.fromEntries(withoutReason).Checked, "Not recorded yet");
});
