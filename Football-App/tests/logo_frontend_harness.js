/**
 * Controlled frontend logo harness (no external dependencies).
 *
 * Loads the real app.js / standings.js in a minimal fake DOM,
 * checks internal logo URL generation, accessible alt text, and initials
 * fallbacks after image load failures.
 *
 * Usage: node tests/logo_frontend_harness.js <js-dir>
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const jsDir = process.argv[2];

class FakeClassList {
    constructor() { this.set = new Set(); }
    add(c) { this.set.add(c); }
    remove(c) { this.set.delete(c); }
    contains(c) { return this.set.has(c); }
}

class FakeElement {
    constructor(tag) {
        this.tagName = String(tag || "div").toUpperCase();
        this.className = "";
        this.children = [];
        this.listeners = {};
        this.style = {};
        this.attributes = {};
        this.parentNode = null;
        this._textContent = "";
        this._innerHTML = "";
    }
    set textContent(value) {
        this._textContent = String(value || "");
        this.children = [];
    }
    get textContent() {
        return this._textContent + this.children.map(c => c.textContent || "").join("");
    }
    set innerHTML(value) { this._innerHTML = String(value || ""); }
    get innerHTML() { return this._innerHTML; }
    appendChild(child) {
        child.parentNode = this;
        this.children.push(child);
        return child;
    }
    insertBefore(child, ref) {
        child.parentNode = this;
        const idx = ref ? this.children.indexOf(ref) : -1;
        if (idx < 0) this.children.push(child);
        else this.children.splice(idx, 0, child);
        return child;
    }
    removeChild(child) {
        const idx = this.children.indexOf(child);
        if (idx >= 0) this.children.splice(idx, 1);
        child.parentNode = null;
        return child;
    }
    remove() {
        if (this.parentNode) this.parentNode.removeChild(this);
    }
    get firstChild() { return this.children[0] || null; }
    get nextElementSibling() {
        if (!this.parentNode) return null;
        const idx = this.parentNode.children.indexOf(this);
        return this.parentNode.children[idx + 1] || null;
    }
    addEventListener(type, fn) {
        (this.listeners[type] = this.listeners[type] || []).push(fn);
    }
    dispatch(type) {
        (this.listeners[type] || []).forEach(fn => fn());
    }
    setAttribute(name, value) { this.attributes[name] = String(value); }
    getAttribute(name) { return this.attributes[name] || null; }
}

const document = {
    readyState: "loading",
    createElement(tag) { return new FakeElement(tag); },
    createTextNode(text) { const n = new FakeElement("#text"); n.textContent = text; return n; },
    getElementById() { return null; },
    addEventListener() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    body: new FakeElement("body")
};

function loadModule(filename, exportNames) {
    let source = fs.readFileSync(path.join(jsDir, filename), "utf8");
    const marker = /\}\)\(\);\s*$/;
    if (!marker.test(source)) throw new Error("Unexpected IIFE ending in " + filename);
    source = source.replace(marker, "globalThis.__logoTest = { " + exportNames.join(", ") + " }; })();\n");
    const sandbox = {
        document,
        console,
        Date,
        Math,
        String,
        Number,
        Array,
        Object,
        RegExp,
        JSON,
        encodeURIComponent,
        setTimeout: () => 0,
        clearTimeout: () => {},
        setInterval: () => 0,
        clearInterval: () => {}
    };
    sandbox.window = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(source, sandbox);
    return sandbox.__logoTest;
}

function findByTag(node, tag) {
    const hits = [];
    if (node.tagName === tag) hits.push(node);
    (node.children || []).forEach(c => hits.push(...findByTag(c, tag)));
    return hits;
}

function findByClass(node, className) {
    const hits = [];
    if ((node.className || "").split(/\s+/).includes(className)) hits.push(node);
    (node.children || []).forEach(c => hits.push(...findByClass(c, className)));
    return hits;
}

const app = loadModule("app.js", ["teamLogoHtml", "matchCardHtml"]);
const standings = loadModule("standings.js", ["getTeamLogo", "renderTable"]);

const result = {};

// 1. Matches cards via app.js
const appHtml = app.teamLogoHtml({ id: 311, name: "Arsenal" }, "home");
result.app_with_id = {
    has_internal_url: appHtml.includes('src="/api/teams/311/logo"'),
    has_alt: appHtml.includes('alt="Arsenal logo"'),
    has_onerror: appHtml.includes("onerror="),
    has_fallback: appHtml.includes('class="team-fallback"'),
    no_external_host: !appHtml.includes("sportapi.ai")
};
const appNoId = app.teamLogoHtml({ name: "Arsenal", logo_file: "espn-359.png", logo_url: "https://example.com/espn-359.png" }, "home");
result.app_without_id = {
    no_image: !appNoId.includes("<img"),
    initials: appNoId.includes(">AR<"),
    no_filename_url: !appNoId.includes("espn-359.png")
};
// Simulate the inline onerror handler from app.js on a minimal DOM.
const cardImg = new FakeElement("img");
cardImg.style.display = "block";
const cardFallback = new FakeElement("span");
cardFallback.style.display = "none";
const cardWrap = new FakeElement("div");
cardWrap.appendChild(cardImg);
cardWrap.appendChild(cardFallback);
const onerrorMatch = appHtml.match(/onerror="([^"]+)"/);
new Function(onerrorMatch[1].replace(/&#39;/g, "'")).call(cardImg);
result.app_fallback = {
    img_hidden: cardImg.style.display === "none",
    fallback_shown: cardFallback.style.display === "flex"
};

// 2. Standings via standings.js
const table = standings.renderTable([
    { position: 1, team: { id: 311, name: "Arsenal" }, played: 6, points: 15 },
    { position: 2, team: { name: "Unknown FC" }, played: 6, points: 12 }
]);
const tableImgs = findByTag(table, "IMG");
result.standings = {
    url: standings.getTeamLogo({ team: { id: 311 } }),
    url_without_id: standings.getTeamLogo({ team: { logo: "espn-359.png" } }),
    img_count: tableImgs.length,
    src: tableImgs[0] && tableImgs[0].src,
    alt: tableImgs[0] && tableImgs[0].alt,
    lazy: tableImgs[0] && tableImgs[0].loading
};
if (tableImgs[0]) tableImgs[0].dispatch("error");
result.standings_fallback = {
    img_count: findByTag(table, "IMG").length,
    fallbacks: findByClass(table, "standings-team-fallback").map(n => n.textContent)
};

console.log(JSON.stringify(result));
