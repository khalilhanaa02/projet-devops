/**
 * Football Center - small UI behaviors.
 * - Theme toggle (persisted in localStorage)
 * - Mobile navigation toggle
 */
(function () {
    "use strict";

    var STORAGE_KEY = "football-hub-theme";

    function getStoredTheme() {
        try {
            return localStorage.getItem(STORAGE_KEY);
        } catch (e) {
            return null;
        }
    }

    function storeTheme(theme) {
        try {
            localStorage.setItem(STORAGE_KEY, theme);
        } catch (e) {
            /* Ignore storage errors (e.g. private mode restrictions). */
        }
    }

    function preferredTheme() {
        var stored = getStoredTheme();
        if (stored === "dark" || stored === "light") {
            return stored;
        }
        if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
            return "dark";
        }
        return "light";
    }

    function applyTheme(theme) {
        document.documentElement.setAttribute("data-theme", theme);
        var button = document.getElementById("theme-toggle");
        if (!button) {
            return;
        }
        var isDark = theme === "dark";
        button.setAttribute("aria-pressed", String(isDark));
        button.setAttribute("aria-label", isDark ? "Switch to light theme" : "Switch to dark theme");
    }

    function initThemeToggle() {
        applyTheme(preferredTheme());

        var button = document.getElementById("theme-toggle");
        if (!button) {
            return;
        }
        button.addEventListener("click", function () {
            var current = document.documentElement.getAttribute("data-theme") || "light";
            var next = current === "dark" ? "light" : "dark";
            applyTheme(next);
            storeTheme(next);
        });
    }

    function initNavToggle() {
        var toggle = document.querySelector(".nav-toggle");
        var nav = document.getElementById("site-nav");
        if (!toggle || !nav) {
            return;
        }

        toggle.addEventListener("click", function () {
            var isOpen = nav.classList.toggle("is-open");
            toggle.setAttribute("aria-expanded", String(isOpen));
            toggle.setAttribute("aria-label", isOpen ? "Close menu" : "Open menu");
        });

        // Close the menu when a real navigation link is clicked.
        nav.addEventListener("click", function (event) {
            var link = event.target.closest("a.nav-link");
            if (!link) {
                return;
            }
            nav.classList.remove("is-open");
            toggle.setAttribute("aria-expanded", "false");
            toggle.setAttribute("aria-label", "Open menu");
        });

        // Reset menu state when returning to desktop layout.
        window.addEventListener("resize", function () {
            if (window.innerWidth > 800) {
                nav.classList.remove("is-open");
                toggle.setAttribute("aria-expanded", "false");
                toggle.setAttribute("aria-label", "Open menu");
            }
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", function () {
            initThemeToggle();
            initNavToggle();
        });
    } else {
        initThemeToggle();
        initNavToggle();
    }
})();
