/* Marketing Pipeline dashboard tab for Hermes (v0.22.5).
 * One IIFE, no build step: React and the UI kit come from window.__HERMES_PLUGIN_SDK__.
 * The pure model is exported on globalThis.__MARKETING_PIPELINE_MODEL__ (and module.exports)
 * so test_model.mjs can exercise it without a DOM.
 */
(function () {
  "use strict";

  var JOBS_URL = "/api/plugins/marketing-pipeline/jobs";
  var EMPTY_MESSAGE = "No pipeline data yet";
  var LONG_STATE_MINUTES = 120;

  var MAIN_STATES = [
    "new",
    "text_done",
    "script_review",
    "rendering",
    "rendered",
    "packaged",
    "package_review",
    "queued",
  ];
  var STATE_ORDER = MAIN_STATES.concat(["rejected"]);
  var STATE_LABELS = {
    new: "Writing",
    text_done: "Brand Guard",
    script_review: "Awaiting script approval",
    rendering: "Producing",
    rendered: "Packaging",
    packaged: "Packaging",
    package_review: "Awaiting package approval",
    queued: "Scheduled",
    rejected: "Rejected",
    unknown: "Unknown",
  };
  var COLUMNS = [
    { key: "new", label: "Writing", states: ["new"] },
    { key: "text_done", label: "Brand Guard", states: ["text_done"] },
    { key: "script_review", label: "Script approval", states: ["script_review"] },
    { key: "rendering", label: "Producing", states: ["rendering"] },
    { key: "packaged", label: "Packaging", states: ["rendered", "packaged"] },
    { key: "package_review", label: "Package approval", states: ["package_review"] },
    { key: "queued", label: "Scheduled", states: ["queued"] },
    { key: "rejected", label: "Rejected", states: ["rejected"] },
    { key: "unknown", label: "Unknown", states: ["unknown"] },
  ];
  // Work-in-progress limits from the approved preview. The preview folds
  // writing, fact check and Brand Guard into one "Writing & checks" column;
  // this board keeps Writing and Brand Guard apart, so both keep the 3 limit.
  var WIP_LIMITS = {
    new: 3,
    text_done: 3,
    script_review: 3,
    rendering: 2,
    package_review: 3,
  };
  var SEQUENCE_ACTORS = ["Director", "Hermes", "Ops", "AI staff", "Video Factory", "Publisher"];
  var STATUS_GLYPH = { ok: "✓", run: "•", wait: "…", bad: "✕", todo: "○", missing: "–" };
  // T078: names and labels for the additive feed fields (gates, steps, actor).
  var GATE_KEYS = [
    "fact_check",
    "brand_guard",
    "frame_review",
    "package_qa",
    "script_approval",
    "package_approval",
  ];
  var STEP_LABELS = {
    voice: "Voice-over",
    motion: "Images + motion",
    frame_review: "Frame review",
    render_director: "Edit direction",
    render: "Render video",
    factcheck: "Fact check",
    package_qa: "Package QA",
  };
  var ACTOR_LABELS = {
    hermes: "Hermes",
    copywriter: "Copywriter",
    ops: "Ops",
    director: "Director",
    "video-factory": "Video Factory",
    publisher: "Publisher",
  };
  var STEP_OUTCOME_WORDS = {
    ok: "Passed",
    failed: "Failed",
    skipped: "Skipped",
    started: "Running",
  };
  // T084: Render Director (T070) summary. Labels are the closed set from
  // services/ops/content/render_director.py ISSUE_LABELS; the feed only carries
  // these labels, English wording lives here.
  var DIRECTOR_ISSUE_LABELS = {
    hien_som: "Shown too early",
    lo_cau_sau: "Next line leaked",
    canh_dung_yen: "Static scene",
    chuyen_canh_gay: "Abrupt transition",
    chu_de_hinh: "Text covers image",
    khac: "Other",
  };
  var DIRECTOR_STATUS_LABELS = {
    ok: "ok",
    changed: "changed",
    skipped: "skipped",
    reverted: "reverted",
  };
  var DIRECTOR_STATUS_TONES = {
    ok: "ok",
    changed: "run",
    skipped: "todo",
    reverted: "bad",
  };

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function toNumber(value) {
    if (typeof value === "number" && isFinite(value)) return value;
    if (typeof value === "string" && value.trim() !== "" && isFinite(Number(value))) {
      return Number(value);
    }
    return null;
  }

  function intInRange(value, low, high) {
    var number = toNumber(value);
    if (number === null || Math.floor(number) !== number) return null;
    return number >= low && number <= high ? number : null;
  }

  function cleanText(value) {
    if (typeof value !== "string") return null;
    var text = value.trim();
    return text ? text : null;
  }

  function normalizeState(value) {
    return stateOrNull(value) || "unknown";
  }

  function stateOrNull(value) {
    return STATE_ORDER.indexOf(value) !== -1 ? value : null;
  }

  function isTerminal(state) {
    return state === "queued" || state === "rejected" || state === "unknown";
  }

  function normalizeGuard(raw) {
    if (!isObject(raw)) return null;
    var score = intInRange(raw.score, 1, 5);
    var threshold = intInRange(raw.threshold, 1, 5);
    var passed = typeof raw.passed === "boolean" ? raw.passed : null;
    if (score === null && threshold === null && passed === null) return null;
    return { score: score, threshold: threshold, passed: passed };
  }

  function normalizeApproval(raw) {
    if (!isObject(raw)) return null;
    var state = cleanText(raw.state);
    return {
      kind: cleanText(raw.kind) || "",
      state: state,
      sent_at: toNumber(raw.sent_at),
      decided_at: toNumber(raw.decided_at),
      wait_seconds: toNumber(raw.wait_seconds),
    };
  }

  function normalizeEvent(raw) {
    if (!isObject(raw)) return null;
    var at = toNumber(raw.at);
    if (at === null) return null;
    return {
      id: toNumber(raw.id),
      at: at,
      from: stateOrNull(raw.from),
      to: stateOrNull(raw.to),
      note: cleanText(raw.note),
      seconds: toNumber(raw.seconds),
      actor: cleanText(raw.actor),
    };
  }

  function normalizeGate(raw) {
    if (!isObject(raw)) return null;
    var outcome = cleanText(raw.outcome);
    return {
      recorded: raw.recorded === true || outcome !== null,
      outcome: outcome,
      attempt: toNumber(raw.attempt),
      detail: cleanText(raw.detail),
      actor: cleanText(raw.actor),
      at: toNumber(raw.at),
      score: intInRange(raw.score, 1, 5),
      threshold: intInRange(raw.threshold, 1, 5),
      wait_seconds: toNumber(raw.wait_seconds),
    };
  }

  function normalizeGates(raw) {
    if (!isObject(raw)) return null;
    var gates = {};
    var found = false;
    GATE_KEYS.forEach(function (key) {
      var gate = normalizeGate(raw[key]);
      if (gate) {
        gates[key] = gate;
        found = true;
      }
    });
    return found ? gates : null;
  }

  function normalizeStep(raw) {
    if (!isObject(raw)) return null;
    var at = toNumber(raw.at);
    if (at === null) return null;
    return {
      id: toNumber(raw.id),
      at: at,
      step: cleanText(raw.step) || "unknown",
      outcome: cleanText(raw.outcome),
      attempt: toNumber(raw.attempt),
      detail: cleanText(raw.detail),
      actor: cleanText(raw.actor),
    };
  }

  function normalizeSteps(raw) {
    if (!Array.isArray(raw)) return [];
    var steps = [];
    raw.forEach(function (item) {
      var step = normalizeStep(item);
      if (step) steps.push(step);
    });
    steps.sort(function (left, right) {
      return left.at - right.at;
    });
    return steps;
  }

  function normalizeDirector(raw) {
    if (!isObject(raw)) return null;
    var status = cleanText(raw.status);
    if (!status || !DIRECTOR_STATUS_LABELS.hasOwnProperty(status)) return null;
    var issues = [];
    if (Array.isArray(raw.issues)) {
      raw.issues.forEach(function (item) {
        if (!isObject(item)) return;
        var label = cleanText(item.label);
        var count = intInRange(item.count, 1, 1000);
        if (!label || count === null) return;
        if (!DIRECTOR_ISSUE_LABELS.hasOwnProperty(label)) return;
        issues.push({ label: label, count: count });
      });
    }
    return {
      status: status,
      model: cleanText(raw.model),
      prompt_version: cleanText(raw.prompt_version),
      requests: intInRange(raw.requests, 0, 1000),
      scenes_reviewed: intInRange(raw.scenes_reviewed, 0, 1000),
      scenes_changed: intInRange(raw.scenes_changed, 0, 1000),
      issues: issues,
      reason: cleanText(raw.reason),
      checked_at: toNumber(raw.checked_at),
    };
  }

  function directorOf(value) {
    if (!isObject(value)) return null;
    return isObject(value.director) ? normalizeDirector(value.director) : null;
  }

  function directorScenesText(director) {
    if (director.scenes_reviewed === null || director.scenes_changed === null) {
      return null;
    }
    return director.scenes_changed + "/" + director.scenes_reviewed;
  }

  // One short badge for the card; null keeps the card exactly as before.
  function directorBadge(job) {
    var director = directorOf(job);
    if (!director) return null;
    var word = DIRECTOR_STATUS_LABELS[director.status] || director.status;
    // Only a changed round has a meaningful changed/reviewed pair; a reverted
    // round keeps the old counts, so the badge does not repeat them.
    var scenes =
      director.status === "changed" ? directorScenesText(director) : null;
    return {
      text: "Director: " + word + (scenes ? " " + scenes : ""),
      tone: DIRECTOR_STATUS_TONES[director.status] || "todo",
    };
  }

  // Detail rows for the Steps tab; [] when the feed has no director block.
  function directorRows(job) {
    var director = directorOf(job);
    if (!director) return [];
    var checkedRow = [
      "Checked",
      director.checked_at === null
        ? "Not recorded yet"
        : formatDateTime(director.checked_at),
    ];
    // A reverted round undid its own changes: the scene counts, issue labels and
    // model describe the render that was thrown away, so the detail block keeps
    // only what is still true (status, reason, time) and matches the card badge.
    if (director.status === "reverted") {
      var revertedRows = [["Status", "Reverted to previous render"]];
      if (director.reason) revertedRows.push(["Reason", director.reason]);
      revertedRows.push(checkedRow);
      return revertedRows;
    }
    var rows = [
      [
        "Status",
        DIRECTOR_STATUS_LABELS[director.status] || director.status,
      ],
    ];
    var scenes = [];
    if (director.scenes_reviewed !== null) {
      scenes.push(director.scenes_reviewed + " reviewed");
    }
    if (director.scenes_changed !== null) {
      scenes.push(director.scenes_changed + " changed");
    }
    if (scenes.length) rows.push(["Scenes", scenes.join(" · ")]);
    var issues = director.issues.map(function (item) {
      var label = DIRECTOR_ISSUE_LABELS[item.label] || item.label;
      return item.count > 1 ? label + " ×" + item.count : label;
    });
    rows.push(["Issues", issues.length ? issues.join(", ") : "None recorded"]);
    if (director.model) rows.push(["Model", director.model]);
    if (director.prompt_version) {
      rows.push(["Prompt version", director.prompt_version]);
    }
    if (director.reason) rows.push(["Reason", director.reason]);
    rows.push(checkedRow);
    return rows;
  }

  function actorLabel(value) {
    var key = cleanText(value);
    if (!key) return null;
    return ACTOR_LABELS[key] || key;
  }

  function stepLabel(step) {
    return STEP_LABELS[step] || step;
  }

  function outcomeWord(outcome) {
    return STEP_OUTCOME_WORDS[outcome] || null;
  }

  function latestStep(job, step) {
    var steps = Array.isArray(job.steps) ? job.steps : [];
    for (var index = steps.length - 1; index >= 0; index -= 1) {
      if (steps[index].step === step) return steps[index];
    }
    return null;
  }

  function gateFor(job, key) {
    return job.gates && isObject(job.gates[key]) ? job.gates[key] : null;
  }

  function normalizeJob(raw, generatedAt) {
    var source = isObject(raw) ? raw : {};
    var state = normalizeState(source.state);
    var stateSince = toNumber(source.state_since);
    var minutes = toNumber(source.minutes_in_state);
    if (minutes === null && stateSince !== null && generatedAt !== null) {
      minutes = Math.max(0, Math.floor((generatedAt - stateSince) / 60));
    }
    if (minutes !== null && minutes < 0) minutes = null;
    var active =
      typeof source.active === "boolean" ? source.active : !isTerminal(state);
    var events = [];
    if (Array.isArray(source.events)) {
      source.events.forEach(function (item) {
        var event = normalizeEvent(item);
        if (event) events.push(event);
      });
      events.sort(function (left, right) {
        return left.at - right.at;
      });
    }
    var approvals = [];
    if (Array.isArray(source.approvals)) {
      source.approvals.forEach(function (item) {
        var approval = normalizeApproval(item);
        if (approval) approvals.push(approval);
      });
    }
    return {
      content_id: source.content_id === null || source.content_id === undefined
        ? ""
        : String(source.content_id),
      card_number:
        source.card_number === null || source.card_number === undefined
          ? null
          : source.card_number,
      title: cleanText(source.title),
      state: state,
      active: active,
      minutes_in_state: minutes,
      step_attempts: Math.max(0, Math.floor(toNumber(source.step_attempts) || 0)),
      stopped: source.stopped === true,
      last_error: cleanText(source.last_error),
      state_since: stateSince,
      created_at: toNumber(source.created_at),
      updated_at: toNumber(source.updated_at),
      actor: cleanText(source.actor),
      script_hash: cleanText(source.script_hash),
      package_hash: cleanText(source.package_hash),
      video_id: cleanText(source.videoId),
      publish_at: toNumber(source.publishAt),
      brand_guard: normalizeGuard(source.brand_guard),
      director: normalizeDirector(source.director),
      gates: normalizeGates(source.gates),
      approvals: approvals,
      publish_link: cleanText(source.publish_link),
      steps: normalizeSteps(source.steps),
      steps_truncated: source.steps_truncated === true,
      events: events,
      events_truncated: source.events_truncated === true,
    };
  }

  function mergeJobs(status, activity, generatedAt) {
    var statusJobs = status && Array.isArray(status.jobs) ? status.jobs : [];
    var activityJobs = activity && Array.isArray(activity.jobs) ? activity.jobs : [];
    var byActivity = {};
    activityJobs.forEach(function (raw) {
      if (isObject(raw) && raw.content_id !== null && raw.content_id !== undefined) {
        byActivity[String(raw.content_id)] = raw;
      }
    });
    var seen = {};
    var merged = [];
    statusJobs.forEach(function (raw) {
      if (!isObject(raw) || raw.content_id === null || raw.content_id === undefined) return;
      var id = String(raw.content_id);
      var detail = byActivity[id] || {};
      seen[id] = true;
      var combined = {};
      Object.keys(detail).forEach(function (key) {
        combined[key] = detail[key];
      });
      Object.keys(raw).forEach(function (key) {
        combined[key] = raw[key];
      });
      if (detail.title !== undefined) combined.title = detail.title;
      if (detail.events !== undefined) combined.events = detail.events;
      if (detail.approvals !== undefined) combined.approvals = detail.approvals;
      if (detail.brand_guard !== undefined) combined.brand_guard = detail.brand_guard;
      if (detail.publish_link !== undefined) combined.publish_link = detail.publish_link;
      if (detail.actor !== undefined) combined.actor = detail.actor;
      if (detail.script_hash !== undefined) combined.script_hash = detail.script_hash;
      if (detail.package_hash !== undefined) combined.package_hash = detail.package_hash;
      if (detail.gates !== undefined) combined.gates = detail.gates;
      if (detail.director !== undefined) combined.director = detail.director;
      if (detail.steps !== undefined) combined.steps = detail.steps;
      if (detail.videoId !== undefined) combined.videoId = detail.videoId;
      if (detail.publishAt !== undefined) combined.publishAt = detail.publishAt;
      if (detail.created_at !== undefined) combined.created_at = detail.created_at;
      if (detail.state_since !== undefined) combined.state_since = detail.state_since;
      if (detail.events_truncated !== undefined) {
        combined.events_truncated = detail.events_truncated;
      }
      if (detail.steps_truncated !== undefined) {
        combined.steps_truncated = detail.steps_truncated;
      }
      if (raw.updated_at === undefined) combined.updated_at = detail.updated_at;
      merged.push(normalizeJob(combined, generatedAt));
    });
    activityJobs.forEach(function (raw) {
      if (!isObject(raw) || raw.content_id === null || raw.content_id === undefined) return;
      var id = String(raw.content_id);
      if (seen[id]) return;
      merged.push(normalizeJob(raw, generatedAt));
    });
    return merged;
  }

  function countStates(jobs) {
    var counts = {};
    STATE_ORDER.forEach(function (state) {
      counts[state] = 0;
    });
    (jobs || []).forEach(function (job) {
      counts[job.state] = (counts[job.state] || 0) + 1;
    });
    return counts;
  }

  function buildModel(payload) {
    var safe = isObject(payload) ? payload : {};
    var status =
      isObject(safe.status) &&
      (Array.isArray(safe.status.jobs) || isObject(safe.status.counts))
        ? safe.status
        : null;
    var activity =
      isObject(safe.activity) && Array.isArray(safe.activity.jobs) ? safe.activity : null;
    var generatedAt =
      toNumber(activity && activity.generated_at);
    if (generatedAt === null) generatedAt = toNumber(status && status.generated_at);
    var problems = [];
    if (Array.isArray(safe.problems)) {
      safe.problems.forEach(function (item) {
        if (!isObject(item)) return;
        problems.push({
          source: cleanText(item.source) || "unknown",
          reason: cleanText(item.reason) || "unknown",
        });
      });
    }
    var jobs = mergeJobs(status, activity, generatedAt);
    return {
      version: toNumber(safe.version),
      ok: safe.ok !== false,
      hasData: Boolean(status || activity),
      hasActivity: Boolean(activity && activity.jobs.length > 0),
      hasJobs: jobs.length > 0,
      generatedAt: generatedAt,
      problems: problems,
      jobs: jobs,
      counts:
        status && isObject(status.counts) ? status.counts : countStates(jobs),
      windowSeconds: toNumber(activity && activity.window_seconds),
      activityTruncated: Boolean(activity && activity.truncated),
    };
  }

  function columnForState(state) {
    for (var index = 0; index < COLUMNS.length; index += 1) {
      if (COLUMNS[index].states.indexOf(state) !== -1) return COLUMNS[index];
    }
    return COLUMNS[0];
  }

  function rejectionFrom(job) {
    var events = Array.isArray(job.events) ? job.events : [];
    for (var index = events.length - 1; index >= 0; index -= 1) {
      if (events[index].to === "rejected") {
        return events[index].from || null;
      }
    }
    return null;
  }

  function stateInfo(job) {
    var source = isObject(job) ? job : {};
    var state = normalizeState(source.state);
    var stepState = state === "rejected" ? rejectionFrom(source) : state;
    var step = null;
    if (stepState !== null && state !== "unknown") {
      var stepIndex = MAIN_STATES.indexOf(stepState);
      if (stepIndex !== -1) step = stepIndex + 1;
    }
    var column = columnForState(state);
    var status;
    var badge;
    if (state === "rejected") {
      status = "bad";
      badge = "Rejected";
    } else if (source.stopped === true) {
      status = "bad";
      badge = "Blocked";
    } else if (source.last_error) {
      status = "bad";
      badge = "Failed";
    } else if (state === "unknown") {
      status = "missing";
      badge = "Unknown";
    } else if (state === "script_review" || state === "package_review") {
      status = "wait";
      badge = "Needs you";
    } else if (state === "queued") {
      status = "ok";
      badge = "Scheduled";
    } else {
      status = "run";
      badge = "Running";
    }
    return {
      state: state,
      label: STATE_LABELS[state] || state,
      column: column.key,
      columnLabel: column.label,
      step: step,
      steps: MAIN_STATES.length,
      lane: status === "bad" || status === "wait" ? "needs" : "flowing",
      status: status,
      badge: badge,
      failed: status === "bad",
      waiting: status === "wait",
      active: state !== "unknown" && source.active !== false,
    };
  }

  function needsAttention(job) {
    return stateInfo(job).lane === "needs";
  }

  function isFailed(job) {
    return stateInfo(job).status === "bad";
  }

  function isWaiting(job) {
    return stateInfo(job).status === "wait";
  }

  function minutesInState(job) {
    var minutes = toNumber(isObject(job) ? job.minutes_in_state : null);
    return minutes === null || minutes < 0 ? null : minutes;
  }

  function isLongInState(job) {
    var minutes = minutesInState(job);
    return minutes !== null && minutes >= LONG_STATE_MINUTES;
  }

  function stateDurationText(job) {
    var minutes = minutesInState(job);
    return formatDuration(minutes === null ? null : minutes * 60);
  }

  function stepText(job) {
    var info = stateInfo(job);
    return info.step === null
      ? "Not recorded yet"
      : info.step + "/" + info.steps + " · " + info.label;
  }

  function titleOf(job) {
    var source = isObject(job) ? job : {};
    if (source.title) return source.title;
    if (source.card_number !== null && source.card_number !== undefined) {
      return "Card #" + source.card_number;
    }
    return "Card title not recorded yet";
  }

  function formatDuration(seconds) {
    if (seconds === null || seconds === undefined) return "Not recorded yet";
    var number = toNumber(seconds);
    if (number === null) return "Not recorded yet";
    var total = Math.max(0, Math.round(number));
    if (total < 60) return "<1m";
    var minutes = Math.floor(total / 60);
    if (minutes < 60) return minutes + "m";
    var hours = Math.floor(minutes / 60);
    var restMinutes = minutes % 60;
    if (hours < 24) return restMinutes ? hours + "h " + restMinutes + "m" : hours + "h";
    var days = Math.floor(hours / 24);
    var restHours = hours % 24;
    return restHours ? days + "d " + restHours + "h" : days + "d";
  }

  function formatDateTime(epoch) {
    var number = toNumber(epoch);
    if (number === null) return "Not recorded yet";
    try {
      return new Date(number * 1000).toLocaleString("en-GB", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch (error) {
      return String(number);
    }
  }

  function formatClock(epoch) {
    var number = toNumber(epoch);
    if (number === null) return "—";
    try {
      return new Date(number * 1000).toLocaleString("en-GB", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch (error) {
      return "—";
    }
  }

  function brandGuardText(guard) {
    var value = normalizeGuard(guard);
    if (!value) return null;
    var parts = [];
    if (value.score !== null) parts.push(value.score + "/5");
    if (value.threshold !== null) parts.push("threshold " + value.threshold + "/5");
    if (value.passed !== null) parts.push(value.passed ? "Passed" : "Failed");
    return parts.length ? parts.join(" · ") : null;
  }

  function brandGuardState(guard) {
    var value = normalizeGuard(guard);
    if (!value) return null;
    if (value.passed !== null) return value.passed ? "passed" : "failed";
    if (value.score !== null && value.threshold !== null) {
      return value.score >= value.threshold ? "passed" : "failed";
    }
    return null;
  }

  var GATE_STEPS = {
    fact_check: 2,
    brand_guard: 2,
    frame_review: 5,
    package_qa: 5,
    script_approval: 3,
    package_approval: 7,
  };

  function eventsReached(job, state) {
    var events = Array.isArray(job.events) ? job.events : [];
    for (var index = 0; index < events.length; index += 1) {
      if (events[index].from === state || events[index].to === state) return true;
    }
    return false;
  }

  function approvalRecorded(approval) {
    return Boolean(
      approval &&
        (approval.state !== null ||
          approval.sent_at !== null ||
          approval.decided_at !== null),
    );
  }

  // Whether the card is far enough along for this gate. Null means the
  // recorded history cannot prove either way, so the row stays unrecorded.
  function gateReached(job, gate) {
    var info = stateInfo(job);
    if (gate === "brand_guard") {
      if (normalizeGuard(job.brand_guard)) return true;
      if (eventsReached(job, "text_done")) return true;
    } else if (gate === "fact_check") {
      if (eventsReached(job, "text_done")) return true;
    } else if (gate === "frame_review" || gate === "package_qa") {
      if (eventsReached(job, "rendered") || eventsReached(job, "packaged")) return true;
    } else {
      var kind = gate === "script_approval" ? "script" : "package";
      if (approvalRecorded(approvalFor(job, kind))) return true;
      var state = gate === "script_approval" ? "script_review" : "package_review";
      if (eventsReached(job, state)) return true;
    }
    if (info.step !== null) return info.step >= GATE_STEPS[gate];
    return null;
  }

  function approvalFor(job, kind) {
    var approvals = Array.isArray(job.approvals) ? job.approvals : [];
    for (var index = 0; index < approvals.length; index += 1) {
      if (approvals[index].kind === kind) return approvals[index];
    }
    return null;
  }

  function approvalRow(job, kind, label, rule) {
    var row = {
      key: kind === "script" ? "script_approval" : "package_approval",
      label: label,
      rule: rule,
      state: "not_recorded",
      result: "Not recorded yet",
    };
    var approval = approvalFor(job, kind);
    if (!approval || !approval.state) {
      if (gateReached(job, row.key) === false) {
        row.state = "not_reached";
        row.result = "Not reached";
      }
      return row;
    }
    var waited =
      approval.wait_seconds !== null
        ? " · waited " + formatDuration(approval.wait_seconds)
        : "";
    if (approval.state === "pending") {
      row.state = "waiting";
      row.result =
        "Waiting for the Director" +
        (approval.sent_at !== null ? " · sent " + formatDateTime(approval.sent_at) : "");
    } else if (approval.state === "approved") {
      row.state = "passed";
      row.result = "Approved" + waited;
    } else if (approval.state === "rejected") {
      row.state = "failed";
      row.result = "Rejected" + waited;
    } else if (approval.state === "expired") {
      row.state = "failed";
      row.result = "Expired without a decision";
    }
    return row;
  }

  function gateRow(job, key, label, rule) {
    var gate = gateFor(job, key);
    var row = {
      key: key,
      label: label,
      rule: rule,
      state: "not_recorded",
      result: "Not recorded yet",
    };
    if (gate && gate.recorded && gate.outcome) {
      var state =
        gate.outcome === "passed"
          ? "passed"
          : gate.outcome === "failed"
            ? "failed"
            : gate.outcome === "skipped"
              ? "skipped"
              : "not_recorded";
      var head =
        state === "passed"
          ? "Passed"
          : state === "failed"
            ? "Failed"
            : state === "skipped"
              ? "Skipped"
              : "Recorded";
      var parts = [head];
      if (gate.detail) parts.push(gate.detail);
      if (gate.attempt !== null && gate.attempt > 1) {
        parts.push("attempt " + gate.attempt);
      }
      row.state = state;
      row.result = parts.join(" · ");
      return row;
    }
    if (gateReached(job, key) === false) {
      row.state = "not_reached";
      row.result = "Not reached";
    }
    return row;
  }

  function checkRows(job) {
    var guardText = brandGuardText(job.brand_guard);
    var guardState = brandGuardState(job.brand_guard);
    var guardReached = gateReached(job, "brand_guard");
    var guardRowState = guardState
      ? guardState
      : guardReached === false
        ? "not_reached"
        : "not_recorded";
    var guardRowResult =
      guardText || (guardReached === false ? "Not reached" : "Not recorded yet");
    return [
      gateRow(
        job,
        "fact_check",
        "Fact check",
        "Every claim has at least two independent sources",
      ),
      {
        key: "brand_guard",
        label: "Brand Guard",
        rule: "Score at or above the threshold (1–5 scale)",
        state: guardRowState,
        result: guardRowResult,
      },
      gateRow(
        job,
        "frame_review",
        "Frame review",
        "Visuals appear on the matching narration line",
      ),
      gateRow(
        job,
        "package_qa",
        "Package QA",
        "AI label, image and music licences, pinned hashes",
      ),
      approvalRow(
        job,
        "script",
        "Script approval",
        "Director approves the script in the #duyệt topic",
      ),
      approvalRow(
        job,
        "package",
        "Package approval",
        "Director approves the package in the #duyệt topic",
      ),
    ];
  }

  function makeSegment(job, state, start, end) {
    var currentState = normalizeState(job.state);
    var isCurrent = state === currentState;
    var waiting = state === "script_review" || state === "package_review";
    var status = "ok";
    if (state === "rejected") status = "bad";
    if (waiting) status = "wait";
    if (isCurrent) status = stateInfo(job).status;
    return {
      state: state,
      label: STATE_LABELS[state] || state,
      start: start,
      end: end,
      seconds: Math.max(0, end - start),
      waiting: waiting,
      current: isCurrent,
      status: status,
    };
  }

  function timelineSegments(job, now) {
    var source = isObject(job) ? job : {};
    var events = Array.isArray(source.events) ? source.events.slice() : [];
    events.sort(function (left, right) {
      return left.at - right.at;
    });
    var created = toNumber(source.created_at);
    var cursor = created;
    if (cursor === null && events.length) cursor = events[0].at;
    var end = toNumber(now);
    if (end === null) end = toNumber(source.updated_at);
    if (end === null) end = cursor;
    if (cursor === null || end === null) return [];
    var state = events.length ? events[0].from || "new" : normalizeState(source.state);
    var segments = [];
    events.forEach(function (event) {
      if (event.at === null) return;
      if (event.at > cursor) {
        segments.push(makeSegment(source, state, cursor, event.at));
        cursor = event.at;
      }
      if (event.to) state = event.to;
      if (event.at > cursor) cursor = event.at;
    });
    if (end > cursor) {
      segments.push(makeSegment(source, normalizeState(source.state), cursor, end));
    }
    if (!segments.length) {
      segments.push(
        makeSegment(source, normalizeState(source.state), cursor, Math.max(end, cursor + 1)),
      );
    }
    return segments;
  }

  function timelineSummary(job, now) {
    var segments = timelineSegments(job, now);
    var waitSeconds = 0;
    var workSeconds = 0;
    segments.forEach(function (segment) {
      if (segment.waiting) waitSeconds += segment.seconds;
      else workSeconds += segment.seconds;
    });
    var totalSeconds = waitSeconds + workSeconds;
    return {
      segments: segments,
      workSeconds: workSeconds,
      waitSeconds: waitSeconds,
      totalSeconds: totalSeconds,
      waitPct: totalSeconds > 0 ? Math.round((waitSeconds / totalSeconds) * 100) : null,
    };
  }

  function medianOf(values) {
    if (!values.length) return null;
    var sorted = values.slice().sort(function (left, right) {
      return left - right;
    });
    var middle = Math.floor(sorted.length / 2);
    if (sorted.length % 2 === 1) return sorted[middle];
    return Math.round((sorted[middle - 1] + sorted[middle]) / 2);
  }

  function jobHasActivity(job) {
    return (
      toNumber(job.created_at) !== null ||
      toNumber(job.state_since) !== null ||
      Boolean(job.publish_link) ||
      (Array.isArray(job.approvals) && job.approvals.length > 0)
    );
  }

  function metrics(jobs, generatedAt, stateCounts, hasActivity) {
    var list = Array.isArray(jobs) ? jobs : [];
    var counts = isObject(stateCounts) ? stateCounts : null;
    var activityBacked =
      hasActivity === false ? false : hasActivity === true ? true : list.some(jobHasActivity);
    function stateCount(state) {
      if (counts) {
        var counted = toNumber(counts[state]);
        if (counted !== null) return Math.max(0, Math.floor(counted));
      }
      return list.filter(function (job) {
        return job.state === state;
      }).length;
    }
    var completed = list.filter(function (job) {
      return job.state === "queued" || job.state === "rejected";
    });
    var cycles = [];
    completed.forEach(function (job) {
      var start = toNumber(job.created_at);
      var end = toNumber(job.updated_at);
      if (start !== null && end !== null) cycles.push(Math.max(0, end - start));
    });
    var medianCycle = medianOf(cycles);
    var waits = [];
    completed.forEach(function (job) {
      (job.approvals || []).forEach(function (approval) {
        var wait = toNumber(approval.wait_seconds);
        if (wait !== null && wait >= 0) waits.push(wait);
      });
    });
    var waitTotal = waits.reduce(function (total, value) {
      return total + value;
    }, 0);
    var cycleTotal = cycles.reduce(function (total, value) {
      return total + value;
    }, 0);
    var waitPct =
      cycleTotal > 0 ? Math.min(100, Math.round((waitTotal / cycleTotal) * 100)) : null;
    var published;
    var needsYou;
    var approvalsWaiting;
    var failures;
    var running;
    if (activityBacked) {
      published = list.filter(function (job) {
        return job.state === "queued" && Boolean(job.publish_link);
      }).length;
      var needs = list.filter(needsAttention);
      needsYou = needs.length;
      approvalsWaiting = needs.filter(isWaiting).length;
      failures = needs.filter(isFailed).length;
      running = list.filter(function (job) {
        return stateInfo(job).active && !needsAttention(job);
      }).length;
    } else {
      // The status snapshot has no publish links, and its counts are all-time:
      // terminal jobs drop off the board, so 7-day KPIs cannot be claimed.
      published = null;
      failures = null;
      needsYou = null;
      var waitingStates = ["script_review", "package_review"];
      var waitingFromCounts = stateCount("script_review") + stateCount("package_review");
      var failedWaiting = list.filter(function (job) {
        return waitingStates.indexOf(job.state) !== -1 && isFailed(job);
      }).length;
      approvalsWaiting = list.length
        ? Math.max(0, waitingFromCounts - failedWaiting)
        : null;
      var activeStates = ["new", "text_done", "rendering", "rendered", "packaged"];
      var activeCount = activeStates.reduce(function (total, state) {
        return total + stateCount(state);
      }, 0);
      var failedActive = list.filter(function (job) {
        return activeStates.indexOf(job.state) !== -1 && isFailed(job);
      }).length;
      running = list.length ? Math.max(0, activeCount - failedActive) : null;
    }
    var totalCards = list.length;
    if (!totalCards && counts) {
      Object.keys(counts).forEach(function (key) {
        var counted = toNumber(counts[key]);
        if (counted !== null) totalCards += Math.max(0, Math.floor(counted));
      });
    }
    return {
      published7d: published,
      medianCycleSeconds: medianCycle,
      waitPct: waitPct,
      needsYou: needsYou,
      approvalsWaiting: approvalsWaiting,
      failures: failures,
      running: running,
      items: [
        {
          key: "published",
          label: "Published · 7d",
          value: published !== null ? String(published) : "Not recorded yet",
          detail: activityBacked
            ? published
              ? published + " with a live publish link"
              : "No live publish links in the feed yet"
            : "Publish links and dates are not in the status snapshot",
          tone: published !== null ? "ok" : "missing",
        },
        {
          key: "cycle",
          label: "Median cycle time",
          value: medianCycle !== null ? formatDuration(medianCycle) : "—",
          detail:
            waitPct !== null
              ? waitPct + "% waiting for approval"
              : "Approval wait not recorded yet",
          tone: "wait",
        },
        {
          key: "needs",
          label: "Needs you",
          value: needsYou !== null ? String(needsYou) : "Not recorded yet",
          detail:
            failures !== null
              ? approvalsWaiting + " approvals · " + failures + " failures"
              : approvalsWaiting !== null
                ? approvalsWaiting + " approvals · failures Not recorded yet"
                : "No cards to count in the status snapshot",
          tone: needsYou !== null ? "bad" : "missing",
        },
        {
          key: "running",
          label: "Running",
          value: running !== null ? String(running) : "—",
          detail:
            running !== null
              ? running + " of " + totalCards + " cards active"
              : "No cards to count in the status snapshot",
          tone: running !== null ? "run" : "missing",
        },
      ],
    };
  }

  function matchesSearch(job, query) {
    var needle = String(query || "").trim().toLowerCase();
    if (!needle) return true;
    var title = titleOf(job);
    var haystack = [
      title,
      job.content_id,
      job.card_number !== null && job.card_number !== undefined ? job.card_number : "",
      job.card_number !== null && job.card_number !== undefined ? "#" + job.card_number : "",
      STATE_LABELS[job.state] || "",
    ]
      .join(" ")
      .toLowerCase();
    return haystack.indexOf(needle) !== -1;
  }

  function filterJobs(jobs, filters) {
    var options = isObject(filters) ? filters : {};
    var query = String(options.query || "").trim();
    return (Array.isArray(jobs) ? jobs : []).filter(function (job) {
      if (options.needsMe && !needsAttention(job)) return false;
      if (options.failedOnly && !isFailed(job)) return false;
      if (query && !matchesSearch(job, query)) return false;
      return true;
    });
  }

  function boardView(jobs, filters) {
    var all = Array.isArray(jobs) ? jobs : [];
    var list = filterJobs(all, filters);
    var columns = COLUMNS.filter(function (column) {
      if (column.key !== "unknown") return true;
      return all.some(function (job) {
        return job.state === "unknown";
      });
    });
    return columns.map(function (column) {
      var lanes = { needs: [], flowing: [] };
      list.forEach(function (job) {
        if (column.states.indexOf(job.state) === -1) return;
        var lane = stateInfo(job).lane;
        lanes[lane].push(job);
      });
      function oldestFirst(left, right) {
        return (minutesInState(right) || 0) - (minutesInState(left) || 0);
      }
      lanes.needs.sort(oldestFirst);
      lanes.flowing.sort(oldestFirst);
      var total = lanes.needs.length + lanes.flowing.length;
      var wipTotal = 0;
      all.forEach(function (job) {
        if (column.states.indexOf(job.state) !== -1) wipTotal += 1;
      });
      var wip = WIP_LIMITS.hasOwnProperty(column.key) ? WIP_LIMITS[column.key] : null;
      return {
        key: column.key,
        label: column.label,
        states: column.states,
        needs: lanes.needs,
        flowing: lanes.flowing,
        total: total,
        wipTotal: wipTotal,
        wip: wip,
        over: wip !== null && wipTotal > wip,
      };
    });
  }

  function actorForEvent(event) {
    var key = (event.from || "new") + "->" + (event.to || "new");
    var actors = {
      "new->new": "Hermes",
      "new->text_done": "Copywriter",
      "text_done->script_review": "Ops",
      "script_review->rendering": "Director",
      "script_review->text_done": "Director",
      "rendering->rendered": "Video Factory",
      "rendered->packaged": "Ops",
      "packaged->package_review": "Ops",
      "package_review->queued": "Publisher",
      "script_review->rejected": "Director",
      "new->rejected": "Director",
    };
    return actors[key] || "Ops";
  }

  function evidenceForEvent(job, event) {
    if (event.to === "queued" && job.video_id) return job.video_id;
    if (event.to === "packaged") return job.package_hash || null;
    if (event.to === "rendered") return job.script_hash || null;
    return null;
  }

  function evidenceForStep(job, step) {
    if (step === "package_qa" || step === "frame_review") {
      return job.package_hash || null;
    }
    return job.script_hash || null;
  }

  function auditRows(job) {
    var rows = [];
    (job.events || []).forEach(function (event) {
      var action =
        event.from && event.to
          ? (STATE_LABELS[event.from] || event.from) +
            " → " +
            (STATE_LABELS[event.to] || event.to)
          : "Card created";
      rows.push({
        key: "event-" + (event.id !== null ? event.id : event.at),
        at: event.at,
        actor: actorLabel(event.actor) || actorForEvent(event),
        action: action,
        result: event.to === "rejected" ? "Rejected" : event.to === "queued" ? "Scheduled" : "Recorded",
        note: event.note,
        evidence: evidenceForEvent(job, event) || "Not recorded yet",
      });
    });
    (job.steps || []).forEach(function (step) {
      var word = outcomeWord(step.outcome);
      rows.push({
        key: "step-" + (step.id !== null ? step.id : step.at + "-" + step.step),
        at: step.at,
        actor: actorLabel(step.actor) || "Ops",
        action: stepLabel(step.step) + (word ? " · " + word.toLowerCase() : ""),
        result: word || "Recorded",
        note: step.detail,
        evidence: evidenceForStep(job, step.step) || "Not recorded yet",
      });
    });
    (job.approvals || []).forEach(function (approval) {
      if (!approval.state) return;
      var at = approval.decided_at !== null ? approval.decided_at : approval.sent_at;
      if (at === null) return;
      var label = approval.kind === "script" ? "Script approval" : "Package approval";
      rows.push({
        key: "approval-" + (approval.kind || "unknown"),
        at: at,
        actor: "Director",
        action: label + " · " + approval.state,
        result:
          approval.state === "approved"
            ? "Passed"
            : approval.state === "rejected"
              ? "Failed"
              : approval.state === "pending"
                ? "Waiting"
                : "Recorded",
        note:
          approval.wait_seconds !== null
            ? "Waited " + formatDuration(approval.wait_seconds)
            : null,
        evidence:
          (approval.kind === "script" ? job.script_hash : job.package_hash) ||
          "Not recorded yet",
      });
    });
    var guard = brandGuardText(job.brand_guard);
    if (guard) {
      rows.push({
        key: "brand-guard",
        at: job.updated_at,
        actor: "Ops",
        action: "Brand Guard scored the script",
        result: guard,
        note: null,
        evidence: job.script_hash || "Not recorded yet",
      });
    }
    rows.sort(function (left, right) {
      return (right.at || 0) - (left.at || 0);
    });
    return rows;
  }

  function flowNodes(job) {
    var info = stateInfo(job);
    var current = info.step - 1;
    var nodes = [
      { key: "writing", kind: "step", title: "Writing", actor: "Copywriter", range: [0, 0] },
      {
        key: "brand_guard",
        kind: "decision",
        title: "Brand Guard",
        actor: "Ops",
        question: "Brand Guard passes?",
        fail: "Blocked",
        range: [1, 1],
      },
      {
        key: "script_approval",
        kind: "decision",
        title: "Script approval",
        actor: "Director",
        question: "Director approves the script?",
        fail: "Rejected",
        range: [2, 2],
      },
      { key: "producing", kind: "step", title: "Producing", actor: "Video Factory", range: [3, 3] },
      { key: "packaging", kind: "step", title: "Packaging", actor: "Ops", range: [4, 5] },
      {
        key: "package_approval",
        kind: "decision",
        title: "Package approval",
        actor: "Director",
        question: "Director approves the package?",
        fail: "Rejected",
        range: [6, 6],
      },
      { key: "scheduled", kind: "step", title: "Scheduled", actor: "Publisher", range: [7, 7] },
    ];
    nodes.forEach(function (node) {
      if (current < node.range[0]) node.status = "todo";
      else if (current > node.range[1]) node.status = "ok";
      else if (info.status === "bad") node.status = "bad";
      else if (info.status === "wait") node.status = "wait";
      else node.status = "run";
    });
    return nodes;
  }

  function stepStatusFor(job, state) {
    var info = stateInfo(job);
    var current = info.step - 1;
    if (state === "published") return job.publish_link ? "ok" : "todo";
    var index = MAIN_STATES.indexOf(state);
    if (index === -1) return "missing";
    if (current > index) return "ok";
    if (current === index) return info.status;
    return "todo";
  }

  function stepGroups(job, now) {
    var summary = timelineSummary(job, now);
    function durationFor(states) {
      var total = 0;
      var found = false;
      summary.segments.forEach(function (segment) {
        if (states.indexOf(segment.state) !== -1) {
          total += segment.seconds;
          found = true;
        }
      });
      return found ? formatDuration(total) : null;
    }
    function substepStatus(substep) {
      if (!substep) return "missing";
      if (substep.outcome === "ok") return "ok";
      if (substep.outcome === "failed") return "bad";
      if (substep.outcome === "started") return "run";
      return "missing";
    }
    function substepNote(substep) {
      if (!substep) return "Not recorded yet";
      var parts = [outcomeWord(substep.outcome) || "Recorded"];
      if (substep.detail) parts.push(substep.detail);
      if (substep.attempt !== null && substep.attempt > 1) {
        parts.push("attempt " + substep.attempt);
      }
      return parts.join(" · ");
    }
    function row(label, state, note, states, stepName) {
      var substep = stepName ? latestStep(job, stepName) : null;
      return {
        key: label.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
        label: label,
        status: stepName
          ? substepStatus(substep)
          : state
            ? stepStatusFor(job, state)
            : "missing",
        note: stepName ? substepNote(substep) : note || null,
        duration: states ? durationFor(states) : null,
      };
    }
    return [
      {
        key: "intake",
        title: "Intake",
        rows: [
          row("Card on the board", "new", null, ["new"]),
          row("Issue recorded", null, "Not recorded yet"),
        ],
      },
      {
        key: "script",
        title: "Script",
        rows: [
          row("Writing", "new", null, ["new"]),
          row("Fact check", null, null, null, "factcheck"),
          row("Brand Guard", "text_done", null, ["text_done"]),
        ],
      },
      {
        key: "script_approval",
        title: "Script approval",
        rows: [row("Director approval", "script_review", null, ["script_review"])],
      },
      {
        key: "production",
        title: "Production",
        rows: [
          row("Producing", "rendering", null, ["rendering"]),
          row("Voice-over", null, null, null, "voice"),
          row("Images + motion", null, null, null, "motion"),
          row("Frame review", null, null, null, "frame_review"),
          row("Edit direction", null, null, null, "render_director"),
          row("Render video", null, null, null, "render"),
        ],
      },
      {
        key: "packaging",
        title: "Packaging",
        rows: [
          row("Packaging", "packaged", null, ["rendered", "packaged"]),
          row("Package QA", null, null, null, "package_qa"),
        ],
      },
      {
        key: "package_approval",
        title: "Package approval",
        rows: [row("Director approval", "package_review", null, ["package_review"])],
      },
      {
        key: "release",
        title: "Release",
        rows: [
          row("Scheduled", "queued", null, ["queued"]),
          row("Published", "published", job.publish_link ? null : "Not recorded yet", null),
        ],
      },
    ];
  }

  function stateMachineNodes(job) {
    var info = stateInfo(job);
    var current = info.step - 1;
    return MAIN_STATES.map(function (state, index) {
      var status = index < current ? "ok" : index > current ? "todo" : info.status;
      return {
        state: state,
        index: index,
        label: STATE_LABELS[state],
        status: status,
        current: index === current,
      };
    });
  }

  function sequenceRows(job) {
    var routes = {
      "new->text_done": ["Ops", "AI staff", "Writes the script"],
      "text_done->script_review": ["Ops", "Director", "Sends script approval"],
      "script_review->rendering": ["Director", "Ops", "Approves the script"],
      "script_review->text_done": ["Director", "Ops", "Requests a rewrite"],
      "rendering->rendered": ["Video Factory", "Ops", "Renders the video"],
      "rendered->packaged": ["Ops", "Video Factory", "Builds the package"],
      "packaged->package_review": ["Ops", "Director", "Sends package approval"],
      "package_review->queued": ["Director", "Publisher", "Approves and schedules"],
      "script_review->rejected": ["Director", "Ops", "Rejects the script"],
      "new->rejected": ["Director", "Ops", "Rejects the card"],
    };
    var rows = [];
    (job.events || []).forEach(function (event) {
      var key = (event.from || "new") + "->" + (event.to || "new");
      var route = routes[key];
      if (!route) return;
      rows.push({
        from: route[0],
        to: route[1],
        label: route[2] + (event.note ? ": " + event.note : ""),
        status: event.to === "rejected" ? "bad" : "ok",
      });
    });
    (job.approvals || []).forEach(function (approval) {
      if (!approval.state) return;
      rows.push({
        from: "Director",
        to: approval.kind === "script" ? "Ops" : "Publisher",
        label:
          (approval.kind === "script" ? "Script" : "Package") +
          " approval is " +
          approval.state,
        status:
          approval.state === "approved"
            ? "ok"
            : approval.state === "rejected"
              ? "bad"
              : "wait",
      });
    });
    return rows;
  }

  var DRAWER_DEFAULT_WIDTH = 680;
  var DRAWER_MIN_WIDTH = 420;
  var DRAWER_STORAGE_KEY = "marketing-pipeline.drawerWidth";

  // Width of the detail drawer: at least readable, never wider than the viewport
  // minus a strip of board on wide screens; full width on small screens.
  function clampDrawerWidth(value, viewport) {
    var width = typeof value === "number" && isFinite(value) ? value : DRAWER_DEFAULT_WIDTH;
    var view = typeof viewport === "number" && isFinite(viewport) && viewport > 0 ? viewport : width;
    var max = view <= 760 ? view : view - 80;
    var min = Math.min(DRAWER_MIN_WIDTH, max);
    return Math.round(Math.max(min, Math.min(width, max)));
  }

  var MODEL = {
    DRAWER_DEFAULT_WIDTH: DRAWER_DEFAULT_WIDTH,
    clampDrawerWidth: clampDrawerWidth,
    EMPTY_MESSAGE: EMPTY_MESSAGE,
    LONG_STATE_MINUTES: LONG_STATE_MINUTES,
    MAIN_STATES: MAIN_STATES,
    STATE_ORDER: STATE_ORDER,
    STATE_LABELS: STATE_LABELS,
    COLUMNS: COLUMNS,
    WIP_LIMITS: WIP_LIMITS,
    SEQUENCE_ACTORS: SEQUENCE_ACTORS,
    buildModel: buildModel,
    stateInfo: stateInfo,
    stateLabel: function (state) {
      return STATE_LABELS[normalizeState(state)] || state;
    },
    needsAttention: needsAttention,
    isFailed: isFailed,
    isWaiting: isWaiting,
    minutesInState: minutesInState,
    isLongInState: isLongInState,
    stateDurationText: stateDurationText,
    stepText: stepText,
    titleOf: titleOf,
    formatDuration: formatDuration,
    formatDateTime: formatDateTime,
    actorLabel: actorLabel,
    stepLabel: stepLabel,
    latestStep: latestStep,
    brandGuardText: brandGuardText,
    brandGuardState: brandGuardState,
    normalizeDirector: normalizeDirector,
    directorBadge: directorBadge,
    directorRows: directorRows,
    DIRECTOR_ISSUE_LABELS: DIRECTOR_ISSUE_LABELS,
    DIRECTOR_STATUS_LABELS: DIRECTOR_STATUS_LABELS,
    checkRows: checkRows,
    timelineSegments: timelineSegments,
    timelineSummary: timelineSummary,
    metrics: metrics,
    matchesSearch: matchesSearch,
    filterJobs: filterJobs,
    boardView: boardView,
    auditRows: auditRows,
    flowNodes: flowNodes,
    stepGroups: stepGroups,
    stateMachineNodes: stateMachineNodes,
    sequenceRows: sequenceRows,
    columnForState: columnForState,
  };

  globalThis.__MARKETING_PIPELINE_MODEL__ = MODEL;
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
  var Badge = components.Badge || "span";
  var Input = components.Input || "input";
  var TONE = {
    ok: "var(--color-success, #4fc38a)",
    run: "var(--color-primary, #6aa8f0)",
    wait: "var(--color-warning, #e6b450)",
    bad: "var(--color-destructive, #f0726a)",
    todo: "var(--color-border, #2a564d)",
    missing: "var(--color-muted-foreground, #8fa69c)",
  };

  function h() {
    return React.createElement.apply(React, arguments);
  }

  function statusStyle(status) {
    return { color: TONE[status] || TONE.todo };
  }

  function toneFill(status) {
    return { fill: TONE[status] || TONE.todo };
  }

  function toneStroke(status) {
    return { stroke: TONE[status] || TONE.todo };
  }

  function statusBadgeClass(status) {
    return "mp-badge mp-badge-" + (status === "passed" ? "ok" : status === "failed" ? "bad" : status === "waiting" ? "wait" : "todo");
  }

  function checkBadgeLabel(state) {
    if (state === "passed") return "Passed";
    if (state === "failed") return "Failed";
    if (state === "waiting") return "Waiting";
    if (state === "skipped") return "Skipped";
    if (state === "not_reached") return "Not reached";
    return "Not recorded";
  }

  function StepBar(props) {
    var info = MODEL.stateInfo(props.job);
    var segments = [];
    for (var index = 0; index < MODEL.MAIN_STATES.length; index += 1) {
      var status = index < info.step - 1 ? "ok" : index === info.step - 1 ? info.status : "todo";
      segments.push(
        h("i", {
          key: index,
          className: "mp-seg mp-seg-" + status,
          "aria-hidden": "true",
        }),
      );
    }
    return h(
      "div",
      {
        className: "mp-track",
        "aria-label":
          info.step === null
            ? "Step not recorded yet"
            : info.step + " of " + info.steps + " states passed",
      },
      segments,
    );
  }

  function CardView(props) {
    var job = props.job;
    var info = MODEL.stateInfo(job);
    var long = MODEL.isLongInState(job);
    var actor = MODEL.actorLabel(job.actor);
    var directorTag = MODEL.directorBadge(job);
    return h(
      "button",
      {
        type: "button",
        className: "mp-card" + (props.selected ? " mp-card-selected" : ""),
        "aria-current": props.selected ? "true" : undefined,
        onClick: function () {
          props.onSelect(job.content_id);
        },
      },
      h(
        "div",
        { className: "mp-card-top" },
        h(
          "span",
          { className: "mp-mono" },
          job.card_number !== null ? "#" + job.card_number : job.content_id,
        ),
        h("span", { className: "mp-muted mp-card-id" }, job.content_id),
        h("span", { className: "mp-badge mp-badge-" + info.status }, info.badge),
      ),
      h("div", { className: "mp-card-title" }, MODEL.titleOf(job)),
      directorTag
        ? h(
            "span",
            {
              className:
                "mp-badge mp-badge-" +
                directorTag.tone +
                " mp-card-director",
              title: "Render Director result",
            },
            directorTag.text,
          )
        : null,
      h(StepBar, { job: job }),
      h(
        "div",
        { className: "mp-card-foot" },
        h("span", { className: "mp-step-label" }, info.label + (actor ? " · " + actor : "")),
        h(
          "span",
          {
            className: "mp-age mp-mono" + (long ? " mp-age-late" : ""),
            title: "Time in the current state",
          },
          MODEL.stateDurationText(job),
        ),
      ),
    );
  }

  function MetricStrip(props) {
    return h(
      "div",
      { className: "mp-metrics", role: "list" },
      props.items.map(function (item) {
        return h(
          "div",
          { key: item.key, className: "mp-metric", role: "listitem" },
          h("span", { className: "mp-metric-label" }, item.label),
          h("span", { className: "mp-metric-value mp-mono" }, item.value),
          h("span", { className: "mp-metric-detail", style: statusStyle(item.tone) }, item.detail),
        );
      }),
    );
  }

  function ProblemsNotice(props) {
    if (!props.problems || !props.problems.length) return null;
    return h(
      "div",
      { className: "mp-notice", role: "status" },
      "Some feed data could not be read: " +
        props.problems
          .map(function (problem) {
            return problem.source + " (" + problem.reason + ")";
          })
          .join(", ") +
        ". The rest of the tab still reads the available data.",
    );
  }

  function EmptyState(props) {
    return h(
      Card,
      { className: "mp-empty" },
      h(
        CardContent,
        { className: "mp-empty-body" },
        h("h2", { className: "mp-empty-title" }, MODEL.EMPTY_MESSAGE),
        h(
          "p",
          { className: "mp-muted" },
          "The Dispatcher writes the pipeline snapshot and step log to the ops-status volume. This tab only reads them.",
        ),
        props.error
          ? h("p", { className: "mp-muted" }, "Request failed: " + props.error)
          : null,
        h(
          "button",
          {
            type: "button",
            className: "mp-chip",
            onClick: props.onRetry,
          },
          "Check again",
        ),
      ),
    );
  }

  function Board(props) {
    var lanes = [
      {
        key: "needs",
        title: "Needs you",
        tag: "failed or awaiting approval, oldest first",
        dot: "bad",
      },
      {
        key: "flowing",
        title: "Flowing",
        tag: "Ops is handling it, nothing to do",
        dot: "ok",
      },
    ];
    var children = [];
    props.board.forEach(function (column) {
      children.push(
        h(
          "div",
          { key: "head-" + column.key, className: "mp-colhead" },
          h("b", null, column.label),
          h("span", { className: "mp-count mp-mono" }, String(column.total)),
          column.wip !== null && column.wip !== undefined
            ? h(
                "span",
                {
                  className: "mp-wip mp-mono" + (column.over ? " mp-wip-over" : ""),
                  title: "Work-in-progress limit",
                },
                column.wipTotal + "/" + column.wip,
              )
            : null,
        ),
      );
    });
    lanes.forEach(function (lane) {
      children.push(
        h(
          "div",
          { key: "lane-" + lane.key, className: "mp-lanehead" },
          h("span", { className: "mp-dot mp-dot-" + lane.dot, "aria-hidden": "true" }),
          lane.title,
          h("span", { className: "mp-lane-tag" }, "· " + lane.tag),
        ),
      );
      props.board.forEach(function (column) {
        var cards = column[lane.key];
        children.push(
          h(
            "div",
            {
              key: "cell-" + lane.key + "-" + column.key,
              className: "mp-cell" + (lane.key === "needs" ? " mp-cell-needs" : ""),
            },
            cards.length
              ? cards.map(function (job) {
                  return h(CardView, {
                    key: job.content_id,
                    job: job,
                    selected: props.selectedId === job.content_id,
                    onSelect: props.onSelect,
                  });
                })
              : lane.key === "flowing"
                ? h("span", { className: "mp-empty-cell" }, "—")
                : null,
          ),
        );
      });
    });
    return h(
      "div",
      { className: "mp-boardwrap" },
      h(
        "div",
        {
          className: "mp-board",
          style: {
            gridTemplateColumns:
              "repeat(" + props.board.length + ", minmax(192px, 1fr))",
            minWidth: props.board.length * 200 + "px",
          },
        },
        children,
      ),
    );
  }

  function SvgText(props) {
    return h(
      "text",
      {
        x: props.x,
        y: props.y,
        textAnchor: props.anchor || "middle",
        fontSize: props.size || 11.5,
        fontWeight: props.weight || 500,
        style: props.color ? { fill: props.color } : undefined,
      },
      props.children,
    );
  }

  function FlowTab(props) {
    var job = props.job;
    var nodes = MODEL.flowNodes(job);
    var nodeW = 206;
    var decisionW = 250;
    var stepH = 46;
    var decisionH = 68;
    var gap = 28;
    var centerX = 164;
    var startY = 46;
    var y = startY;
    var boxes = nodes.map(function (node) {
      var height = node.kind === "decision" ? decisionH : stepH;
      var width = node.kind === "decision" ? decisionW : nodeW;
      var box = {
        node: node,
        x: centerX - width / 2,
        y: y,
        width: width,
        height: height,
      };
      y += height + gap;
      return box;
    });
    var width = 610;
    var height = y + 6;
    var body = [];
    body.push(
      h(
        "defs",
        { key: "defs" },
        h(
          "marker",
          {
            id: "mp-flow-arrow",
            viewBox: "0 0 10 10",
            refX: 9,
            refY: 5,
            markerWidth: 7,
            markerHeight: 7,
            orient: "auto",
          },
          h("path", { d: "M0,0L10,5L0,10z", style: toneFill("missing") }),
        ),
      ),
    );
    body.push(
      h("rect", {
        key: "start",
        x: centerX - 72,
        y: 8,
        width: 144,
        height: 26,
        rx: 13,
        className: "mp-svg-node",
        style: toneStroke("ok"),
        strokeWidth: 1.5,
      }),
      h(SvgText, { key: "start-label", x: centerX, y: 25, weight: 600, size: 11.5 }, "Card moved to Ready"),
    );
    for (var index = 0; index < boxes.length; index += 1) {
      var box = boxes[index];
      var previous = index === 0 ? null : boxes[index - 1];
      var lineStart = previous ? previous.y + previous.height : 34;
      var passed = box.node.status !== "todo";
      body.push(
        h("line", {
          key: "link-" + index,
          x1: centerX,
          y1: lineStart,
          x2: centerX,
          y2: box.y - 3,
          style: toneStroke(passed ? "ok" : "todo"),
          strokeWidth: 1.5,
          strokeDasharray: passed ? null : "4 4",
          markerEnd: "url(#mp-flow-arrow)",
        }),
      );
      if (previous && previous.node.kind === "decision") {
        body.push(
          h(
            SvgText,
            {
              key: "yes-" + index,
              x: centerX + 8,
              y: lineStart + 16,
              anchor: "start",
              size: 10,
              weight: 600,
              color: passed ? TONE.ok : TONE.missing,
            },
            "Yes",
          ),
        );
      }
      var tone = box.node.status === "bad" ? "bad" : box.node.status === "wait" ? "wait" : box.node.status === "ok" ? "ok" : box.node.status === "run" ? "run" : "todo";
      var strokeWidth = tone === "bad" || tone === "wait" || tone === "run" ? 2.6 : 1.5;
      if (box.node.kind === "decision") {
        body.push(
          h("polygon", {
            key: "node-" + index,
            points:
              centerX +
              "," +
              box.y +
              " " +
              (centerX + box.width / 2) +
              "," +
              (box.y + box.height / 2) +
              " " +
              centerX +
              "," +
              (box.y + box.height) +
              " " +
              (centerX - box.width / 2) +
              "," +
              (box.y + box.height / 2),
            className: "mp-svg-node",
            style: toneStroke(tone),
            strokeWidth: strokeWidth,
            strokeDasharray: tone === "todo" ? "4 3" : null,
          }),
          h(SvgText, { key: "t", x: centerX, y: box.y + box.height / 2 + 4, weight: 600, size: 11.5 }, box.node.title),
        );
        var failureX = 440;
        var failureY = box.y + box.height / 2 - 17;
        body.push(
          h("line", {
            key: "fail-link-" + index,
            x1: centerX + box.width / 2,
            y1: box.y + box.height / 2,
            x2: failureX,
            y2: box.y + box.height / 2,
            style: toneStroke(tone === "bad" ? "bad" : "todo"),
            strokeWidth: 1.4,
            strokeDasharray: "4 4",
            markerEnd: "url(#mp-flow-arrow)",
          }),
          h(
            SvgText,
            {
              key: "no-" + index,
              x: centerX + box.width / 2 + 6,
              y: box.y + box.height / 2 - 6,
              anchor: "start",
              size: 10,
              weight: 600,
              color: tone === "bad" ? TONE.bad : TONE.missing,
            },
            "No",
          ),
          h("rect", {
            key: "fail-box-" + index,
            x: failureX,
            y: failureY,
            width: 154,
            height: 34,
            rx: 8,
            className: "mp-svg-node",
            style: toneStroke(tone === "bad" ? "bad" : "todo"),
            strokeWidth: tone === "bad" ? 2.4 : 1,
            strokeDasharray: tone === "bad" ? null : "4 3",
          }),
          h(
            SvgText,
            { key: "fail-title-" + index, x: failureX + 77, y: failureY + 14, weight: 700, size: 11, color: tone === "bad" ? TONE.bad : TONE.missing },
            box.node.fail,
          ),
          h(
            SvgText,
            { key: "fail-note-" + index, x: failureX + 77, y: failureY + 27, size: 9.5, color: TONE.missing },
            box.node.fail === "Blocked" ? "after 5 attempts" : "Director taps reject",
          ),
        );
      } else {
        body.push(
          h("rect", {
            key: "node-" + index,
            x: box.x,
            y: box.y,
            width: box.width,
            height: box.height,
            rx: 8,
            className: "mp-svg-node",
            style: toneStroke(tone),
            strokeWidth: strokeWidth,
            strokeDasharray: tone === "todo" ? "4 3" : null,
          }),
          h(SvgText, { key: "t", x: centerX, y: box.y + 19, weight: 600, size: 12 }, box.node.title),
          h(SvgText, { key: "a", x: centerX, y: box.y + 34, size: 10, color: TONE.missing }, box.node.actor),
        );
      }
      if (box.node.status === "bad" || box.node.status === "wait" || box.node.status === "run") {
        body.push(
          h(
            SvgText,
            {
              key: "current-" + index,
              x: box.node.kind === "decision" ? centerX + 14 : centerX + box.width / 2 + 8,
              y: box.node.kind === "decision" ? box.y - 4 : box.y + box.height / 2,
              anchor: "start",
              weight: 700,
              size: 10.5,
              color: TONE[tone],
            },
            box.node.status === "bad" ? "✕ stopped here" : box.node.status === "wait" ? "⏳ needs you" : "● running",
          ),
        );
      }
    }
    return h(
      "div",
      null,
      h(
        "p",
        { className: "mp-hint" },
        "Flowchart of one card: diamonds are decisions, left branches are rework loops, right branches are failure exits. The path taken is coloured; states not reached are dashed.",
      ),
      h(
        "div",
        { className: "mp-legend" },
        h("span", null, h("i", { className: "mp-dot mp-dot-ok" }), "Done"),
        h("span", null, h("i", { className: "mp-dot mp-dot-run" }), "Running"),
        h("span", null, h("i", { className: "mp-dot mp-dot-wait" }), "Waiting on you"),
        h("span", null, h("i", { className: "mp-dot mp-dot-bad" }), "Stopped or failed"),
      ),
      h(
        "div",
        { className: "mp-svgwrap" },
        h(
          "svg",
          {
            width: width,
            height: height,
            viewBox: "0 0 " + width + " " + height,
            role: "img",
            "aria-label": "Flowchart of one video with decision branches",
          },
          body,
        ),
      ),
    );
  }

  function DirectorDetail(props) {
    var rows = MODEL.directorRows({ director: props.director });
    if (!rows.length) return null;
    var badge = MODEL.directorBadge({ director: props.director });
    return h(
      "div",
      { className: "mp-director" },
      h(
        "div",
        { className: "mp-director-head" },
        h("b", null, "Render Director"),
        badge
          ? h(
              "span",
              { className: "mp-badge mp-badge-" + badge.tone },
              badge.text,
            )
          : null,
      ),
      rows.map(function (item) {
        return h(
          "div",
          { key: item[0], className: "mp-director-row" },
          h("span", { className: "mp-director-key" }, item[0]),
          h("span", { className: "mp-director-value" }, item[1]),
        );
      }),
    );
  }

  function StepsTab(props) {
    var groups = MODEL.stepGroups(props.job, props.now);
    var children = [];
    groups.forEach(function (group, index) {
      if (index) children.push(h("div", { key: "conn-" + group.key, className: "mp-conn" }));
      children.push(
        h(
          "div",
          { key: group.key, className: "mp-stage" },
          h("h4", null, group.title),
          group.rows.map(function (row) {
            return h(
              "div",
              { key: row.key, className: "mp-job" },
              h(
                "span",
                { className: "mp-step-icon mp-step-" + row.status },
                STATUS_GLYPH[row.status] || STATUS_GLYPH.missing,
              ),
              h("span", { className: "mp-job-label" }, row.label),
              h(
                "span",
                { className: "mp-job-duration mp-mono" },
                row.note || row.duration || "",
              ),
            );
          }),
          group.key === "production"
            ? h(DirectorDetail, { director: props.job.director })
            : null,
        ),
      );
    });
    return h(
      "div",
      null,
      h(
        "p",
        { className: "mp-hint" },
        "Each box is a group of steps; connectors show dependency order, like a GitHub Actions run graph. Sub-steps come from the Dispatcher step log; steps it has not recorded yet say Not recorded yet.",
      ),
      h("div", { className: "mp-graph-scroll" }, h("div", { className: "mp-graph" }, children)),
    );
  }

  function StateMachineDiagram(props) {
    var nodes = MODEL.stateMachineNodes(props.job);
    var width = 720;
    var boxW = 150;
    var boxH = 46;
    var gapX = 24;
    var x0 = 18;
    var y0 = 24;
    var rowGap = 74;
    var positions = nodes.map(function (node) {
      var row = Math.floor(node.index / 4);
      var slot = node.index % 4;
      var column = row === 0 ? slot : 3 - slot;
      return {
        node: node,
        x: x0 + column * (boxW + gapX),
        y: y0 + row * (boxH + rowGap),
      };
    });
    var failureY = y0 + 2 * boxH + rowGap + 46;
    var height = failureY + 46;
    var body = [];
    body.push(
      h(
        "defs",
        { key: "defs" },
        h(
          "marker",
          {
            id: "mp-state-arrow",
            viewBox: "0 0 10 10",
            refX: 9,
            refY: 5,
            markerWidth: 7,
            markerHeight: 7,
            orient: "auto",
          },
          h("path", { d: "M0,0L10,5L0,10z", style: toneFill("missing") }),
        ),
      ),
    );
    for (var index = 0; index < positions.length - 1; index += 1) {
      var current = positions[index];
      var next = positions[index + 1];
      var currentNodes = nodes.filter(function (node) {
        return node.current;
      });
      var taken =
        currentNodes.length > 0 && next.node.index <= currentNodes[0].index;
      var line = null;
      if (current.y === next.y) {
        line = {
          x1: current.x + boxW,
          y1: current.y + boxH / 2,
          x2: next.x - 3,
          y2: next.y + boxH / 2,
        };
      } else {
        line = {
          x1: current.x + boxW / 2,
          y1: current.y + boxH,
          x2: next.x + boxW / 2,
          y2: next.y - 3,
        };
      }
      body.push(
        h("line", {
          key: "state-link-" + index,
          x1: line.x1,
          y1: line.y1,
          x2: line.x2,
          y2: line.y2,
          style: toneStroke(taken ? "ok" : "todo"),
          strokeWidth: 1.5,
          strokeDasharray: taken ? null : "4 4",
          markerEnd: "url(#mp-state-arrow)",
        }),
      );
    }
    positions.forEach(function (position) {
      var tone =
        position.node.status === "bad"
          ? "bad"
          : position.node.status === "wait"
            ? "wait"
            : position.node.current
              ? "run"
              : position.node.status === "ok"
                ? "ok"
                : "todo";
      body.push(
        h("rect", {
          key: "state-" + position.node.state,
          x: position.x,
          y: position.y,
          width: boxW,
          height: boxH,
          rx: boxH / 2,
          className: "mp-svg-node",
          style: toneStroke(tone),
          strokeWidth: position.node.current ? 2.6 : 1.4,
          strokeDasharray: tone === "todo" ? "4 3" : null,
        }),
        h(
          SvgText,
          { key: "state-label-" + position.node.state, x: position.x + boxW / 2, y: position.y + 20, weight: 600, size: 11.5 },
          position.node.label,
        ),
        h(
          SvgText,
          { key: "state-id-" + position.node.state, x: position.x + boxW / 2, y: position.y + 34, size: 9.5, color: TONE.missing },
          position.node.state,
        ),
        position.node.current
          ? h(
              SvgText,
              { key: "state-current-" + position.node.state, x: position.x + boxW / 2, y: position.y - 7, weight: 700, size: 10.5, color: TONE[tone] },
              position.node.status === "bad" ? "✕ stopped here" : position.node.status === "wait" ? "⏳ needs you" : "● current",
            )
          : null,
      );
    });
    var failed = MODEL.isFailed(props.job);
    body.push(
      h("rect", {
        key: "blocked",
        x: 220,
        y: failureY,
        width: 150,
        height: 38,
        rx: 8,
        className: "mp-svg-node",
        style: toneStroke(failed ? "bad" : "todo"),
        strokeWidth: failed ? 2.4 : 1,
        strokeDasharray: failed ? null : "4 3",
      }),
      h(SvgText, { key: "blocked-label", x: 295, y: failureY + 16, weight: 700, size: 11.5, color: failed ? TONE.bad : TONE.missing }, "Blocked"),
      h(SvgText, { key: "blocked-note", x: 295, y: failureY + 29, size: 9.5, color: TONE.missing }, "after 5 attempts"),
      h("rect", {
        key: "rejected",
        x: 500,
        y: failureY,
        width: 150,
        height: 38,
        rx: 8,
        className: "mp-svg-node",
        style: toneStroke(props.job.state === "rejected" ? "bad" : "todo"),
        strokeWidth: props.job.state === "rejected" ? 2.4 : 1,
        strokeDasharray: props.job.state === "rejected" ? null : "4 3",
      }),
      h(
        SvgText,
        { key: "rejected-label", x: 575, y: failureY + 16, weight: 700, size: 11.5, color: props.job.state === "rejected" ? TONE.bad : TONE.missing },
        "Rejected",
      ),
      h(SvgText, { key: "rejected-note", x: 575, y: failureY + 29, size: 9.5, color: TONE.missing }, "Director taps reject"),
    );
    body.push(
      h("path", {
        key: "fail-line-1",
        d:
          "M" +
          (positions[0].x + boxW / 2) +
          "," +
          (positions[0].y + boxH) +
          " C" +
          (positions[0].x + boxW / 2) +
          "," +
          (failureY - 24) +
          " 295," +
          (failureY - 24) +
          " 295," +
          (failureY - 2),
        fill: "none",
        style: toneStroke(failed ? "bad" : "todo"),
        strokeWidth: 1.3,
        strokeDasharray: "4 4",
        markerEnd: "url(#mp-state-arrow)",
      }),
      h("path", {
        key: "fail-line-2",
        d:
          "M" +
          (positions[2].x + boxW / 2) +
          "," +
          (positions[2].y + boxH) +
          " C" +
          (positions[2].x + boxW / 2) +
          "," +
          (failureY - 34) +
          " 575," +
          (failureY - 34) +
          " 575," +
          (failureY - 2),
        fill: "none",
        style: toneStroke(props.job.state === "rejected" ? "bad" : "todo"),
        strokeWidth: 1.3,
        strokeDasharray: "4 4",
        markerEnd: "url(#mp-state-arrow)",
      }),
    );
    return h(
      "div",
      null,
      h("h3", { className: "mp-subtitle" }, "State machine (UML)"),
      h(
        "p",
        { className: "mp-hint" },
        "The Dispatcher's 8 states; the bold outline is the current state, dashed branches are failure paths.",
      ),
      h(
        "div",
        { className: "mp-svgwrap" },
        h(
          "svg",
          {
            width: width,
            height: height,
            viewBox: "0 0 " + width + " " + height,
            role: "img",
            "aria-label": "UML state machine of the Dispatcher",
          },
          body,
        ),
      ),
    );
  }

  function SequenceDiagram(props) {
    var rows = MODEL.sequenceRows(props.job);
    var actors = MODEL.SEQUENCE_ACTORS;
    var cw = 118;
    var x0 = 12;
    var top = 46;
    var rowH = 28;
    var width = x0 * 2 + actors.length * cw;
    var height = top + rows.length * rowH + 18;
    function centerOf(actor) {
      var index = actors.indexOf(actor);
      if (index === -1) index = 2;
      return x0 + index * cw + cw / 2;
    }
    var body = [];
    body.push(
      h(
        "defs",
        { key: "defs" },
        h(
          "marker",
          {
            id: "mp-seq-arrow",
            viewBox: "0 0 10 10",
            refX: 9,
            refY: 5,
            markerWidth: 7,
            markerHeight: 7,
            orient: "auto",
          },
          h("path", { d: "M0,0L10,5L0,10z", style: toneFill("missing") }),
        ),
      ),
    );
    actors.forEach(function (actor, index) {
      var center = x0 + index * cw + cw / 2;
      body.push(
        h("rect", {
          key: "actor-" + actor,
          x: center - 50,
          y: 8,
          width: 100,
          height: 25,
          rx: 5,
          className: "mp-svg-node",
        }),
        h(SvgText, { key: "actor-label-" + actor, x: center, y: 24, weight: 600, size: 10.5 }, actor),
        h("line", {
          key: "actor-line-" + actor,
          x1: center,
          y1: 33,
          x2: center,
          y2: height - 4,
          style: toneStroke("todo"),
          strokeWidth: 1,
          strokeDasharray: "3 4",
        }),
      );
    });
    rows.forEach(function (row, index) {
      var y = top + index * rowH + 14;
      var x1 = centerOf(row.from);
      var x2 = centerOf(row.to);
      var tone = row.status || "ok";
      var label = row.label.length > 42 ? row.label.slice(0, 41) + "…" : row.label;
      if (row.from === row.to) {
        body.push(
          h("path", {
            key: "msg-" + index,
            d: "M" + x1 + "," + (y - 5) + " h28 v14 h-26",
            fill: "none",
            style: toneStroke(tone),
            strokeWidth: 1.5,
            markerEnd: "url(#mp-seq-arrow)",
          }),
          h(
            SvgText,
            { key: "msg-label-" + index, x: x1 + 34, y: y + 6, anchor: "start", size: 10, color: TONE[tone] },
            label,
          ),
        );
      } else {
        body.push(
          h("line", {
            key: "msg-" + index,
            x1: x1,
            y1: y,
            x2: x2 + (x2 > x1 ? -2 : 2),
            y2: y,
            style: toneStroke(tone),
            strokeWidth: 1.5,
            strokeDasharray: tone === "wait" || tone === "run" ? "5 4" : null,
            markerEnd: "url(#mp-seq-arrow)",
          }),
          h(
            SvgText,
            { key: "msg-label-" + index, x: Math.min(x1, x2) + 6, y: y - 5, anchor: "start", size: 10, color: TONE[tone] },
            label,
          ),
        );
      }
    });
    return h(
      "div",
      null,
      h("h3", { className: "mp-subtitle" }, "Sequence diagram (UML)"),
      h(
        "p",
        { className: "mp-hint" },
        "Who hands work to whom, in time order; dashed arrows are work still running or waiting.",
      ),
      h(
        "div",
        { className: "mp-svgwrap" },
        h(
          "svg",
          {
            width: width,
            height: Math.max(height, 120),
            viewBox: "0 0 " + width + " " + Math.max(height, 120),
            role: "img",
            "aria-label": "UML sequence diagram of the marketing pipeline",
          },
          body,
        ),
      ),
    );
  }

  function UmlTab(props) {
    return h(
      "div",
      { className: "mp-stack" },
      h(StateMachineDiagram, { job: props.job }),
      h(SequenceDiagram, { job: props.job }),
    );
  }

  function TimelineTab(props) {
    var summary = MODEL.timelineSummary(props.job, props.now);
    var segments = summary.segments;
    if (!segments.length) {
      return h("p", { className: "mp-muted" }, "Not recorded yet");
    }
    var start = segments[0].start;
    var total = Math.max(1, summary.totalSeconds);
    var totalWorkAndWait = summary.workSeconds + summary.waitSeconds || 1;
    return h(
      "div",
      { className: "mp-stack" },
      h(
        "div",
        { className: "mp-callout" },
        h("b", null, "Where the time went"),
        h(
          "div",
          { className: "mp-split", "aria-label": "Work versus waiting for approval" },
          h("i", {
            style: {
              width: (summary.workSeconds / totalWorkAndWait) * 100 + "%",
              background: TONE.run,
            },
          }),
          h("i", {
            style: {
              width: (summary.waitSeconds / totalWorkAndWait) * 100 + "%",
              background: TONE.wait,
            },
          }),
        ),
        h(
          "span",
          { className: "mp-muted" },
          "Working ",
          h("b", { className: "mp-mono" }, MODEL.formatDuration(summary.workSeconds)),
          " · Waiting for approval ",
          h("b", { className: "mp-mono" }, MODEL.formatDuration(summary.waitSeconds)),
          " (" + (summary.waitPct === null ? "not recorded" : summary.waitPct + "%") + ")",
        ),
      ),
      h(
        "div",
        { className: "mp-gantt" },
        h(
          "div",
          { className: "mp-gaxis" },
          h("div"),
          h(
            "div",
            null,
            h("span", null, MODEL.formatDateTime(start)),
            h("span", null, MODEL.formatDateTime(start + total / 2)),
            h("span", null, MODEL.formatDateTime(start + total)),
          ),
          h("div"),
        ),
        segments.map(function (segment, index) {
          var left = ((segment.start - start) / total) * 100;
          var widthPct = Math.max((segment.seconds / total) * 100, 0.6);
          return h(
            "div",
            { key: "segment-" + index, className: "mp-grow" },
            h("span", { className: "mp-glabel" }, segment.label),
            h(
              "div",
              { className: "mp-gtrack" },
              h("div", {
                className: "mp-gbar" + (segment.waiting ? " mp-gbar-wait" : ""),
                style: segment.waiting
                  ? { left: left + "%", width: widthPct + "%" }
                  : { left: left + "%", width: widthPct + "%", background: TONE[segment.status] },
              }),
            ),
            h(
              "span",
              { className: "mp-mono mp-gduration" },
              MODEL.formatDuration(segment.seconds),
            ),
          );
        }),
      ),
      h(
        "p",
        { className: "mp-hint" },
        "Striped amber bars are time waiting for the Director; solid bars are time the AI staff and code spent working. Segments come from the Dispatcher state log; per-step detail is in the Steps tab.",
      ),
    );
  }

  function ChecksTab(props) {
    var rows = MODEL.checkRows(props.job);
    return h(
      "div",
      { className: "mp-stack" },
      h(
        "p",
        { className: "mp-hint" },
        "Six gates. Values come from the feed; gates the Dispatcher does not write say Not recorded yet, and gates the card has not reached say Not reached.",
      ),
      h(
        "div",
        { className: "mp-checks" },
        rows.map(function (row) {
          return h(
            "div",
            { key: row.key, className: "mp-check" },
            h(
              "span",
              { className: "mp-check-icon mp-tone-" + row.state },
              row.state === "waiting"
                ? "…"
                : row.state === "passed"
                  ? "✓"
                  : row.state === "failed"
                    ? "✕"
                    : row.state === "not_reached"
                      ? "○"
                      : "–",
            ),
            h(
              "div",
              { className: "mp-check-copy" },
              h("b", null, row.label),
              h("small", null, row.rule),
              h(
                "small",
                {
                  className:
                    row.state === "not_recorded" || row.state === "not_reached"
                      ? "mp-muted"
                      : "mp-tone-text-" + row.state,
                },
                row.result,
              ),
            ),
            h(
              Badge,
              { className: statusBadgeClass(row.state) },
              checkBadgeLabel(row.state),
            ),
          );
        }),
      ),
    );
  }

  function AuditTab(props) {
    var rows = MODEL.auditRows(props.job);
    return h(
      "div",
      { className: "mp-stack" },
      h(
        "p",
        { className: "mp-hint" },
        "Who did what, when, with what result. Evidence shows the script or package hash a row belongs to, and the published video id when the Dispatcher knows it.",
      ),
      props.job.events_truncated
        ? h(
            "div",
            { className: "mp-notice" },
            "The step log was truncated; older events are not shown.",
          )
        : null,
      rows.length
        ? h(
            "div",
            { className: "mp-tablewrap" },
            h(
              "table",
              { className: "mp-table" },
              h(
                "thead",
                null,
                h(
                  "tr",
                  null,
                  h("th", null, "Time"),
                  h("th", null, "Actor"),
                  h("th", null, "Action"),
                  h("th", null, "Result"),
                  h("th", null, "Evidence"),
                ),
              ),
              h(
                "tbody",
                null,
                rows.map(function (row) {
                  return h(
                    "tr",
                    { key: row.key },
                    h("td", { className: "mp-mono mp-nowrap" }, MODEL.formatDateTime(row.at)),
                    h("td", null, row.actor),
                    h(
                      "td",
                      null,
                      row.action,
                      row.note ? h("small", null, row.note) : null,
                    ),
                    h(
                      "td",
                      null,
                      h(
                        "span",
                        {
                          className:
                            "mp-badge " +
                            (row.result === "Passed" || row.result === "Recorded" || row.result === "Scheduled"
                              ? "mp-badge-ok"
                              : row.result === "Failed" || row.result === "Rejected"
                                ? "mp-badge-bad"
                                : "mp-badge-wait"),
                        },
                        row.result,
                      ),
                    ),
                    h("td", { className: "mp-muted" }, row.evidence),
                  );
                }),
              ),
            ),
          )
        : h("p", { className: "mp-muted" }, "Not recorded yet"),
    );
  }

  var DETAIL_TABS = [
    ["flow", "Flow"],
    ["steps", "Steps"],
    ["uml", "UML"],
    ["timeline", "Timeline"],
    ["checks", "Checks"],
    ["audit", "Audit"],
  ];

  function readDrawerWidth() {
    try {
      var saved = Number(window.localStorage.getItem(DRAWER_STORAGE_KEY));
      return saved > 0 ? saved : DRAWER_DEFAULT_WIDTH;
    } catch (error) {
      return DRAWER_DEFAULT_WIDTH;
    }
  }

  function saveDrawerWidth(width) {
    try {
      window.localStorage.setItem(DRAWER_STORAGE_KEY, String(width));
    } catch (error) {
      // Storage can be blocked; the width then lasts only for this page.
    }
  }

  function Drawer(props) {
    var job = props.job;
    var sized = useState(function () {
      return clampDrawerWidth(readDrawerWidth(), window.innerWidth);
    });
    var drawerWidth = sized[0];
    var setDrawerWidth = sized[1];
    function startResize(event) {
      if (event.button !== undefined && event.button !== 0) return;
      event.preventDefault();
      var latest = drawerWidth;
      function onMove(moveEvent) {
        latest = clampDrawerWidth(window.innerWidth - moveEvent.clientX, window.innerWidth);
        setDrawerWidth(latest);
      }
      function onUp() {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        document.body.classList.remove("mp-resizing");
        saveDrawerWidth(latest);
      }
      document.body.classList.add("mp-resizing");
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    }
    function resizeByKey(event) {
      var step = event.shiftKey ? 80 : 20;
      var next = null;
      if (event.key === "ArrowLeft") next = drawerWidth + step;
      else if (event.key === "ArrowRight") next = drawerWidth - step;
      if (next === null) return;
      event.preventDefault();
      next = clampDrawerWidth(next, window.innerWidth);
      setDrawerWidth(next);
      saveDrawerWidth(next);
    }
    function resetWidth() {
      var next = clampDrawerWidth(DRAWER_DEFAULT_WIDTH, window.innerWidth);
      setDrawerWidth(next);
      saveDrawerWidth(next);
    }
    var selectedTab = useState("flow");
    var tab = selectedTab[0];
    var setTab = selectedTab[1];
    useEffect(
      function () {
        if (typeof document === "undefined") return undefined;
        function onKey(event) {
          if (event.key === "Escape") props.onClose();
        }
        document.addEventListener("keydown", onKey);
        return function () {
          document.removeEventListener("keydown", onKey);
        };
      },
      [job.content_id],
    );
    if (!job) return null;
    var info = MODEL.stateInfo(job);
    var propsList = [
      ["State", MODEL.stepText(job)],
      ["Owner", "Not recorded yet"],
      ["In this state", MODEL.stateDurationText(job)],
      ["Attempts", String(job.step_attempts)],
      ["Brand Guard", MODEL.brandGuardText(job.brand_guard) || "Not recorded yet"],
      ["Updated", MODEL.formatDateTime(job.updated_at)],
    ];
    var callout = null;
    if (info.status === "bad") {
      callout = h(
        "div",
        { className: "mp-callout mp-callout-bad" },
        h("b", null, "Stopped at " + info.label),
        h("span", null, job.last_error || "The Dispatcher recorded no error detail."),
      );
    } else if (info.status === "wait") {
      callout = h(
        "div",
        { className: "mp-callout mp-callout-wait" },
        h("b", null, "Waiting on you · " + info.label),
        h("span", null, "Approve or reject in the #duyệt approval topic on Telegram. This tab is read-only."),
      );
    } else if (info.state === "unknown") {
      callout = h(
        "div",
        { className: "mp-callout" },
        h("b", null, "State not recorded yet"),
        h(
          "span",
          null,
          "The Dispatcher snapshot has no state for this card, so this tab does not guess one.",
        ),
      );
    } else if (job.state === "queued") {
      callout = h(
        "div",
        { className: "mp-callout" },
        h("b", null, "Scheduled"),
        h(
          "span",
          null,
          job.publish_link
            ? "Publish link: " + job.publish_link
            : "No publish link recorded yet.",
        ),
      );
    } else {
      callout = h(
        "div",
        { className: "mp-callout" },
        h("b", null, "Running · " + info.label),
        h("span", null, "The Dispatcher is moving this card; nothing is waiting for the Director."),
      );
    }
    var body = null;
    if (tab === "flow") body = h(FlowTab, { job: job });
    else if (tab === "steps") body = h(StepsTab, { job: job, now: props.now });
    else if (tab === "uml") body = h(UmlTab, { job: job });
    else if (tab === "timeline") body = h(TimelineTab, { job: job, now: props.now });
    else if (tab === "checks") body = h(ChecksTab, { job: job });
    else body = h(AuditTab, { job: job });
    return h(
      React.Fragment,
      null,
      h("div", { className: "mp-scrim", onClick: props.onClose }),
      h(
        "aside",
        {
          className: "mp-drawer",
          role: "dialog",
          "aria-modal": "true",
          "aria-label": "Details for " + MODEL.titleOf(job),
          style: { width: drawerWidth + "px" },
        },
        h("div", {
          className: "mp-drawer-resize",
          role: "separator",
          "aria-orientation": "vertical",
          "aria-label": "Resize details panel",
          "aria-valuenow": drawerWidth,
          tabIndex: 0,
          title: "Drag to resize · double-click to reset",
          onPointerDown: startResize,
          onDoubleClick: resetWidth,
          onKeyDown: resizeByKey,
        }),
        h(
          "div",
          { className: "mp-drawer-head" },
          h(
            "div",
            { className: "mp-drawer-top" },
            h("span", { className: "mp-mono" }, job.content_id),
            h(
              "span",
              { className: "mp-muted" },
              job.card_number !== null ? "· Card #" + job.card_number : "",
            ),
            h("span", { className: "mp-badge mp-badge-" + info.status }, info.badge),
            h(
              "button",
              {
                type: "button",
                className: "mp-close",
                "aria-label": "Close details",
                onClick: props.onClose,
              },
              "✕",
            ),
          ),
          h("h2", { className: "mp-drawer-title" }, MODEL.titleOf(job)),
          h(
            "div",
            { className: "mp-props" },
            propsList.map(function (item) {
              return h(
                "span",
                { key: item[0] },
                h("b", null, item[0]),
                item[1],
              );
            }),
          ),
          callout,
        ),
        h(
          "div",
          { className: "mp-tabs", role: "tablist" },
          DETAIL_TABS.map(function (item) {
            return h(
              "button",
              {
                key: item[0],
                type: "button",
                role: "tab",
                "aria-selected": tab === item[0] ? "true" : "false",
                className: "mp-tab" + (tab === item[0] ? " mp-tab-active" : ""),
                onClick: function () {
                  setTab(item[0]);
                },
              },
              item[1],
            );
          }),
        ),
        h("div", { className: "mp-drawer-body" }, body),
      ),
    );
  }

  function PipelinePage() {
    var payloadState = useState(null);
    var payload = payloadState[0];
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
    var queryState = useState("");
    var query = queryState[0];
    var setQuery = queryState[1];
    var needsMeState = useState(false);
    var needsMe = needsMeState[0];
    var setNeedsMe = needsMeState[1];
    var failedState = useState(false);
    var failedOnly = failedState[0];
    var setFailedOnly = failedState[1];
    var selectedState = useState(null);
    var selectedId = selectedState[0];
    var setSelectedId = selectedState[1];

    useEffect(
      function () {
        var cancelled = false;
        setLoading(true);
        SDK.fetchJSON(JOBS_URL)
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

    var model = MODEL.buildModel(payload);
    var selectedJob = null;
    for (var index = 0; index < model.jobs.length; index += 1) {
      if (model.jobs[index].content_id === selectedId) selectedJob = model.jobs[index];
    }
    var visibleJobs = MODEL.filterJobs(model.jobs, {
      query: query,
      needsMe: needsMe,
      failedOnly: failedOnly,
    });
    var board = MODEL.boardView(visibleJobs);
    var showMetrics = model.hasData && model.hasJobs;
    return h(
      "div",
      { className: "mp-root" },
      h(
        "div",
        { className: "mp-toolbar" },
        h(
          "div",
          { className: "mp-crumb" },
          h("span", null, "Hermes"),
          h("span", { className: "mp-crumb-sep" }, "/"),
          h("span", null, "Marketing Dept"),
          h("span", { className: "mp-crumb-sep" }, "/"),
          h("span", null, "Pipeline"),
        ),
        h("div", { className: "mp-spacer" }),
        h(Input, {
          className: "mp-search",
          type: "search",
          placeholder: "Search cards…",
          "aria-label": "Search cards",
          value: query,
          onChange: function (event) {
            setQuery(event.target.value);
          },
        }),
        h(
          "button",
          {
            type: "button",
            className: "mp-chip",
            "aria-pressed": needsMe ? "true" : "false",
            onClick: function () {
              setNeedsMe(!needsMe);
            },
          },
          "Needs me",
        ),
        h(
          "button",
          {
            type: "button",
            className: "mp-chip",
            "aria-pressed": failedOnly ? "true" : "false",
            onClick: function () {
              setFailedOnly(!failedOnly);
            },
          },
          "Failed only",
        ),
        h(
          "button",
          {
            type: "button",
            className: "mp-chip",
            onClick: function () {
              setReloadKey(reloadKey + 1);
            },
          },
          "Refresh",
        ),
      ),
      h(ProblemsNotice, { problems: model.problems }),
      loading && !model.hasData
        ? h(Card, { className: "mp-empty" }, h(CardContent, { className: "mp-empty-body" }, h("p", { className: "mp-muted" }, "Loading pipeline data…")))
        : null,
      !loading && !model.hasData
        ? h(EmptyState, {
            error: error,
            onRetry: function () {
              setReloadKey(reloadKey + 1);
            },
          })
        : null,
      showMetrics
        ? h(MetricStrip, {
            items: MODEL.metrics(
              model.jobs,
              model.generatedAt,
              model.counts,
              model.hasActivity,
            ).items,
          })
        : null,
      model.hasData && model.hasJobs
        ? h(Board, {
            board: board,
            selectedId: selectedId,
            onSelect: setSelectedId,
          })
        : null,
      model.hasData && !model.hasJobs
        ? h("p", { className: "mp-muted" }, "No cards in the pipeline yet.")
        : null,
      model.hasData && model.hasJobs
        ? h(
            "div",
            { className: "mp-legend" },
            h("span", null, h("i", { className: "mp-dot mp-dot-ok" }), "Passed"),
            h("span", null, h("i", { className: "mp-dot mp-dot-run" }), "Running"),
            h("span", null, h("i", { className: "mp-dot mp-dot-wait" }), "Waiting on you"),
            h("span", null, h("i", { className: "mp-dot mp-dot-bad" }), "Failed"),
            h("span", null, h("i", { className: "mp-dot mp-dot-todo" }), "Not reached"),
            h(
              "span",
              null,
              "The 8-segment bar is the Dispatcher state of one card · click a card for details",
            ),
          )
        : null,
      h(
        "div",
        { className: "mp-footer" },
        "Read-only tab. Data comes from the Dispatcher snapshot and step log on the ops-status volume. Approvals stay on Telegram buttons.",
      ),
      selectedJob
        ? h(Drawer, {
            key: selectedJob.content_id,
            job: selectedJob,
            now: model.generatedAt,
            onClose: function () {
              setSelectedId(null);
            },
          })
        : null,
    );
  }

  PLUGIN_REGISTRY.register("marketing-pipeline", PipelinePage);
})();
