/**
 * Football Center - match data UI.
 * Uses internal Flask API routes only (/api/*). Never calls SportAPI.ai directly.
 */
(function () {
    "use strict";

    var REFRESH_INTERVAL_MS = 60000;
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

    function isValidLogoUrl(url) {
        return typeof url === "string" && /^https?:\/\//i.test(url.trim());
    }

    function teamLogoHtml(team, side) {
        var name = team && (team.name || team.short_name) || (side === "home" ? "Home" : "Away");
        var logoUrl = team && team.logo_url;
        if (isValidLogoUrl(logoUrl)) {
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
        var href = matchId ? '/match/' + encodeURIComponent(matchId) : '/matches';
        var linkLabel = matchId ? 'View match details' : 'Details coming soon';

        return '<a class="match-card match-card--' + escapeHtml(cat) + compact + '" data-match-id="' + escapeHtml(matchId) + '" data-status="' + escapeHtml(cat) + '" href="' + escapeHtml(href) + '">' +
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
                '<span class="match-card-link">' + escapeHtml(linkLabel) + '</span>' +
            '</div>' +
        '</a>';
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

    function renderCards(container, matches, options) {
        options = options || {};
        if (!matches.length) {
            container.innerHTML = emptyStateHtml(options.emptyTitle || "No matches found", options.emptyText || "There are no matches to show right now.", options.actionLabel, options.actionId);
            return;
        }
        container.innerHTML = '<div class="matches-grid">' + matches.map(function (m) { return matchCardHtml(m, options.cardOptions || {}); }).join('</div>');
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

    function fetchMatches(date, filters) {
        filters = filters || {};
        var params = new URLSearchParams();
        params.set("date", date);
        if (filters.league_id) params.set("league_id", String(filters.league_id));
        if (filters.team) params.set("team", filters.team);
        // Status is filtered client-side by category to support Live/Scheduled/Finished buckets.
        return fetchJson("/api/matches?" + params.toString());
    }

    function fetchLeagues() {
        return fetchJson("/api/leagues");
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

    /* ---------------- Home page ---------------- */
    function initHomePage() {
        var liveEl = $("live-matches");
        var todayEl = $("today-matches");
        var resultsEl = $("recent-results");
        var upcomingEl = $("upcoming-matches");
        var heroStatus = $("home-hero-status");
        var dateDisplay = $("home-date-display");
        if (!liveEl || !todayEl) return;

        var currentDate = todayISO();
        if (dateDisplay) dateDisplay.textContent = formatDateLong(currentDate);

        var inFlight = false;
        var timerId = null;

        async function load(isRefresh) {
            if (inFlight) return;
            inFlight = true;
            if (!isRefresh) {
                liveEl.innerHTML = loadingStateHtml("Loading live matches", "Checking for matches in progress…");
                todayEl.innerHTML = loadingStateHtml("Loading today's matches", "Fetching the latest fixture list…");
                if (resultsEl) resultsEl.innerHTML = loadingStateHtml("Loading results");
                if (upcomingEl) upcomingEl.innerHTML = loadingStateHtml("Loading upcoming matches");
            }

            var result = await fetchMatches(currentDate, {});
            inFlight = false;

            if (!result.ok) {
                var err = result.error;
                var actionId = "home-retry";
                var html = errorStateHtml(err.title, err.text, "Try again", actionId);
                liveEl.innerHTML = html;
                todayEl.innerHTML = errorStateHtml(err.title, err.text, "Try again", "home-retry-2");
                if (resultsEl) resultsEl.innerHTML = errorStateHtml(err.title, err.text);
                if (upcomingEl) upcomingEl.innerHTML = errorStateHtml(err.title, err.text);
                if (heroStatus) {
                    heroStatus.innerHTML = '<span class="status-dot status-dot--error" aria-hidden="true"></span><span class="status-text">' + escapeHtml(err.title) + '</span>';
                }
                bindRetry(["home-retry", "home-retry-2"], function () { load(false); });
                return;
            }

            var matches = Array.isArray(result.payload && result.payload.data) ? result.payload.data : [];
            var live = sortByKickoff(matches.filter(function (m) { return statusCategory(m.status) === "live"; }));
            var finished = sortByKickoff(matches.filter(function (m) { return statusCategory(m.status) === "finished"; })).reverse();
            var upcoming = sortByKickoff(matches.filter(function (m) { return statusCategory(m.status) === "scheduled"; }));

            if (heroStatus) {
                if (live.length > 0) {
                    heroStatus.innerHTML = '<span class="status-dot status-dot--live" aria-hidden="true"></span><span class="status-text">' + live.length + ' live match' + (live.length === 1 ? '' : 'es') + ' right now</span>';
                } else {
                    heroStatus.innerHTML = '<span class="status-dot" aria-hidden="true"></span><span class="status-text">' + matches.length + ' match' + (matches.length === 1 ? '' : 'es') + ' today</span>';
                }
            }

            renderCards(liveEl, live, {
                emptyTitle: "No live matches right now",
                emptyText: "There are no matches in progress at the moment. Check today's schedule below or browse another date.",
                actionLabel: "Browse matches",
                actionId: "home-browse-matches"
            });
            var browse = $("home-browse-matches");
            if (browse) browse.addEventListener("click", function () { window.location.href = "/matches"; });

            // Today's Matches shows upcoming/scheduled fixtures for today (no duplicates with live/results).
            renderGroups(todayEl, upcoming, {
                emptyTitle: "No upcoming matches today",
                emptyText: "There are no scheduled fixtures remaining for today. Browse another date on the matches page.",
                actionLabel: "Open matches",
                actionId: "home-open-matches"
            });
            var openMatches = $("home-open-matches");
            if (openMatches) openMatches.addEventListener("click", function () { window.location.href = "/matches"; });

            if (resultsEl) {
                renderCards(resultsEl, finished.slice(0, 12), {
                    cardOptions: { compact: true },
                    emptyTitle: "No recent results",
                    emptyText: "Finished matches for today will appear here once results are available."
                });
            }
            if (upcomingEl) {
                renderCards(upcomingEl, upcoming.slice(0, 8), {
                    cardOptions: { compact: true },
                    emptyTitle: "No upcoming matches",
                    emptyText: "Upcoming fixtures for today will appear here."
                });
            }
        }

        function bindRetry(ids, fn) {
            ids.forEach(function (id) {
                var el = $(id);
                if (el) el.addEventListener("click", fn);
            });
        }

        function startRefresh() {
            stopRefresh();
            timerId = window.setInterval(function () {
                if (document.visibilityState === "visible") {
                    load(true);
                }
            }, REFRESH_INTERVAL_MS);
        }

        function stopRefresh() {
            if (timerId) {
                window.clearInterval(timerId);
                timerId = null;
            }
        }

        function handleVisibility() {
            if (document.visibilityState === "visible") {
                load(true);
                startRefresh();
            } else {
                stopRefresh();
            }
        }

        document.addEventListener("visibilitychange", handleVisibility);
        window.addEventListener("beforeunload", function () {
            stopRefresh();
            document.removeEventListener("visibilitychange", handleVisibility);
        });

        load(false);
        startRefresh();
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
        var timerId = null;
        var debounceId = null;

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

        async function load(isRefresh) {
            if (inFlight) return;
            inFlight = true;
            var filters = readFilters();
            currentDate = filters.date;
            syncDateInUrl(currentDate);

            if (!isRefresh) {
                resultsEl.innerHTML = loadingStateHtml("Loading matches", "Fetching fixtures for " + formatDateLong(currentDate) + "…");
            }
            setSummary("Loading matches for " + formatDateLong(currentDate) + "…");

            var result = await fetchMatches(currentDate, {
                league_id: filters.league_id,
                team: filters.team
            });
            inFlight = false;

            if (!result.ok) {
                var err = result.error;
                resultsEl.innerHTML = errorStateHtml(err.title, err.text, "Try again", "matches-retry");
                setSummary(err.title);
                var retry = $("matches-retry");
                if (retry) retry.addEventListener("click", function () { load(false); });
                return;
            }

            var matches = Array.isArray(result.payload && result.payload.data) ? result.payload.data : [];
            var filtered = applyStatusBucket(sortByKickoff(matches), filters.status);

            var label = filtered.length + " match" + (filtered.length === 1 ? "" : "es") + " for " + formatDateLong(currentDate);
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

        function clearFilters() {
            if (leagueSelect) leagueSelect.value = "";
            if (statusSelect) statusSelect.value = "";
            if (teamInput) teamInput.value = "";
            load(false);
        }

        function goToDate(date) {
            dateInput.value = date;
            load(false);
        }

        function startRefresh() {
            stopRefresh();
            timerId = window.setInterval(function () {
                if (document.visibilityState === "visible") {
                    load(true);
                }
            }, REFRESH_INTERVAL_MS);
        }
        function stopRefresh() {
            if (timerId) { window.clearInterval(timerId); timerId = null; }
        }
        function handleVisibility() {
            if (document.visibilityState === "visible") {
                load(true);
                startRefresh();
            } else {
                stopRefresh();
            }
        }

        if (prevBtn) prevBtn.addEventListener("click", function () { goToDate(shiftDate(dateInput.value || todayISO(), -1)); });
        if (nextBtn) nextBtn.addEventListener("click", function () { goToDate(shiftDate(dateInput.value || todayISO(), 1)); });
        if (todayBtn) todayBtn.addEventListener("click", function () { goToDate(todayISO()); });
        if (dateInput) dateInput.addEventListener("change", function () { load(false); });
        if (leagueSelect) leagueSelect.addEventListener("change", function () { load(false); });
        if (statusSelect) statusSelect.addEventListener("change", function () { load(false); });
        if (clearBtn) clearBtn.addEventListener("click", clearFilters);
        if (teamInput) {
            teamInput.addEventListener("input", function () {
                window.clearTimeout(debounceId);
                debounceId = window.setTimeout(function () { load(false); }, 350);
            });
            teamInput.addEventListener("keydown", function (e) {
                if (e.key === "Enter") {
                    e.preventDefault();
                    window.clearTimeout(debounceId);
                    load(false);
                }
            });
        }

        document.addEventListener("visibilitychange", handleVisibility);
        window.addEventListener("beforeunload", function () {
            stopRefresh();
            document.removeEventListener("visibilitychange", handleVisibility);
            window.clearTimeout(debounceId);
        });

        loadLeagues();
        load(false);
        startRefresh();
    }

    window.FootballHub = {
        initHomePage: initHomePage,
        initMatchesPage: initMatchesPage
    };
})();
