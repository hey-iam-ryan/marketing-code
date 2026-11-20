/* Marketing Tasks dashboard tab for Hermes (T083).
 * One IIFE, no build step: React and the UI kit come from window.__HERMES_PLUGIN_SDK__.
 * The pure model is exported on globalThis.__MARKETING_TASKS_MODEL__ (and module.exports)
 * so test_model.mjs can exercise it without a DOM. Read-only: one GET, no writes.
 */
(function () {
  "use strict";

  var TASKS_URL = "/api/plugins/marketing-tasks/tasks";
  var ISSUE_URL = "https://github.com/hey-iam-ryan/marketing-code/issues/";
  var EMPTY_MESSAGE = "No tasks found";
  var UNASSIGNED = "Unassigned";

  // Card order inside a lane: closest to done first.
  var CARD_ORDER = ["cho-duyet", "dang-lam", "bi-chan", "ready", "inbox"];
  var STATUS_ORDER = ["inbox", "ready", "dang-lam", "cho-duyet", "bi-chan", "xong"];
  var STATUS_LABELS = {
    inbox: "Inbox",
    ready: "Ready",
    "dang-lam": "In progress",
    "cho-duyet": "In review",
    "bi-chan": "Blocked",
    xong: "Done",
  };
  var PROBLEM_LABELS = {
    missing: "folder missing",
    not_regular_file: "not a regular file",
    too_large: "file too large",
    too_many_files: "too many files",
    unreadable: "unreadable",
    bad_encoding: "bad encoding",
    bad_frontmatter: "bad frontmatter",
    bad_keys: "unknown keys",
    bad_id: "bad id",
    missing_title: "missing title",
    bad_status: "unknown status",
    bad_issue: "bad issue number",
    duplicate_id: "duplicate id",
  };

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function cleanText(value) {
    if (typeof value !== "string") return "";
    return value.trim();
  }

  function count(value) {
    return typeof value === "number" && isFinite(value) && value >= 0 ? Math.floor(value) : 0;
  }

  function statusLabel(status) {
    return STATUS_LABELS[status] || "Unknown";
  }

  function issueUrl(issue) {
    return typeof issue === "number" && issue > 0 ? ISSUE_URL + issue : null;
  }

  function normalizeTask(raw) {
    if (!isObject(raw)) return null;
    var id = cleanText(raw.id);
    var status = cleanText(raw.status);
    if (!id || STATUS_ORDER.indexOf(status) === -1) return null;
    var criteria = isObject(raw.criteria) ? raw.criteria : {};
    var total = count(criteria.total);
    var done = Math.min(count(criteria.done), total);
    var issue = typeof raw.issue === "number" && raw.issue > 0 ? Math.floor(raw.issue) : null;
    return {
      id: id,
      title: cleanText(raw.title) || id,
      owner: cleanText(raw.owner),
      stream: cleanText(raw.stream),
      status: status,
      statusLabel: statusLabel(status),
      issue: issue,
      issueUrl: issueUrl(issue),
      criteria: { done: done, total: total },
    };
  }

  function cardRank(status) {
    var index = CARD_ORDER.indexOf(status);
    return index === -1 ? CARD_ORDER.length : index;
  }

  function compareCards(a, b) {
    var byStatus = cardRank(a.status) - cardRank(b.status);
    if (byStatus !== 0) return byStatus;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  }

  function statusCounts(tasks) {
    return STATUS_ORDER.map(function (status) {
      var n = tasks.filter(function (task) {
        return task.status === status;
      }).length;
      return { status: status, label: statusLabel(status), count: n };
    });
  }

  function initial(name) {
    var text = cleanText(name);
    return text ? Array.from(text)[0].toUpperCase() : "?";
  }

  function buildLanes(tasks) {
    var byOwner = {};
    var order = [];
    tasks.forEach(function (task) {
      if (task.status === "xong") return;
      var key = task.owner || UNASSIGNED;
      if (!byOwner[key]) {
        byOwner[key] = [];
        order.push(key);
      }
      byOwner[key].push(task);
    });
    var lanes = order.map(function (name) {
      var cards = byOwner[name].slice().sort(compareCards);
      return {
        owner: name,
        initial: initial(name),
        unassigned: name === UNASSIGNED,
        open: cards.length,
        counts: statusCounts(cards).filter(function (entry) {
          return entry.status !== "xong" && entry.count > 0;
        }),
        cards: cards,
      };
    });
    // Most open tasks first; "Unassigned" always last; ties by name.
    lanes.sort(function (a, b) {
      if (a.unassigned !== b.unassigned) return a.unassigned ? 1 : -1;
      if (b.open !== a.open) return b.open - a.open;
      return a.owner.localeCompare(b.owner);
    });
    return lanes;
  }

  function buildModel(payload) {
    var source = isObject(payload) ? payload : {};
    var tasks = (Array.isArray(source.tasks) ? source.tasks : [])
      .map(normalizeTask)
      .filter(function (task) {
        return task !== null;
      });
    var problems = (Array.isArray(source.problems) ? source.problems : [])
      .filter(isObject)
      .map(function (problem) {
        var reason = cleanText(problem.reason);
        return {
          file: cleanText(problem.file),
          reason: reason,
          label: PROBLEM_LABELS[reason] || "skipped",
        };
      });
    var done = tasks.filter(function (task) {
      return task.status === "xong";
    }).length;
    return {
      hasData: tasks.length > 0,
      generatedAt: cleanText(source.generatedAt),
      problems: problems,
      overview: {
        open: tasks.length - done,
        done: done,
        total: tasks.length,
        counts: statusCounts(tasks),
      },
      lanes: buildLanes(tasks),
    };
  }

  var MODEL = {
    EMPTY_MESSAGE: EMPTY_MESSAGE,
    UNASSIGNED: UNASSIGNED,
    STATUS_LABELS: STATUS_LABELS,
    CARD_ORDER: CARD_ORDER,
    buildModel: buildModel,
    buildLanes: buildLanes,
    normalizeTask: normalizeTask,
    compareCards: compareCards,
    statusLabel: statusLabel,
    issueUrl: issueUrl,
  };
  globalThis.__MARKETING_TASKS_MODEL__ = MODEL;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = { model: MODEL };
  }

  var SDK =
    typeof window !== "undefined" && window.__HERMES_PLUGIN_SDK__
      ? window.__HERMES_PLUGIN_SDK__
      : null;
  var PLUGIN_REGISTRY =
    typeof window !== "undefined" && window.__HERMES_PLUGINS__
      ? window.__HERMES_PLUGINS__
      : null;
  if (!SDK || !SDK.React || !PLUGIN_REGISTRY || typeof PLUGIN_REGISTRY.register !== "function") {
    return;
  }

  var React = SDK.React;
  var hooks = SDK.hooks || {};
  var useState = hooks.useState || React.useState;
  var useEffect = hooks.useEffect || React.useEffect;
  var components = SDK.components || {};
  var Card = components.Card || "div";
  var CardContent = components.CardContent || "div";

  function h() {
    return React.createElement.apply(React, arguments);
  }

  function StatusBar(props) {
    var total = props.counts.reduce(function (sum, entry) {
      return sum + entry.count;
    }, 0);
    if (total === 0) return null;
    return h(
      "div",
      { className: "mt-bar" + (props.small ? " mt-bar-small" : ""), role: "img", "aria-label": props.counts
        .filter(function (entry) { return entry.count > 0; })
        .map(function (entry) { return entry.count + " " + entry.label; })
        .join(", ") },
      props.counts
        .filter(function (entry) {
          return entry.count > 0;
        })
        .map(function (entry) {
          return h("span", {
            key: entry.status,
            className: "mt-seg mt-st-" + entry.status,
            style: { flexGrow: entry.count },
            title: entry.label + ": " + entry.count,
          });
        }),
    );
  }

  function Legend(props) {
    return h(
      "div",
      { className: "mt-legend" },
      props.counts.map(function (entry) {
        return h(
          "span",
          { key: entry.status },
          h("i", { className: "mt-dot mt-st-" + entry.status }),
          entry.label + " " + entry.count,
        );
      }),
    );
  }

  function TaskCard(props) {
    var task = props.task;
    return h(
      Card,
      { className: "mt-card" },
      h(
        CardContent,
        { className: "mt-card-body" },
        h(
          "div",
          { className: "mt-card-top" },
          h("span", { className: "mt-id" }, task.id),
          h("span", { className: "mt-chip mt-st-" + task.status }, task.statusLabel),
        ),
        h("div", { className: "mt-title" }, task.title),
        h(
          "div",
          { className: "mt-meta" },
          task.stream ? h("span", null, task.stream) : null,
          task.criteria.total > 0
            ? h("span", null, task.criteria.done + "/" + task.criteria.total + " criteria")
            : null,
          task.issueUrl
            ? h(
                "a",
                { href: task.issueUrl, target: "_blank", rel: "noopener noreferrer" },
                "#" + task.issue,
              )
            : null,
        ),
      ),
    );
  }

  function Lane(props) {
    var lane = props.lane;
    return h(
      "section",
      { className: "mt-lane" + (lane.unassigned ? " mt-lane-muted" : "") },
      h(
        "header",
        { className: "mt-lane-head" },
        h("span", { className: "mt-avatar" }, lane.initial),
        h("span", { className: "mt-lane-name" }, lane.owner),
        h("span", { className: "mt-lane-open" }, lane.open + " open"),
        h(StatusBar, { counts: lane.counts, small: true }),
      ),
      lane.cards.map(function (task) {
        return h(TaskCard, { key: task.id, task: task });
      }),
    );
  }

  function ProblemsNotice(props) {
    if (!props.problems.length) return null;
    return h(
      "div",
      { className: "mt-problems", role: "status" },
      props.problems.length + " file(s) skipped: ",
      props.problems
        .map(function (problem) {
          return (problem.file || "?") + " (" + problem.label + ")";
        })
        .join(", "),
    );
  }

  function TasksPage() {
    var payloadState = useState(null);
    var setPayload = payloadState[1];
    var errorState = useState(null);
    var error = errorState[0];
    var setError = errorState[1];
    var loadingState = useState(true);
    var loading = loadingState[0];
    var setLoading = loadingState[1];
    var reloadState = useState(0);
    var reloadKey = reloadState[0];
    var setReloadKey = reloadState[1];

    useEffect(
      function () {
        var cancelled = false;
        setLoading(true);
        SDK.fetchJSON(TASKS_URL)
          .then(function (data) {
            if (cancelled) return;
            setPayload(data);
            setError(null);
            setLoading(false);
          })
          .catch(function (caught) {
            if (cancelled) return;
            setPayload(null);
            setError(caught && caught.message ? String(caught.message) : "Request failed");
            setLoading(false);
          });
        return function () {
          cancelled = true;
        };
      },
      [reloadKey],
    );

    var model = MODEL.buildModel(payloadState[0]);
    var overview = model.overview;
    return h(
      "div",
      { className: "mt-root" },
      h(
        "div",
        { className: "mt-toolbar" },
        h("div", { className: "mt-crumb" }, "Hermes / Marketing Dept / Tasks"),
        h("div", { className: "mt-spacer" }),
        h(
          "button",
          {
            type: "button",
            className: "mt-btn",
            onClick: function () {
              setReloadKey(reloadKey + 1);
            },
          },
          "Refresh",
        ),
      ),
      h(ProblemsNotice, { problems: model.problems }),
      loading && !model.hasData
        ? h(Card, { className: "mt-empty" }, h(CardContent, null, h("p", { className: "mt-muted" }, "Loading tasks…")))
        : null,
      !loading && error
        ? h(
            Card,
            { className: "mt-empty mt-error", role: "alert" },
            h(
              CardContent,
              null,
              h("p", null, "Could not load tasks."),
              h("p", { className: "mt-muted" }, error),
            ),
          )
        : null,
      !loading && !error && !model.hasData
        ? h(Card, { className: "mt-empty" }, h(CardContent, null, h("p", { className: "mt-muted" }, EMPTY_MESSAGE)))
        : null,
      model.hasData
        ? h(
            Card,
            { className: "mt-overview" },
            h(
              CardContent,
              null,
              h(
                "div",
                { className: "mt-kpis" },
                h("div", null, h("strong", { className: "mt-big" }, String(overview.open)), " open tasks"),
                h(
                  "div",
                  { className: "mt-muted" },
                  overview.done + "/" + overview.total + " tasks done",
                ),
              ),
              h(StatusBar, { counts: overview.counts }),
              h(Legend, { counts: overview.counts }),
            ),
          )
        : null,
      model.hasData
        ? h(
            "div",
            { className: "mt-lanes" },
            model.lanes.map(function (lane) {
              return h(Lane, { key: lane.owner, lane: lane });
            }),
          )
        : null,
      h(
        "div",
        { className: "mt-footer" },
        "Read-only tab. Data comes from tasks/ and streams/ of the deployed repo, so it updates on each deploy. Change a status with a PR on the task file.",
      ),
    );
  }

  PLUGIN_REGISTRY.register("marketing-tasks", TasksPage);
})();
