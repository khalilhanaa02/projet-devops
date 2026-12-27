/**
 * Controlled frontend request-count harness (no external dependencies).
 *
 * Runs a fixed matches-page browsing scenario against a given app.js directory
 * using a minimal fake DOM, virtual clock, and mocked /api/* fetch responses.
 * Prints JSON with internal request counts by route.
 *
 * Usage: node tests/frontend_harness.js <js-dir> [matches|all]
 */
"use strict";

const fs = require("fs");
const path = require("path");

const jsDir = process.argv[2];
const scenario = process.argv[3] || "matches";
const appSource = fs.readFileSync(path.join(jsDir, "app.js"), "utf8");

const TODAY = "2026-12-26";
const PAST = "2026-12-20";

function fixture(id, status) {
    return {
        id: id,
        date: TODAY,
        kickoff_utc: "2026-12-26T15:00:00Z",
        status: status,
        minute: status === "1h" ? "67" : null,
        home_score: status === "1h" ? 2 : (status === "ft" ? 1 : null),
        away_score: status === "1h" ? 1 : (status === "ft" ? 0 : null),
        competition: { id: 1, name: "Premier League" },
        home_team: { name: "Home FC", short_name: "HOM" },
        away_team: { name: "Away FC", short_name: "AWY" }
    };
}

const scheduled = fixture(101, "scheduled");
const finished = fixture(102, "ft");
let liveStatus = "1h";

const responses = {
    "/api/leagues": {
        success: true,
        data: [{ key: "premier_league", name: "Premier League", matched: true, provider_league: { id: 1, name: "Premier League" } }]
    },
    ["/api/matches?date=" + TODAY]: {
        success: true,
        data: [scheduled, finished]
    },
    ["/api/matches?date=" + PAST]: {
        success: true,
        data: [finished]
    },
    "/api/matches/102": { success: true, data: finished },
    "/api/matches/102/events": { success: true, data: { fixture_id: 102, events: [] } },
    "/api/matches/102/lineups": { success: true, data: { fixture_id: 102, available: false, data: null } },
    "/api/matches/102/stats": { success: true, data: { fixture_id: 102, available: false, data: null } },
    "/api/matches/103": { success: true, data: fixture(103, "1h") },
    "/api/matches/103/events": { success: true, data: { fixture_id: 103, events: [{ id: 1, event_type: "goal", minute: "12", team_side: "home", player_name: "Scorer" }] } },
    "/api/matches/103/lineups": { success: true, data: { fixture_id: 103, available: false, data: null } },
    "/api/matches/103/stats": { success: true, data: { fixture_id: 103, available: false, data: null } }
};

let requests = [];

function normalizeRoute(url) {
    const clean = url.split("?")[0];
    return clean.replace(/\/api\/matches\/\d+/, "/api/matches/:id").replace(/\/api\/standings\/\d+/, "/api/standings/:id");
}

function makeFetch() {
    return async function (url) {
        requests.push({ url: url, route: normalizeRoute(url), at: clock.now });
        let key = url;
        if (url.startsWith("/api/matches/103")) {
            key = url.replace("/api/matches/103", "/api/matches/103");
        }
        let payload = responses[key];
        if (!payload && url.startsWith("/api/matches/103")) {
            // Live fixture status may transition to finished during the scenario.
            payload = Object.assign({}, responses["/api/matches/103"]);
            if (url === "/api/matches/103" && liveStatus === "ft") {
                payload = { success: true, data: fixture(103, "ft") };
            }
        }
        if (!payload) payload = { success: true, data: [] };
        return {
            ok: true,
            status: 200,
            json: async function () { return JSON.parse(JSON.stringify(payload)); }
        };
    };
}

/* ---------------- Minimal fake DOM ---------------- */
class FakeClassList {
    constructor() { this.set = new Set(); }
    add(c) { this.set.add(c); }
    remove(c) { this.set.delete(c); }
    toggle(c, force) { if (force) this.set.add(c); else this.set.delete(c); }
    contains(c) { return this.set.has(c); }
}

