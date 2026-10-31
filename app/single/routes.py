import random

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import SingleRun
from ..services import single_game as game
from ..services.content_store import DIFF_NAMES, DIFFICULTIES, script_title

bp = Blueprint("single", __name__)


def _progress(user_id):
    store = current_app.extensions["content"]
    out = []
    for key, name in DIFFICULTIES:
        scripts = store.list_scripts(key)
        cleared = game.cleared_set(user_id, key)
        for s in scripts:
            s["cleared"] = s["file"] in cleared
        done = sum(1 for s in scripts if s["cleared"])
        out.append({"key": key, "name": name, "scripts": scripts, "done": done, "total": len(scripts),
                    "all": bool(scripts) and done == len(scripts)})
    return out


def _own_run(run_id):
    run = db.session.get(SingleRun, run_id)
    if not run or run.user_id != current_user.id:
        abort(404)
    return run


@bp.route("/single")
@login_required
def select():
    return render_template("single/select.html", diffs=_progress(current_user.id))


@bp.route("/single/progress")
@login_required
def progress():
    return render_template("single/progress.html", diffs=_progress(current_user.id))


@bp.route("/single/<difficulty>/pick")
@login_required
def pick(difficulty):
    if difficulty not in DIFF_NAMES:
        abort(404)
    if not game.all_cleared(current_user.id, difficulty):
        flash("全破這個難度後才能自選腳本", "error")
        return redirect(url_for("single.select"))
    diff = next(d for d in _progress(current_user.id) if d["key"] == difficulty)
    return render_template("single/pick.html", diff=diff)


@bp.route("/single/start", methods=["POST"])
@login_required
def start():
    difficulty = request.form.get("difficulty", "")
    if difficulty not in DIFF_NAMES:
        abort(400)
    chosen = request.form.get("script", "")
    store = current_app.extensions["content"]
    retry = request.form.get("retry_run", "")
    if retry.isdigit():
        old = db.session.get(SingleRun, int(retry))
        if old and old.user_id == current_user.id and old.difficulty == difficulty:
            run = game.new_run(current_user, difficulty, old.script_file)
            if run:
                return redirect(url_for("single.play", run_id=run.id))
    if chosen:
        if not game.all_cleared(current_user.id, difficulty):
            flash("全破這個難度後才能自選腳本", "error")
            return redirect(url_for("single.select"))
        if chosen == "__random__":
            files = [s["file"] for s in store.list_scripts(difficulty)]
            chosen = random.choice(files) if files else ""
        script = chosen
    else:
        script = game.pick_script(current_user.id, difficulty)
        if script is None:
            if not store.list_scripts(difficulty):
                flash("這個難度還沒有腳本，請服主新增", "error")
                return redirect(url_for("single.select"))
            flash(f"恭喜！{DIFF_NAMES[difficulty]}難度已全破，現在可以自選腳本", "ok")
            return redirect(url_for("single.pick", difficulty=difficulty))
    run = game.new_run(current_user, difficulty, script)
    if run is None:
        flash("腳本讀取失敗", "error")
        return redirect(url_for("single.select"))
    return redirect(url_for("single.play", run_id=run.id))


@bp.route("/single/play/<int:run_id>")
@login_required
def play(run_id):
    run = _own_run(run_id)
    if run.result != "playing":
        return redirect(url_for("single.review", run_id=run.id))
    return render_template("single/play.html", run=run, opp_name=script_title(run.script_file),
                           diff_name=DIFF_NAMES.get(run.difficulty, ""),
                           aura=run.state.get("aura", 50), translator=run.state.get("translator", False),
                           translator_pct=int(current_app.config["TRANSLATOR_EXP_RATIO"] * 100),
                           end_seconds=current_app.config["END_REDIRECT_SECONDS"],
                           aura_max=current_app.config["AURA_MAX"])


@bp.route("/api/single/<int:run_id>/next", methods=["POST"])
@login_required
def api_next(run_id):
    return jsonify(game.next_step(_own_run(run_id)))


@bp.route("/api/single/<int:run_id>/answer", methods=["POST"])
@login_required
def api_answer(run_id):
    data = request.get_json(silent=True) or {}
    answers = data.get("answers") or []
    if not isinstance(answers, list):
        answers = []
    answers = [str(a) for a in answers]
    return jsonify(game.answer(_own_run(run_id), answers, gave_up=bool(data.get("timeout"))))


@bp.route("/single/review/<int:run_id>")
@login_required
def review(run_id):
    run = _own_run(run_id)
    rows, total = game.review_rows(run)
    return render_template("single/review.html", run=run, rows=rows, total=total,
                           opp_name=script_title(run.script_file), diff_name=DIFF_NAMES.get(run.difficulty, ""))
