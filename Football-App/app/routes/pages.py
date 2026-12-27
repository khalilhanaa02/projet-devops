"""Public page routes."""

from flask import Blueprint, redirect, render_template, url_for

pages_bp = Blueprint("pages", __name__)


@pages_bp.get("/")
def index():
    """Send visitors to the matches page (no home page in this edition)."""
    return redirect(url_for("pages.matches"))


@pages_bp.get("/matches")
def matches():
    """Render the matches page."""
    return render_template("matches.html", active_page="matches")


@pages_bp.get("/leagues")
def leagues():
    """Render the leagues page."""
    return render_template("leagues.html", active_page="leagues")


@pages_bp.get("/standings/<int:league_id>")
def standings(league_id: int):
    """Render the standings page shell; data is loaded via internal API."""
    if league_id <= 0:
        return render_template("standings.html", active_page="standings", league_id=None, invalid_league=True), 404
    return render_template("standings.html", active_page="standings", league_id=league_id, invalid_league=False)