class FakeElement {
    constructor(tag, id) {
        this.tagName = String(tag || "div").toUpperCase();
        this.id = id || "";
        this.children = [];
        this.attributes = {};
        this.listeners = {};
        this.classList = new FakeClassList();
        this.style = {};
        this._textContent = "";
        this._innerHTML = "";
        this.hidden = false;
        this.value = "";
        this.options = [];
        this.selectedIndex = 0;
        this.parentNode = null;
    }
    get firstChild() { return this.children[0] || null; }
    get textContent() { return this._textContent; }
    set textContent(v) { this._textContent = String(v == null ? "" : v); this.children = []; }
    get innerHTML() { return this._innerHTML; }
    set innerHTML(v) { this._innerHTML = String(v == null ? "" : v); this.children = []; }
    setAttribute(k, v) { this.attributes[k] = String(v); if (k === "id") this.id = String(v); }
    getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; }
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter(f => f !== fn); }
    dispatch(type, event) { (this.listeners[type] || []).slice().forEach(fn => fn(event || {})); }
    appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
    removeChild(child) { this.children = this.children.filter(c => c !== child); child.parentNode = null; return child; }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    focus() {}
    querySelectorAll(selector) {
        if (selector === "[data-tab]") return this.querySelectorAllAttr("data-tab");
        if (selector === "[data-panel]") return this.querySelectorAllAttr("data-panel");
        return [];
    }
    querySelectorAllAttr(attr) {
        const found = [];
        function visit(node) {
            node.children.forEach(child => {
                if (child.getAttribute && child.getAttribute(attr) !== null) found.push(child);
                visit(child);
            });
        }
        visit(this);
        return found;
    }
    querySelector(selector) {
        if (selector === "[data-tab].is-active") {
            return this.querySelectorAllAttr("data-tab").find(el => el.classList.contains("is-active")) || null;
        }
        return null;
    }
}

const elements = {};
function getEl(id) { return elements[id] || null; }
function ensureEl(id, tag) {
    if (!elements[id]) elements[id] = new FakeElement(tag || "div", id);
    return elements[id];
}

const docListeners = {};
const windowListeners = {};
const document = {
    visibilityState: "visible",
    readyState: "complete",
    getElementById: getEl,
    createElement: tag => new FakeElement(tag),
    createTextNode: value => {
        const node = new FakeElement("#text");
        node._textContent = String(value == null ? "" : value);
        return node;
    },
    addEventListener: (type, fn) => { (docListeners[type] = docListeners[type] || []).push(fn); },
    removeEventListener: (type, fn) => { docListeners[type] = (docListeners[type] || []).filter(f => f !== fn); },
    dispatch: (type) => { (docListeners[type] || []).slice().forEach(fn => fn({})); }
};

/* ---------------- Virtual timers ---------------- */
const clock = {
    now: 0,
    nextId: 1,
    timers: new Map()
};
function setTimer(fn, delay, interval) {
    const id = clock.nextId++;
    clock.timers.set(id, { id: id, fn: fn, at: clock.now + Math.max(0, Number(delay) || 0), interval: interval });
    return id;
}
function clearTimer(id) { clock.timers.delete(id); }

async function flushMicrotasks() {
    for (let i = 0; i < 30; i++) await new Promise(resolve => setImmediate(resolve));
}

async function advance(ms) {
    const target = clock.now + ms;
    while (true) {
        let next = null;
        for (const timer of clock.timers.values()) {
            if (timer.at <= target && (!next || timer.at < next.at || (timer.at === next.at && timer.id < next.id))) {
                next = timer;
            }
        }
        if (!next) break;
        clock.now = next.at;
        if (next.interval !== null) {
            next.at = clock.now + next.interval;
        } else {
            clock.timers.delete(next.id);
        }
        next.fn();
        await flushMicrotasks();
    }
    clock.now = target;
    await flushMicrotasks();
}

const fakeWindow = {
    location: { href: "http://localhost/", search: "" },
    history: { replaceState: function () {} },
    setTimeout: (fn, ms) => setTimer(fn, ms, null),
    clearTimeout: clearTimer,
    setInterval: (fn, ms) => setTimer(fn, ms, Math.max(1, Number(ms) || 1)),
    clearInterval: clearTimer,
    addEventListener: (type, fn) => { (windowListeners[type] = windowListeners[type] || []).push(fn); },
    removeEventListener: (type, fn) => { windowListeners[type] = (windowListeners[type] || []).filter(f => f !== fn); },
    dispatch: (type) => { (windowListeners[type] || []).slice().forEach(fn => fn({})); },
    localStorage: { getItem: () => null, setItem: () => {} },
    matchMedia: () => ({ matches: false }),
    URLSearchParams: URLSearchParams,
    URL: URL
};

function runScript(source) {
    const sandbox = {
        window: fakeWindow,
        document: document,
        fetch: makeFetch(),
        URLSearchParams: URLSearchParams,
        URL: URL,
        console: console,
        Date: Date,
        setTimeout: fakeWindow.setTimeout,
        clearTimeout: fakeWindow.clearTimeout,
        setInterval: fakeWindow.setInterval,
        clearInterval: fakeWindow.clearInterval
    };
    // Date.now uses the virtual clock for consistent cache/filter timing.
    const RealDate = Date;
    sandbox.Date = class extends RealDate {
        constructor(...args) { super(...(args.length ? args : [clock.now])); }
        static now() { return clock.now; }
    };
    const vm = require("vm");
    vm.runInNewContext(source, sandbox, { filename: "frontend.js" });
    return sandbox;
}

