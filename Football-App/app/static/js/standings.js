/**
 * Standings page.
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
            return { title: "Football data is not configured", text: "The server is missing its football data configuration. Standings will appear once the provider key is set up." };
        }
        if (code === "not_found" || status === 404) {
            return { title: "Standings not found", text: "We couldn't find standings for this competition. It may be unavailable or the link may be incorrect." };
        }
        if (code === "rate_limited" || status === 429) {
            return { title: "Too many requests", text: "The football data provider is rate-limiting requests. Please try again in a moment." };
        }
        if (status === 0) {
            return { title: "Network error", text: "We couldn't reach the server. Check your connection and try again." };
        }
        return { title: "Unable to load standings", text: "Something went wrong while loading the table. Please try again." };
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

    function safeText(value, fallback) {
        if (value === null || value === undefined || value === "") return fallback;
        return String(value);
    }

    function numText(value) {
        if (value === null || value === undefined || value === "") return "-";
        return String(value);
    }

    function getTeamName(row) {
        var team = row && row.team;
        if (team && typeof team === "object") {
            return team.name || team.short_name || "Unknown team";
        }
        return "Unknown team";
    }

    function teamInitials(name) {
        var clean = String(name || "").trim();
        if (!clean) return "?";
        var parts = clean.split(/\s+/).filter(Boolean);
        if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
        return (parts[0][0] + parts[1][0]).toUpperCase();
    }

    function getTeamLogo(row) {
        var team = row && row.team;
        if (!team || typeof team !== "object") return null;
        var id = team.id;
        if (typeof id !== "number" && typeof id !== "string") return null;
        var text = String(id).trim();
        return /^[1-9]\d*$/.test(text) ? "/api/teams/" + encodeURIComponent(text) + "/logo" : null;
    }

    function renderTable(rows) {
        var wrap = el("div", "standings-table-wrap");
        var table = el("table", "standings-table");
        var thead = el("thead");
        var headRow = el("tr");
        ["#", "Team", "P", "W", "D", "L", "GF", "GA", "GD", "Pts"].forEach(function (label) {
            var th = el("th", "standings-th", label);
            if (label === "Team") th.className = "standings-th standings-th--team";
            headRow.appendChild(th);
        });
        thead.appendChild(headRow);
        table.appendChild(thead);

        var tbody = el("tbody");
        rows.forEach(function (row) {
            var tr = el("tr", "standings-row");
            var pos = row && (row.position ?? row.rank ?? row.pos);
            tr.appendChild(el("td", "standings-td standings-td--pos", numText(pos)));

            var teamTd = el("td", "standings-td standings-td--team");
            var teamWrap = el("div", "standings-team");
            var teamName = getTeamName(row);
            var logoUrl = getTeamLogo(row);
            if (logoUrl) {
                var img = document.createElement("img");
                img.className = "standings-team-logo";
                img.src = logoUrl;
                img.alt = teamName + " logo";
                img.loading = "lazy";
                img.addEventListener("error", function () {
                    img.remove();
                    teamWrap.insertBefore(
                        el("span", "standings-team-fallback", teamInitials(teamName)),
                        teamWrap.firstChild
                    );
                });
                teamWrap.appendChild(img);
            } else {
                teamWrap.appendChild(el("span", "standings-team-fallback", teamInitials(teamName)));
            }
            teamWrap.appendChild(el("span", "standings-team-name", teamName));
            teamTd.appendChild(teamWrap);
            tr.appendChild(teamTd);

            tr.appendChild(el("td", "standings-td", numText(row && row.played)));
            tr.appendChild(el("td", "standings-td", numText(row && row.won)));
            tr.appendChild(el("td", "standings-td", numText(row && row.draw)));
            tr.appendChild(el("td", "standings-td", numText(row && row.lost)));
            tr.appendChild(el("td", "standings-td", numText(row && row.goals_for)));
            tr.appendChild(el("td", "standings-td", numText(row && row.goals_against)));
            tr.appendChild(el("td", "standings-td", numText(row && row.goal_difference)));
            tr.appendChild(el("td", "standings-td standings-td--pts", numText(row && row.points)));
            tbody.appendChild(tr);
        });
        table.appendChild(tbody);
        wrap.appendChild(table);
        return wrap;
    }

    function getGroupRows(group) {
        if (!group || typeof group !== "object") return [];
        var data = group.data;
        if (Array.isArray(data)) return data;
        if (Array.isArray(group.table)) return group.table;
        if (Array.isArray(group.rows)) return group.rows;
        return [];
    }

    function getGroupName(group, index) {
        if (group && typeof group === "object") {
            var name = group.name || group.group || group.title || group.key;
            if (name) return String(name);
        }
        return "Group " + (index + 1);
    }

    function renderStandings(container, data) {
        clear(container);
        var league = data && data.league ? data.league : {};
        var leagueName = league.name || "Competition";
        var season = data && data.season ? String(data.season) : "";
        var stage = data && data.stage ? String(data.stage) : "";
        var format = data && data.format ? String(data.format) : "";

        var title = byId("standings-title");
        if (title) title.textContent = leagueName;
        var lead = byId("standings-lead");
        if (lead) {
            var parts = [];
            if (season) parts.push("Season " + season);
            if (stage) parts.push(stage);
            if (format) parts.push(format.charAt(0).toUpperCase() + format.slice(1));
            lead.textContent = parts.length ? parts.join(" · ") : "League table and team positions.";
        }

        var header = el("div", "standings-header-card");
        var headerTop = el("div", "standings-header-top");
        headerTop.appendChild(el("p", "league-card-label", "Selected competition"));
        headerTop.appendChild(el("span", "league-card-badge league-card-badge--ok", "Standings"));
        header.appendChild(headerTop);
        header.appendChild(el("h2", "standings-competition-name", leagueName));

        var meta = el("div", "standings-meta");
        var metaItems = [];
        if (league.country || league.zone) metaItems.push(safeText(league.country || league.zone, ""));
        if (season) metaItems.push("Season: " + season);
        if (stage) metaItems.push("Stage: " + stage);
        if (format) metaItems.push("Format: " + format);
        metaItems.filter(Boolean).forEach(function (text, idx) {
            if (idx > 0) meta.appendChild(el("span", "overview-meta-dot"));
            meta.appendChild(el("span", "overview-meta-item", text));
        });
        if (metaItems.filter(Boolean).length) header.appendChild(meta);
        container.appendChild(header);

        var groups = Array.isArray(data.groups) ? data.groups : [];
        var tableRows = Array.isArray(data.table) ? data.table : [];

        // Prefer grouped display when groups contain rows.
        var groupedRows = groups.map(function (g) { return getGroupRows(g); });
        var hasGroupedRows = groupedRows.some(function (rows) { return rows.length > 0; });

        if (hasGroupedRows) {
            var groupsWrap = el("div", "standings-groups");
            groups.forEach(function (group, index) {
                var rows = getGroupRows(group);
                if (!rows.length) return;
                var section = el("section", "standings-group");
                var groupHeader = el("div", "league-group-header standings-group-header");
                groupHeader.appendChild(el("h3", "league-group-title", getGroupName(group, index)));
                groupHeader.appendChild(el("span", "league-group-count", rows.length + " team" + (rows.length === 1 ? "" : "s")));
                section.appendChild(groupHeader);
                section.appendChild(renderTable(rows));
                groupsWrap.appendChild(section);
            });
            container.appendChild(groupsWrap);
            return;
        }

        if (tableRows.length > 0) {
            container.appendChild(renderTable(tableRows));
            return;
        }

        container.appendChild(makeState("No standings available", "There are no table rows available for this competition right now.", "empty"));
    }

    async function load() {
        var root = byId("standings-root");
        if (!root) return;
        var leagueId = root.getAttribute("data-league-id");
        if (!leagueId) return;

        clear(root);
        root.appendChild(makeState("Loading standings", "Fetching the latest table…", "loading"));

        var result = await fetchJson("/api/standings/" + encodeURIComponent(leagueId));
        if (!result.ok) {
            var err = friendlyError(result.status, result.payload);
            clear(root);
            root.appendChild(makeState(err.title, err.text, "error", "Try again", load));
            return;
        }

        var data = result.payload && result.payload.data ? result.payload.data : null;
        if (!data || typeof data !== "object") {
            clear(root);
            root.appendChild(makeState("Standings unavailable", "The standings response was empty.", "error", "Try again", load));
            return;
        }
        renderStandings(root, data);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", load);
    } else {
        load();
    }
})();
