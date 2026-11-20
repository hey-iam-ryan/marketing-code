import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));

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
  };
  globalThis.window = {
    __HERMES_PLUGIN_SDK__: {
      React,
      hooks: { useState: React.useState, useEffect: React.useEffect },
      components: {},
      fetchJSON() {
        return Promise.resolve({});
      },
    },
    __HERMES_PLUGINS__: {
      register(name, component) {
        registered.push({ name, component });
      },
    },
  };
  const imported = await import(pathToFileURL(join(here, "dist/index.js")).href);
  const model = globalThis.__MARKETING_TASKS_MODEL__ || (imported.default && imported.default.model);
  return { model, registered };
}

const { model, registered } = await loadPlugin();

const task = (id, status, owner, extra = {}) => ({
  id,
  title: `Title ${id}`,
  owner,
  stream: "S1",
  status,
  issue: null,
  criteria: { done: 0, total: 0 },
  ...extra,
});

const payload = {
  version: 1,
  generatedAt: "2026-11-20T00:00:00Z",
  tasks: [
    task("T010", "inbox", "Ryan"),
    task("T011", "ready", "Ryan"),
    task("T012", "dang-lam", "Ryan", { issue: 12, criteria: { done: 1, total: 3 } }),
    task("T013", "cho-duyet", "Ryan"),
    task("T014", "bi-chan", "Ryan"),
    task("T015", "xong", "Ryan"),
    task("T020", "dang-lam", "Hậu"),
    task("T021", "cho-duyet", "Hậu"),
    task("T030", "ready", ""),
    task("T031", "ready", ""),
    task("T032", "inbox", ""),
    task("T040", "xong", "Vuong"),
  ],
  streams: [],
  problems: [{ file: "T908-broken.md", reason: "bad_frontmatter" }],
};

test("registers the tab and exports the pure model", () => {
  assert.equal(registered.length, 1);
  assert.equal(registered[0].name, "marketing-tasks");
  assert.equal(typeof registered[0].component, "function");
  assert.equal(model.EMPTY_MESSAGE, "No tasks found");
});

test("overview counts open tasks, done/total and per-status segments", () => {
  const { overview } = model.buildModel(payload);
  assert.equal(overview.open, 10);
  assert.equal(overview.done, 2);
  assert.equal(overview.total, 12);
  const counts = Object.fromEntries(overview.counts.map((entry) => [entry.status, entry.count]));
  assert.deepEqual(counts, {
    inbox: 2,
    ready: 3,
    "dang-lam": 2,
    "cho-duyet": 2,
    "bi-chan": 1,
    xong: 2,
  });
});

test("English status labels", () => {
  assert.deepEqual(model.STATUS_LABELS, {
    inbox: "Inbox",
    ready: "Ready",
    "dang-lam": "In progress",
    "cho-duyet": "In review",
    "bi-chan": "Blocked",
    xong: "Done",
  });
});

test("lanes sort by open count desc, Unassigned last, owners with only done tasks get no lane", () => {
  const { lanes } = model.buildModel(payload);
  assert.deepEqual(
    lanes.map((lane) => [lane.owner, lane.open]),
    [
      ["Ryan", 5],
      ["Hậu", 2],
      ["Unassigned", 3],
    ],
  );
  assert.equal(lanes[2].unassigned, true);
  assert.equal(lanes[0].initial, "R");
  assert.equal(lanes[1].initial, "H");
});

test("Unassigned stays last even when it has the most open tasks", () => {
  const lanes = model.buildLanes([task("T1", "ready", ""), task("T2", "ready", ""), task("T3", "ready", "Ann")]);
  assert.deepEqual(lanes.map((lane) => lane.owner), ["Ann", "Unassigned"]);
});

test("cards sort near-done first, then by id; done tasks get no card", () => {
  const ryan = model.buildModel(payload).lanes[0];
  assert.deepEqual(
    ryan.cards.map((card) => card.id),
    ["T013", "T012", "T014", "T011", "T010"],
  );
  const all = model.buildModel(payload).lanes.flatMap((lane) => lane.cards);
  assert.ok(all.every((card) => card.status !== "xong"));
  const tie = model.buildLanes([task("T9", "ready", "A"), task("T2", "ready", "A")])[0];
  assert.deepEqual(tie.cards.map((card) => card.id), ["T2", "T9"]);
});

test("lane header carries a status bar without the done segment", () => {
  const ryan = model.buildModel(payload).lanes[0];
  assert.deepEqual(
    ryan.counts.map((entry) => [entry.status, entry.count]),
    [
      ["inbox", 1],
      ["ready", 1],
      ["dang-lam", 1],
      ["cho-duyet", 1],
      ["bi-chan", 1],
    ],
  );
});

test("card carries label, criteria and Issue link only when an issue exists", () => {
  const cards = model.buildModel(payload).lanes[0].cards;
  const withIssue = cards.find((card) => card.id === "T012");
  assert.equal(withIssue.statusLabel, "In progress");
  assert.deepEqual(withIssue.criteria, { done: 1, total: 3 });
  assert.equal(withIssue.issueUrl, "https://github.com/hey-iam-ryan/marketing-code/issues/12");
  assert.equal(cards.find((card) => card.id === "T010").issueUrl, null);
  assert.equal(withIssue.stream, "S1");
});

test("criteria never exceed their total and bad numbers fall back to zero", () => {
  const card = model.normalizeTask({ id: "T1", status: "ready", title: "x", criteria: { done: 9, total: 2 } });
  assert.deepEqual(card.criteria, { done: 2, total: 2 });
  const bad = model.normalizeTask({ id: "T2", status: "ready", title: "x", criteria: { done: "a", total: -1 }, issue: "7" });
  assert.deepEqual(bad.criteria, { done: 0, total: 0 });
  assert.equal(bad.issueUrl, null);
});

test("unknown or malformed tasks are dropped instead of breaking the page", () => {
  const built = model.buildModel({ tasks: [null, 5, { id: "T1", status: "weird" }, { status: "ready" }, task("T2", "ready", "A")] });
  assert.equal(built.overview.total, 1);
  assert.equal(built.lanes.length, 1);
});

test("empty and missing payloads report no data", () => {
  for (const empty of [null, undefined, {}, { tasks: [] }, { tasks: "x" }]) {
    const built = model.buildModel(empty);
    assert.equal(built.hasData, false);
    assert.deepEqual(built.lanes, []);
    assert.equal(built.overview.total, 0);
  }
});

test("problems are kept as readable notices", () => {
  assert.deepEqual(model.buildModel(payload).problems, [
    { file: "T908-broken.md", reason: "bad_frontmatter", label: "bad frontmatter" },
  ]);
  assert.equal(model.buildModel({ problems: [{ file: "x", reason: "zzz" }] }).problems[0].label, "skipped");
});