async function setVisibility(state, hiddenMs) {
    document.visibilityState = state;
    document.dispatch("visibilitychange");
    await flushMicrotasks();
    if (state === "hidden" && hiddenMs) await advance(hiddenMs);
}

function buildHomeDom() {
    ["live-matches", "today-matches", "recent-results", "upcoming-matches", "home-hero-status", "home-date-display"].forEach(id => ensureEl(id));
}
function buildMatchesDom() {
    ["matches-results", "match-date", "date-prev", "date-next", "date-today", "filter-league", "filter-status", "filter-team", "filters-clear", "matches-summary"].forEach(id => ensureEl(id));
    elements["match-date"].value = PAST;
    elements["filter-league"].value = "";
    elements["filter-status"].value = "";
    elements["filter-team"].value = "";
}
function buildMatchDom(matchId) {
    const root = ensureEl("match-detail-root");
    root.setAttribute("data-match-id", String(matchId));
    ["match-overview", "match-events", "match-lineups", "match-stats", "match-page-lead"].forEach(id => ensureEl(id));
    const tabDefs = [["events", true], ["lineups", false], ["stats", false]];
    tabDefs.forEach(([name, active]) => {
        const tab = new FakeElement("button");
        tab.setAttribute("data-tab", name);
        if (active) tab.classList.add("is-active");
        root.appendChild(tab);
        const panel = new FakeElement("section");
        panel.setAttribute("data-panel", name);
        panel.hidden = !active;
        root.appendChild(panel);
    });
}

async function scenarioHome(sandbox) {
    sandbox.window.FootballHub.initHomePage();
    await flushMicrotasks();
    // 10 minutes of visible browsing with one 60 s hidden period.
    await advance(240000);
    await setVisibility("hidden", 60000);
    await setVisibility("visible");
    await advance(300000);
    sandbox.window.dispatch("pagehide");
}

async function scenarioMatches(sandbox) {
    sandbox.window.FootballHub.initMatchesPage();
    await flushMicrotasks();
    // Status-only filter changes on a historical date.
    elements["filter-status"].value = "live";
    elements["filter-status"].dispatch("change");
    elements["filter-status"].value = "finished";
    elements["filter-status"].dispatch("change");
    elements["filter-status"].value = "";
    elements["filter-status"].dispatch("change");
    await advance(600000);
    sandbox.window.dispatch("pagehide");
}

async function scenarioMatchDetails(sandbox) {
    // DOMContentLoaded already fired in this harness (readyState complete).
    await flushMicrotasks();
    function clickTab(name) {
        const tab = elements["match-detail-root"].querySelectorAllAttr("data-tab").find(el => el.getAttribute("data-tab") === name);
        if (tab) tab.dispatch("click");
    }
    // Repeated tab switches to unavailable lineups/stats.
    for (let i = 0; i < 3; i++) {
        clickTab("lineups");
        await flushMicrotasks();
        clickTab("stats");
        await flushMicrotasks();
        clickTab("events");
        await flushMicrotasks();
    }
    // 3 minutes of live polling (3 ticks), 1 hidden/resume cycle, then finish transition.
    await advance(180000);
    await setVisibility("hidden", 60000);
    await setVisibility("visible");
    await advance(60000);
    liveStatus = "ft";
    await advance(60000);
    sandbox.window.dispatch("pagehide");
}

async function scenarioMatchLazy(sandbox) {
    // User views overview/events only; lineups and stats tabs are never opened.
    await flushMicrotasks();
    await advance(180000);
    await setVisibility("hidden", 60000);
    await setVisibility("visible");
    await advance(120000);
    sandbox.window.dispatch("pagehide");
}

function collectText(node) {
    if (!node) return "";
    let out = node._textContent || "";
    (node.children || []).forEach(child => { out += " " + collectText(child); });
    return out;
}

async function scenarioMatchAvailable(sandbox) {
    await flushMicrotasks();
    function clickTab(name) {
        const tab = elements["match-detail-root"].querySelectorAllAttr("data-tab").find(el => el.getAttribute("data-tab") === name);
        if (tab) tab.dispatch("click");
    }
    clickTab("lineups");
    await flushMicrotasks();
    clickTab("stats");
    await flushMicrotasks();
    sandbox.window.dispatch("pagehide");
}

async function main() {
    const counts = {};
    let total = 0;
    let rendered = null;
    async function runPart(source, build, fn) {
        build();
        const before = requests.length;
        const sandbox = runScript(source);
        await fn(sandbox);
        const part = requests.slice(before);
        part.forEach(r => {
            counts[r.route] = (counts[r.route] || 0) + 1;
            total++;
        });
    }
    if (scenario === "all" || scenario === "matches") await runPart(appSource, buildMatchesDom, scenarioMatches);
    console.log(JSON.stringify({ scenario: scenario, jsDir: jsDir, total: total, byRoute: counts, rendered: rendered }, null, 2));
}

main().catch(err => { console.error(err); process.exit(1); });
