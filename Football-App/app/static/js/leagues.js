/**
 * Leagues page.
 * Uses internal Flask API routes only (/api/*). Renders with DOM APIs/textContent.
 */
(function () {
    "use strict";

    function byId(id) { return document.getElementById(id); }
    function el(tag, className, textValue) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (textValue !== undefined && textValue !== null) node.textContent = String(textValue);
        return node;
    }
    function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

    function makeState(title, message, kind, actionLabel, onAction) {
        var card = el("div", "state-card state-card--" + (kind || "empty"));
        if (kind === "loading") card.appendChild(el("div", "spinner"));
        card.appendChild(el("p", "state-title", title));
        card.appendChild(el("p", "state-text", message));
        if (actionLabel && onAction) {
            var btn = el("button", "btn btn-secondary btn-small state-action", actionLabel);
            btn.type = "button";
            btn.addEventListener("click", onAction);
            card.appendChild(btn);
        }
        return card;
    }

    function friendlyError(status, payload) {
        var code = payload && payload.error && payload.error.code;
        if (code === "missing_api_key" || status === 503) {
            return { title: "Football data is not configured", text: "The server is missing its football data configuration. Leagues will appear once the provider key is set up." };
        }
        if (code === "rate_limited" || status === 429) {
            return { title: "Too many requests", text: "The football data provider is rate-limiting requests. Please try again in a moment." };
        }
        if (status === 0) {
            return { title: "Network error", text: "We couldn't reach the server. Check your connection and try again." };
        }
        return { title: "Unable to load leagues", text: "Something went wrong while loading competitions. Please try again." };
    }

    async function fetchJson(url) {
        var response;
        try {
            response = await fetch(url, { headers: { Accept: "application/json" } });
        } catch (e) {
            return { ok: false, status: 0, payload: null };
        }
        var payload = null;
        try { payload = await response.json(); } catch (e) { payload = null; }
        if (!response.ok) return { ok: false, status: response.status, payload: payload };
        return { ok: true, status: response.status, payload: payload };
    }

    function competitionMeta(item) {
        var league = item && item.provider_league ? item.provider_league : null;
        var country = league && league.country ? String(league.country) : "";
        var geo = league && league.geo ? String(league.geo) : "";
        if (country) return country;
        if (geo) return geo;
        return "Competition";
    }

    function renderLeagues(container, items) {
        clear(container);
        if (!Array.isArray(items) || items.length === 0) {
            container.appendChild(makeState("No leagues available", "There are no competitions to show right now.", "empty"));
            return;
        }

        var seen = {};
        var list = el("div", "leagues-grid");
        items.forEach(function (item) {
            var key = item && item.key ? String(item.key) : "";
            if (key && seen[key]) return;
            if (key) seen[key] = true;

            var matched = !!(item && item.matched && item.provider_league && item.provider_league.id);
            var league = (item && item.provider_league) || {};
            var card;
            if (matched) {
                card = el("a", "league-card league-card--link");
                card.href = "/standings/" + encodeURIComponent(String(league.id));
            } else {
                card = el("div", "league-card league-card--unavailable");
            }

            var top = el("div", "league-card-top");
            top.appendChild(el("p", "league-card-label", "Football competition"));
            var badge = el("span", matched ? "league-card-badge league-card-badge--ok" : "league-card-badge");
            badge.textContent = matched ? "Standings available" : "Unavailable";
            top.appendChild(badge);
            card.appendChild(top);

            card.appendChild(el("h2", "league-card-name", (item && item.name) || "Competition"));
            card.appendChild(el("p", "league-card-meta", competitionMeta(item)));

            var footer = el("div", "league-card-footer");
            if (matched) {
                var providerName = league.name ? String(league.name) : "";
                footer.appendChild(el("span", "league-card-note", providerName && providerName !== item.name ? providerName : "View table"));
                footer.appendChild(el("span", "league-card-cta", "View standings"));
            } else {
                footer.appendChild(el("span", "league-card-note", "No confident provider match found."));
                footer.appendChild(el("span", "league-card-cta", "Not available"));
            }
            card.appendChild(footer);

            list.appendChild(card);
        });

        container.appendChild(list);
    }

    async function load() {
        var root = byId("leagues-root");
        if (!root) return;
        clear(root);
        root.appendChild(makeState("Loading leagues", "Fetching the available competitions…", "loading"));

        var result = await fetchJson("/api/leagues");
        if (!result.ok) {
            var err = friendlyError(result.status, result.payload);
            clear(root);
            root.appendChild(makeState(err.title, err.text, "error", "Try again", load));
            return;
        }
        var items = result.payload && Array.isArray(result.payload.data) ? result.payload.data : [];
        renderLeagues(root, items);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", load);
    } else {
        load();
    }
})();
