/**
 * Football Center - match data UI.
 * Uses internal Flask API routes only (/api/*). Never calls the data provider directly.
 */
(function () {
    "use strict";

    var REFRESH_INTERVAL_MS = 60000;
    var DISCOVERY_INTERVAL_MS = 600000; // 10 min discovery when no live matches exist
    var VISIBILITY_RESUME_MIN_GAP_MS = 20000;
    var LOCAL_DATA_CACHE_MS = 300000;
    var LIVE_STATUSES = {
        "live": true, "1h": true, "2h": true, "ht": true, "et": true, "p": true,
        "pens": true, "pen": true, "in play": true, "inplay": true
    };
    var FINISHED_STATUSES = {
        "ft": true, "aet": true, "pens": true, "pen.": true, "finished": true,
        "ended": true, "completed": true, "awarded": true, "wo": true
    };

    function $(id) { return document.getElementById(id); }

    function escapeHtml(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/\"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function todayISO() {
        var d = new Date();
        var y = d.getFullYear();
        var m = String(d.getMonth() + 1).padStart(2, "0");
        var day = String(d.getDate()).padStart(2, "0");
        return y + "-" + m + "-" + day;
    }

    function shiftDate(isoDate, days) {
        var parts = isoDate.split("-");
        var d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
        d.setDate(d.getDate() + days);
        return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    }

    function formatDateLong(isoDate) {
        try {
            var parts = isoDate.split("-");
            var d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
            return d.toLocaleDateString(undefined, { weekday: "long", year: "numeric", month: "long", day: "numeric" });
        } catch (e) {
            return isoDate;
        }
    }

    function formatKickoff(match) {
        if (match && match.kickoff_utc) {
            var dt = new Date(match.kickoff_utc);
            if (!isNaN(dt.getTime())) {
                return dt.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
            }
        }
        var local = match && match.datetime_local;
        if (typeof local === "string" && local.length >= 16) {
            // Provider datetime is CET/CEST; display the time portion without assuming UTC.
            return local.slice(11, 16);
        }
        return "TBD";
    }

    function statusCategory(status) {
        var s = String(status || "").trim().toLowerCase();
        if (!s) return "scheduled";
        if (LIVE_STATUSES[s]) return "live";
        if (FINISHED_STATUSES[s]) return "finished";
        if (s === "scheduled" || s === "not started" || s === "ns" || s === "postponed" || s === "cancelled" || s === "suspended" || s === "tbd") {
            // postponed/cancelled are non-live/non-finished in display terms; treat as scheduled bucket for filter simplicity
            if (s === "postponed" || s === "cancelled" || s === "suspended") return "scheduled";
            return "scheduled";
        }
        // Unknown statuses: show as scheduled-ish unless they look final.
        return "scheduled";
    }

    function statusLabel(match) {
        var raw = String(match && match.status || "").trim();
        var cat = statusCategory(raw);
        if (cat === "live") {
            var minute = match && match.minute ? String(match.minute) : "";
            if (minute && minute.toLowerCase() !== "live") {
                return raw.toUpperCase() === "HT" ? "HT" : ("LIVE " + minute);
            }
            return raw ? raw.toUpperCase() : "LIVE";
        }
        if (cat === "finished") return raw || "FT";
        return raw || "Scheduled";
    }

    function teamInitials(name) {
        var clean = String(name || "").trim();
        if (!clean) return "?";
        var parts = clean.split(/\s+/).filter(Boolean);
        if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
        return (parts[0][0] + parts[1][0]).toUpperCase();
    }

    function teamLogoUrl(team) {
        var id = team && team.id;
        if (typeof id !== "number" && typeof id !== "string") return null;
        var text = String(id).trim();
        return /^[1-9]\d*$/.test(text) ? "/api/teams/" + encodeURIComponent(text) + "/logo" : null;
    }

    function teamLogoHtml(team, side) {
        var name = team && (team.name || team.short_name) || (side === "home" ? "Home" : "Away");
        var logoUrl = teamLogoUrl(team);
        if (logoUrl) {
            return '<div class="team-logo">' +
                '<img src="' + escapeHtml(logoUrl) + '" alt="' + escapeHtml(name) + ' logo" loading="lazy" onerror="this.style.display=\'none\';this.nextElementSibling.style.display=\'flex\';">' +
                '<span class="team-fallback" style="display:none;">' + escapeHtml(teamInitials(name)) + '</span>' +
                '</div>';
        }
        return '<div class="team-logo"><span class="team-fallback">' + escapeHtml(teamInitials(name)) + '</span></div>';
    }

    function scoreDisplay(match) {
        var cat = statusCategory(match.status);
        var home = match.score && match.score.home;
        var away = match.score && match.score.away;
        var hasScore = home !== null && home !== undefined && away !== null && away !== undefined;
        if (hasScore) {
            return '<span class="score-num">' + escapeHtml(home) + '</span>' +
                '<span class="score-sep">-</span>' +
                '<span class="score-num">' + escapeHtml(away) + '</span>';
        }
        if (cat === "scheduled") {
            return '<span class="score-vs">vs</span>';
        }
        return '<span class="score-num">-</span><span class="score-sep">-</span><span class="score-num">-</span>';
    }

    function metaLine(match) {
        var parts = [];
        var comp = match.competition && match.competition.name;
        if (comp) parts.push('<span class="match-meta-comp">' + escapeHtml(comp) + '</span>');
        parts.push('<span class="match-meta-time">' + escapeHtml(formatKickoff(match)) + '</span>');
        if (match.minute && statusCategory(match.status) === "live") {
            parts.push('<span class="match-meta-minute">' + escapeHtml(match.minute) + "'</span>");
        }
        return parts.join('<span class="match-meta-dot" aria-hidden="true"></span>');
    }

    function matchCardHtml(match, options) {
        options = options || {};
        var cat = statusCategory(match.status);
        var home = match.home_team || {};
        var away = match.away_team || {};
        var homeName = home.name || home.short_name || "Home team";
        var awayName = away.name || away.short_name || "Away team";
        var league = (match.competition && match.competition.name) || "Competition";
        var status = statusLabel(match);
        var compact = options.compact ? " match-card--compact" : "";
        var matchId = match && match.id;

        return '<article class="match-card match-card--' + escapeHtml(cat) + compact + '" data-match-id="' + escapeHtml(matchId) + '" data-status="' + escapeHtml(cat) + '">' +
            '<div class="match-card-top">' +
                '<span class="match-league">' + escapeHtml(league) + '</span>' +
                '<span class="match-status match-status--' + escapeHtml(cat) + '">' +
                    (cat === "live" ? '<span class="match-status-live-dot" aria-hidden="true"></span>' : '') +
                    escapeHtml(status) +
                '</span>' +
            '</div>' +
            '<div class="match-card-main">' +
                '<div class="match-team match-team--home">' +
                    teamLogoHtml(home, "home") +
                    '<span class="team-name">' + escapeHtml(homeName) + '</span>' +
                '</div>' +
                '<div class="match-score" aria-label="Score">' + scoreDisplay(match) + '</div>' +
                '<div class="match-team match-team--away">' +
                    teamLogoHtml(away, "away") +
                    '<span class="team-name">' + escapeHtml(awayName) + '</span>' +
                '</div>' +
            '</div>' +
            '<div class="match-card-bottom">' +
                '<span class="match-meta">' + metaLine(match) + '</span>' +
            '</div>' +
        '</article>';
    }

    function groupByLeague(matches) {
        var groups = [];
        var index = {};
        matches.forEach(function (match) {
            var comp = match.competition || {};
            var key = String(comp.id || comp.name || "other");
            if (!index[key]) {
                index[key] = { id: comp.id || null, name: comp.name || "Other competition", matches: [] };
                groups.push(index[key]);
            }
            index[key].matches.push(match);
        });
        return groups;
    }

    function renderGroups(container, matches, options) {
        options = options || {};
        if (!matches.length) {
            container.innerHTML = emptyStateHtml(options.emptyTitle || "No matches found", options.emptyText || "There are no matches to show right now.", options.actionLabel, options.actionId);
            return;
        }
        var groups = groupByLeague(matches);
        container.innerHTML = groups.map(function (group) {
            var cards = group.matches.map(function (m) { return matchCardHtml(m, options.cardOptions || {}); }).join("");
            return '<div class="league-group">' +
                '<div class="league-group-header">' +
                    '<h3 class="league-group-title">' + escapeHtml(group.name) + '</h3>' +
                    '<span class="league-group-count">' + group.matches.length + ' match' + (group.matches.length === 1 ? '' : 'es') + '</span>' +
                '</div>' +
                '<div class="matches-grid">' + cards + '</div>' +
            '</div>';
        }).join("");
    }

    function loadingStateHtml(title, text) {
        return '<div class="state-card state-card--loading">' +
            '<div class="spinner" aria-hidden="true"></div>' +
            '<p class="state-title">' + escapeHtml(title || "Loading") + '</p>' +
            (text ? '<p class="state-text">' + escapeHtml(text) + '</p>' : '') +
            '</div>';
    }

    function emptyStateHtml(title, text, actionLabel, actionId) {
        var action = '';
        if (actionLabel && actionId) {
            action = '<button type="button" class="btn btn-secondary btn-small state-action" id="' + escapeHtml(actionId) + '">' + escapeHtml(actionLabel) + '</button>';
        }
        return '<div class="state-card state-card--empty">' +
            '<div class="state-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="12" cy="12" r="8"/><path d="M8 12h8"/></svg></div>' +
            '<p class="state-title">' + escapeHtml(title) + '</p>' +
            '<p class="state-text">' + escapeHtml(text) + '</p>' +
            action +
            '</div>';
    }

    function errorStateHtml(title, text, actionLabel, actionId) {
        var action = '';
        if (actionLabel && actionId) {
            action = '<button type="button" class="btn btn-secondary btn-small state-action" id="' + escapeHtml(actionId) + '">' + escapeHtml(actionLabel) + '</button>';
        }
        return '<div class="state-card state-card--error">' +
            '<div class="state-icon state-icon--error" aria-hidden="true"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M12 8v5M12 16h.01"/><path d="M10.3 4.5h3.4L21 17.5a1 1 0 0 1-.9 1.5H3.9a1 1 0 0 1-.9-1.5l7.3-13Z"/></svg></div>' +
            '<p class="state-title">' + escapeHtml(title) + '</p>' +
            '<p class="state-text">' + escapeHtml(text) + '</p>' +
            action +
            '</div>';
    }

    function friendlyErrorMessage(status, payload) {
        var code = payload && payload.error && payload.error.code;
        if (code === "missing_api_key" || status === 503) {
            return {
                title: "Football data is not configured",
                text: "The server is missing its football data configuration. Matches will appear here once the provider key is set up."
            };
        }
        if (code === "rate_limited" || status === 429) {
            return {
                title: "Too many requests",
                text: "The football data provider is temporarily rate-limiting requests. Please try again in a moment."
            };
        }
        if (status >= 500) {
            return {
                title: "Match data is temporarily unavailable",
                text: "We couldn't load football data right now. Please try again shortly."
            };
        }
        if (status === 400) {
            return {
                title: "Invalid request",
                text: "The requested filters were not valid. Please check the date or filters and try again."
            };
        }
        return {
            title: "Couldn't load matches",
            text: "Something went wrong while loading match data. Please try again."
        };
    }

    async function fetchJson(url) {
        var response;
        try {
            response = await fetch(url, { headers: { "Accept": "application/json" } });
        } catch (e) {
            return { ok: false, status: 0, error: { title: "Network error", text: "We couldn't reach the server. Check your connection and try again." } };
        }

        var payload = null;
        try {
            payload = await response.json();
        } catch (e) {
            payload = null;
        }

        if (!response.ok) {
            return { ok: false, status: response.status, payload: payload, error: friendlyErrorMessage(response.status, payload) };
        }
        return { ok: true, status: response.status, payload: payload };
    }

    var inflightByKey = {};

    function deduplicatedFetch(key, url) {
        if (inflightByKey[key]) return inflightByKey[key];
        var promise = fetchJson(url).finally(function () {
            delete inflightByKey[key];
        });
        inflightByKey[key] = promise;
        return promise;
    }

    function fetchMatches(date, filters) {
        filters = filters || {};
        var params = new URLSearchParams();
        params.set("date", date);
        if (filters.league_id) params.set("league_id", String(filters.league_id));
        if (filters.team) params.set("team", filters.team);
        // Status is filtered client-side by category to support Live/Scheduled/Finished buckets.
        var url = "/api/matches?" + params.toString();
        return deduplicatedFetch(url, url);
    }

    function fetchLeagues() {
        return deduplicatedFetch("/api/leagues", "/api/leagues");
    }

    /**
     * Single-timer poller: only schedules when visible and when live/discovery
     * polling is needed; pauses on hidden, resumes with a guarded refresh, and
     * cleans up listeners when leaving the page.
     */
    function createPollController(options) {
        var timer = null;
        var hiddenAt = null;
        var stopped = false;

        function clear() {
            if (timer) { window.clearTimeout(timer); timer = null; }
        }

        function schedule() {
            clear();
            if (stopped || document.visibilityState !== "visible") return;
            var poll = options.getPollState();
            if (!poll || !poll.enabled) return;
            var delay = poll.live ? REFRESH_INTERVAL_MS : DISCOVERY_INTERVAL_MS;
            timer = window.setTimeout(function () {
                timer = null;
                if (document.visibilityState !== "visible") return;
                options.onTick();
            }, delay);
        }

        function handleVisibility() {
            if (document.visibilityState === "visible") {
                var hiddenFor = hiddenAt ? Date.now() - hiddenAt : 0;
                hiddenAt = null;
                if (hiddenFor >= VISIBILITY_RESUME_MIN_GAP_MS && options.shouldResumeRefresh()) {
                    options.onResume();
                } else {
                    schedule();
                }
            } else {
                hiddenAt = Date.now();
                clear();
            }
        }

        function handlePageHide() {
            stopped = true;
            clear();
            document.removeEventListener("visibilitychange", handleVisibility);
            window.removeEventListener("pagehide", handlePageHide);
            window.removeEventListener("beforeunload", handlePageHide);
        }

        document.addEventListener("visibilitychange", handleVisibility);
        window.addEventListener("pagehide", handlePageHide);
        window.addEventListener("beforeunload", handlePageHide);

        return {
            schedule: schedule,
            clear: clear,
            stop: handlePageHide
        };
    }

    function sortByKickoff(matches) {
        return matches.slice().sort(function (a, b) {
            var ta = a.kickoff_utc || a.datetime_local || "";
            var tb = b.kickoff_utc || b.datetime_local || "";
            if (ta < tb) return -1;
            if (ta > tb) return 1;
            return (a.id || 0) - (b.id || 0);
        });
    }

    function applyStatusBucket(matches, bucket) {
        if (!bucket) return matches;
        return matches.filter(function (m) { return statusCategory(m.status) === bucket; });
    }

    /* ---------------- Matches page ---------------- */
    function initMatchesPage() {
        var resultsEl = $("matches-results");
        var dateInput = $("match-date");
        var prevBtn = $("date-prev");
        var nextBtn = $("date-next");
        var todayBtn = $("date-today");
        var leagueSelect = $("filter-league");
        var statusSelect = $("filter-status");
        var teamInput = $("filter-team");
        var clearBtn = $("filters-clear");
        var summaryEl = $("matches-summary");
        if (!resultsEl || !dateInput) return;

        var params = new URLSearchParams(window.location.search);
        var initialDate = params.get("date");
        var currentDate = /^\d{4}-\d{2}-\d{2}$/.test(initialDate || "") ? initialDate : todayISO();
        dateInput.value = currentDate;

        var inFlight = false;
        var debounceId = null;
        var dateCache = {};
        var lastMatches = null;
        var lastSignature = null;
        var hasLiveToday = false;
        var poller = createPollController({
            getPollState: function () {
                // Only today needs polling; other dates are static fixtures/results.
                return { enabled: currentDate === todayISO(), live: hasLiveToday };
            },
            onTick: function () { load({ refresh: true }); },
            onResume: function () { load({ refresh: true }); },
            shouldResumeRefresh: function () { return currentDate === todayISO(); }
        });

        function setSummary(text) {
            if (!summaryEl) return;
            summaryEl.innerHTML = '<span class="filters-summary-text">' + escapeHtml(text) + '</span>';
        }

        function readFilters() {
            return {
                date: dateInput.value || todayISO(),
                league_id: leagueSelect && leagueSelect.value ? leagueSelect.value : "",
                status: statusSelect && statusSelect.value ? statusSelect.value : "",
                team: teamInput && teamInput.value ? teamInput.value.trim() : ""
            };
        }

        function syncDateInUrl(date) {
            var url = new URL(window.location.href);
            url.searchParams.set("date", date);
            window.history.replaceState({}, "", url);
        }

        async function loadLeagues() {
            if (!leagueSelect) return;
            var result = await fetchLeagues();
            if (!result.ok) {
                // Keep the default option; leagues filter is optional when provider is unavailable.
                return;
            }
            var items = Array.isArray(result.payload && result.payload.data) ? result.payload.data : [];
            var options = ['<option value="">All leagues</option>'];
            items.forEach(function (comp) {
                if (!comp || !comp.matched || !comp.provider_league || !comp.provider_league.id) return;
                var id = comp.provider_league.id;
                var name = comp.name || comp.provider_league.name || ("League " + id);
                options.push('<option value="' + escapeHtml(id) + '">' + escapeHtml(name) + '</option>');
            });
            leagueSelect.innerHTML = options.join("");
        }

        function dataKeyFor(filters) {
            return filters.date + "|" + filters.league_id + "|" + filters.team;
        }

        function renderResults(filters, matches, isRefresh) {
            lastMatches = matches;
            var signature = JSON.stringify(matches);
            if (isRefresh && signature === lastSignature) return;
            lastSignature = signature;
            if (filters.date === todayISO()) {
                hasLiveToday = matches.some(function (m) { return statusCategory(m.status) === "live"; });
            }

            var filtered = applyStatusBucket(sortByKickoff(matches), filters.status);
            var label = filtered.length + " match" + (filtered.length === 1 ? "" : "es") + " for " + formatDateLong(filters.date);
            if (filters.status) label += " · " + filters.status;
            if (filters.league_id && leagueSelect) {
                var selected = leagueSelect.options[leagueSelect.selectedIndex];
                if (selected && selected.value) label += " · " + selected.text;
            }
            if (filters.team) label += " · \"" + filters.team + "\"";
            setSummary(label);

            renderGroups(resultsEl, filtered, {
                emptyTitle: "No matches found",
                emptyText: "No matches match the selected date and filters. Try another date, clear filters, or search for a different team.",
                actionLabel: "Clear filters",
                actionId: "matches-clear-empty"
            });
            var clearEmpty = $("matches-clear-empty");
            if (clearEmpty) clearEmpty.addEventListener("click", clearFilters);
        }

        async function load(options) {
            options = options || {};
            var filters = readFilters();
            // Status filtering is purely client-side: no request needed.
            if (options.statusOnly) {
                if (lastMatches) renderResults(filters, lastMatches, false);
                return;
            }
            if (inFlight) return;

            currentDate = filters.date;
            syncDateInUrl(currentDate);
            var key = dataKeyFor(filters);
            var cached = dateCache[key];
            if (!options.refresh && !options.force && cached && Date.now() - cached.fetchedAt < LOCAL_DATA_CACHE_MS) {
                renderResults(filters, cached.matches, false);
                poller.schedule();
                return;
            }

            inFlight = true;
            try {
                if (!options.refresh) {
                    resultsEl.innerHTML = loadingStateHtml("Loading matches", "Fetching fixtures for " + formatDateLong(currentDate) + "…");
                }
                setSummary("Loading matches for " + formatDateLong(currentDate) + "…");

                var result = await fetchMatches(currentDate, {
                    league_id: filters.league_id,
                    team: filters.team
                });

                if (!result.ok) {
                    var err = result.error;
                    resultsEl.innerHTML = errorStateHtml(err.title, err.text, "Try again", "matches-retry");
                    setSummary(err.title);
                    var retry = $("matches-retry");
                    if (retry) retry.addEventListener("click", function () { load({ force: true }); });
                    return;
                }

                var matches = Array.isArray(result.payload && result.payload.data) ? result.payload.data : [];
                dateCache[key] = { fetchedAt: Date.now(), matches: matches };
                renderResults(filters, matches, !!options.refresh);
            } finally {
                inFlight = false;
                poller.schedule();
            }
        }

        function clearFilters() {
            if (leagueSelect) leagueSelect.value = "";
            if (statusSelect) statusSelect.value = "";
            if (teamInput) teamInput.value = "";
            load({});
        }

        function goToDate(date) {
            dateInput.value = date;
            load({});
        }

        if (prevBtn) prevBtn.addEventListener("click", function () { goToDate(shiftDate(dateInput.value || todayISO(), -1)); });
        if (nextBtn) nextBtn.addEventListener("click", function () { goToDate(shiftDate(dateInput.value || todayISO(), 1)); });
        if (todayBtn) todayBtn.addEventListener("click", function () { goToDate(todayISO()); });
        if (dateInput) dateInput.addEventListener("change", function () { load({}); });
        if (leagueSelect) leagueSelect.addEventListener("change", function () { load({}); });
        if (statusSelect) statusSelect.addEventListener("change", function () { load({ statusOnly: true }); });
        if (clearBtn) clearBtn.addEventListener("click", clearFilters);
        if (teamInput) {
            teamInput.addEventListener("input", function () {
                window.clearTimeout(debounceId);
                debounceId = window.setTimeout(function () { load({}); }, 350);
            });
            teamInput.addEventListener("keydown", function (e) {
                if (e.key === "Enter") {
                    e.preventDefault();
                    window.clearTimeout(debounceId);
                    load({});
                }
            });
        }

        window.addEventListener("pagehide", function () { window.clearTimeout(debounceId); });

        loadLeagues();
        load({});
    }

    window.FootballHub = {
        initMatchesPage: initMatchesPage
    };
})();
