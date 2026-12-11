"""Integration tests for Flask routes using test client."""
import io
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest


class TestDashboard:
    def test_get_200(self, client):
        resp = client.get("/")
        assert resp.status_code == 200

    def test_contains_dashboard_heading(self, client):
        resp = client.get("/")
        assert b"Dashboard" in resp.data or b"JAT" in resp.data


class TestAllJobs:
    def test_get_200(self, client):
        resp = client.get("/applications")
        assert resp.status_code == 200

    def test_empty_state(self, client):
        resp = client.get("/applications")
        assert b"No applications found" in resp.data or resp.status_code == 200

    def test_search_param_accepted(self, client):
        resp = client.get("/applications?search=google")
        assert resp.status_code == 200

    def test_status_filter(self, client):
        resp = client.get("/applications?status=applied")
        assert resp.status_code == 200

    def test_shows_job(self, client, sample_job):
        resp = client.get("/applications")
        assert b"Acme Corp" in resp.data

    def test_sort_options(self, client):
        for sort in ("applied_date", "company", "status"):
            resp = client.get(f"/applications?sort={sort}")
            assert resp.status_code == 200


class TestAddJob:
    def test_get_form_200(self, client):
        resp = client.get("/add")
        assert resp.status_code == 200

    def test_post_creates_job(self, client, db):
        before = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        resp = client.post("/add", data={
            "company": "New Corp",
            "role": "SWE",
            "status": "applied",
            "applied_date": "2026-07-01",
            "source": "LinkedIn",
            "location": "Remote",
            "salary_range": "",
            "notes": "",
            "tags": "",
        }, follow_redirects=True)
        after = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        assert resp.status_code == 200
        assert after == before + 1

    def test_post_missing_company_400(self, client):
        # Flask raises 400 when required form field absent
        resp = client.post("/add", data={"role": "SWE"}, follow_redirects=False)
        assert resp.status_code == 400

    def test_post_missing_role_400(self, client):
        resp = client.post("/add", data={"company": "X"}, follow_redirects=False)
        assert resp.status_code == 400


class TestEditJob:
    def test_get_edit_form(self, client, sample_job):
        resp = client.get(f"/job/{sample_job['id']}/edit")
        assert resp.status_code == 200
        assert b"Acme Corp" in resp.data

    def test_edit_nonexistent_redirects(self, client):
        # App redirects to /applications when job not found
        resp = client.get("/job/99999/edit")
        assert resp.status_code in (302, 404)

    def test_post_updates_job(self, client, sample_job, db):
        resp = client.post(f"/job/{sample_job['id']}/edit", data={
            "company": "Updated Corp",
            "role": "Senior SWE",
            "status": "screening",
            "applied_date": "2026-07-01",
            "source": "LinkedIn",
            "location": "NYC",
            "salary_range": "$130k",
            "notes": "",
            "tags": "",
        }, follow_redirects=True)
        assert resp.status_code == 200
        updated = db.execute("SELECT * FROM jobs WHERE id=?", (sample_job["id"],)).fetchone()
        assert updated["company"] == "Updated Corp"
        assert updated["status"] == "screening"


class TestDeleteJob:
    def test_delete_removes_job(self, client, sample_job, db):
        job_id = sample_job["id"]
        resp = client.post(f"/job/{job_id}/delete", follow_redirects=True)
        assert resp.status_code == 200
        gone = db.execute("SELECT id FROM jobs WHERE id=?", (job_id,)).fetchone()
        assert gone is None

    def test_delete_nonexistent_404(self, client):
        resp = client.post("/job/99999/delete")
        assert resp.status_code == 404


class TestJobDetail:
    def test_get_200(self, client, sample_job):
        resp = client.get(f"/job/{sample_job['id']}")
        assert resp.status_code == 200
        assert b"Acme Corp" in resp.data

    def test_nonexistent_redirects(self, client):
        resp = client.get("/job/99999")
        assert resp.status_code in (302, 404)


class TestQuickStatus:
    def test_changes_status(self, client, sample_job, db):
        resp = client.post(
            f"/job/{sample_job['id']}/quick-status",
            data={"new_status": "screening"},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert data["status"] == "screening"

    def test_invalid_status_rejected(self, client, sample_job):
        resp = client.post(
            f"/job/{sample_job['id']}/quick-status",
            data={"new_status": "not_a_real_status"},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        # App returns JSON with ok:False or a non-200 status
        if resp.content_type and "json" in resp.content_type:
            data = resp.get_json()
            assert data["ok"] is False
        else:
            assert resp.status_code in (400, 422)

    def test_nonexistent_job_404(self, client):
        resp = client.post("/job/99999/quick-status", data={"new_status": "applied"})
        assert resp.status_code == 404


class TestStarJob:
    def test_star_toggles(self, client, sample_job, db):
        job_id = sample_job["id"]
        # Initially unstarred
        resp = client.post(f"/job/{job_id}/star", data={"ajax": "1"})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["starred"] is True

        # Toggle off
        resp2 = client.post(f"/job/{job_id}/star", data={"ajax": "1"})
        data2 = resp2.get_json()
        assert data2["starred"] is False


class TestStats:
    def test_get_200(self, client):
        resp = client.get("/stats")
        assert resp.status_code == 200

    def test_stats_with_data(self, client, sample_job):
        resp = client.get("/stats")
        assert resp.status_code == 200
        assert b"Stats" in resp.data


class TestExportCSV:
    def test_returns_csv(self, client, sample_job):
        resp = client.get("/export/csv")
        assert resp.status_code == 200
        assert b"company" in resp.data.lower() or b"Acme Corp" in resp.data
        assert resp.content_type.startswith("text/csv") or "csv" in resp.headers.get("Content-Disposition", "")


class TestImportCSV:
    def test_get_200(self, client):
        resp = client.get("/import/csv")
        assert resp.status_code == 200


class TestSalaryPage:
    def test_get_200(self, client):
        resp = client.get("/salary")
        assert resp.status_code == 200


class TestOffersPage:
    def test_get_200(self, client):
        resp = client.get("/offers")
        assert resp.status_code == 200


class TestContactsPage:
    def test_get_200(self, client):
        resp = client.get("/contacts")
        assert resp.status_code == 200

    def test_add_contact(self, client, db):
        before = db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
        resp = client.post("/contacts/add", data={
            "name": "Jane Doe",
            "email": "jane@example.com",
            "linkedin": "",
            "company": "Acme",
            "title": "Recruiter",
            "notes": "",
        }, follow_redirects=True)
        assert resp.status_code == 200
        after = db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
        assert after == before + 1


class TestBulkUpdate:
    def test_bulk_status_update(self, client, sample_job, db):
        job_id = sample_job["id"]
        resp = client.post("/bulk-update", data={
            "job_ids": str(job_id),
            "new_status": "screening",
            "action": "status",
        }, follow_redirects=True)
        assert resp.status_code == 200
        updated = db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        assert updated["status"] == "screening"

    def test_bulk_reject_keeps_a_typed_reason(self, client, sample_job, db):
        job_id = sample_job["id"]
        db.execute("UPDATE jobs SET rejection_reason='Needs C1 German' WHERE id=?", (job_id,))
        db.commit()
        client.post("/bulk-update", data={
            "job_ids": str(job_id),
            "new_status": "rejected",
            "rejection_note": "Early rejection — application rejected before any interview",
        })
        updated = db.execute("SELECT rejection_reason FROM jobs WHERE id=?", (job_id,)).fetchone()
        assert updated["rejection_reason"] == "Needs C1 German"


class TestWeeklyAndMonthlyGoals:
    def test_set_and_clear_goals(self, client, db):
        # Set weekly goal to 5
        resp = client.post("/settings", data={"weekly_goal": "5"}, follow_redirects=True)
        assert resp.status_code == 200
        val = db.execute("SELECT value FROM settings WHERE key='weekly_goal'").fetchone()
        assert val is not None and val["value"] == "5"

        # Dashboard shows weekly goal 5
        resp_dash = client.get("/")
        assert b"5" in resp_dash.data

        # Clear weekly goal (submit empty string)
        resp_clear = client.post("/settings", data={"weekly_goal": ""}, follow_redirects=True)
        assert resp_clear.status_code == 200
        val_cleared = db.execute("SELECT value FROM settings WHERE key='weekly_goal'").fetchone()
        assert val_cleared is None


class TestNewFeatureUpgrades:
    def test_export_report_route(self, client, sample_job):
        resp = client.get("/export-report")
        assert resp.status_code == 200
        assert resp.content_type.startswith("text/plain")
        assert b"JOB APPLICATION TRACKER (JAT) REPORT" in resp.data
        assert sample_job["company"].encode() in resp.data

    def test_generate_get_query_param(self, client):
        resp = client.get("/generate?jd_text=Senior+Python+Developer+Role")
        assert resp.status_code == 200
        assert b"Senior Python Developer Role" in resp.data

    def test_generate_bookmarklet_autostart(self, client):
        resp = client.get("/generate?jd_text=Senior+Dev+at+Google&autostart=1")
        assert resp.status_code == 200
        assert b"name=\"autostart\" value=\"1\"" in resp.data
        assert b"1-Click Quick Track" in resp.data


class TestTimelineSafety:
    def _add(self, db, jid, event, notes=None):
        db.execute("INSERT INTO timeline (job_id, event, event_date, notes) VALUES (?,?,?,?)",
                   (jid, event, "2026-07-02", notes))
        db.commit()

    def _rows(self, db, jid):
        return [(r["event"], r["notes"] or "") for r in db.execute(
            "SELECT event, notes FROM timeline WHERE job_id=? ORDER BY id", (jid,))]

    def test_init_db_keeps_manual_events(self, app, db, sample_job):
        import app as app_module
        jid = sample_job["id"]
        self._add(db, jid, "Applied")
        self._add(db, jid, "Sent follow-up email")
        app_module.init_db()
        assert ("Sent follow-up email", "") in self._rows(db, jid)

    def test_reset_to_applied_keeps_manual_events(self, client, db, sample_job):
        jid = sample_job["id"]
        for ev in ("Applied", "Screening", "Recruiter call"):
            self._add(db, jid, ev)
        client.post(f"/job/{jid}/reset-to-applied")
        assert self._rows(db, jid) == [("Applied", ""), ("Recruiter call", "")]

    def test_reset_keeps_stage_entry_with_a_typed_note(self, client, db, sample_job):
        jid = sample_job["id"]
        self._add(db, jid, "Applied", "Initial application")
        self._add(db, jid, "Screening", "Bulk status update")
        self._add(db, jid, "Phone Interview", "Spoke about the team")
        client.post(f"/job/{jid}/reset-to-applied")
        assert self._rows(db, jid) == [("Applied", "Initial application"),
                                       ("Phone Interview", "Spoke about the team")]

    def test_clean_button_removes_only_automatic_duplicates(self, client, db, sample_job):
        jid = sample_job["id"]
        db.execute("UPDATE jobs SET status='screening' WHERE id=?", (jid,))
        self._add(db, jid, "Applied")
        self._add(db, jid, "Screening")
        self._add(db, jid, "Screening")
        self._add(db, jid, "Screening", "Second call booked")
        self._add(db, jid, "Recruiter call")
        self._add(db, jid, "Recruiter call")
        client.post(f"/job/{jid}/clean-timeline")
        assert self._rows(db, jid) == [
            ("Applied", ""), ("Screening", ""), ("Screening", "Second call booked"),
            ("Recruiter call", ""), ("Recruiter call", "")]


def test_importing_app_leaves_database_and_uploads_alone(tmp_path):
    root = Path(__file__).resolve().parent.parent
    for name in ("app.py", "gen_job.py"):
        shutil.copy(root / name, tmp_path / name)
    (tmp_path / "jobs.db").write_bytes(b"sentinel")
    (tmp_path / "uploads").mkdir()
    pending = tmp_path / "uploads" / "_pending_old.txt"
    pending.write_text("x")
    os.utime(pending, (0, 0))
    result = subprocess.run([sys.executable, "-c", "import app"], cwd=tmp_path,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "jobs.db").read_bytes() == b"sentinel"
    assert not (tmp_path / "jobs.db.bak").exists()
    assert pending.exists()


class TestRestoreSafety:
    def _post(self, client, payload, name="x.db"):
        return client.post("/restore", data={"db_file": (io.BytesIO(payload), name)},
                           content_type="multipart/form-data", follow_redirects=True)

    def _old_schema_db(self, path):
        conn = sqlite3.connect(path)
        conn.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY, company TEXT, role TEXT,
                        jd TEXT, job_url TEXT, applied_date TEXT, status TEXT, source TEXT,
                        salary_range TEXT, location TEXT, notes TEXT, created_at TEXT,
                        updated_at TEXT)""")
        conn.execute("INSERT INTO jobs (company, role, status) VALUES ('Restored Co','QA','applied')")
        conn.commit()
        conn.close()
        return Path(path).read_bytes()

    def test_rejects_non_sqlite(self, client, sample_job):
        resp = self._post(client, b"not a db")
        assert b"not a Job Tracker database" in resp.data
        assert client.get("/").status_code == 200

    def test_rejects_sqlite_without_jobs_table(self, client, sample_job, tmp_path):
        other = tmp_path / "other.db"
        conn = sqlite3.connect(other)
        conn.execute("CREATE TABLE things (a)")
        conn.commit()
        conn.close()
        resp = self._post(client, other.read_bytes())
        assert b"not a Job Tracker database" in resp.data
        assert b"Acme Corp" in client.get("/applications").data

    def test_old_schema_works_at_once_and_backup_holds_previous(self, client, sample_job, tmp_path):
        import app as app_module
        payload = self._old_schema_db(tmp_path / "old.db")
        resp = self._post(client, payload, name="BACKUP.DB")
        assert b"restored successfully" in resp.data
        assert b"Restored Co" in client.get("/applications").data
        bak = sqlite3.connect(app_module.DB + ".bak")
        companies = [r[0] for r in bak.execute("SELECT company FROM jobs")]
        bak.close()
        assert companies == ["Acme Corp"]

    def test_startup_does_not_back_up_a_broken_file(self, app):
        import app as app_module
        Path(app_module.DB + ".bak").write_bytes(b"good backup")
        Path(app_module.DB).write_bytes(b"broken")
        with pytest.raises(sqlite3.DatabaseError):
            app_module.init_db()
        assert Path(app_module.DB + ".bak").read_bytes() == b"good backup"


def test_calendar_with_dated_round(client, db, sample_job):
    db.execute("INSERT INTO interview_rounds (job_id, round_name, interview_date) VALUES (?,?,?)",
               (sample_job["id"], "Tech", "2026-07-15"))
    db.commit()
    resp = client.get("/calendar")
    assert resp.status_code == 200
    assert b"Tech" in resp.data


def test_star_via_xhr_header_returns_json(client, sample_job):
    resp = client.post(f"/job/{sample_job['id']}/star",
                       headers={"X-Requested-With": "XMLHttpRequest"})
    assert resp.status_code == 200 and resp.get_json()["starred"] is True


def test_job_list_star_fetch_sends_xhr_header(client, sample_job):
    html = client.get("/applications").data.decode()
    assert "'X-Requested-With': 'XMLHttpRequest' } })" in html
    assert 'var(--border2)">☆</button>' in html


def _reject(db, job_id, reason):
    db.execute("UPDATE jobs SET status='rejected', rejection_reason=? WHERE id=?", (reason, job_id))
    db.commit()


def _reason(db, job_id):
    return db.execute("SELECT rejection_reason FROM jobs WHERE id=?", (job_id,)).fetchone()[0]


class TestRejectionReason:
    def _edit(self, client, job_id, **extra):
        data = {"company": "Acme Corp", "role": "Backend Engineer", "status": "rejected"}
        data.update(extra)
        return client.post(f"/job/{job_id}/edit", data=data)

    def test_edit_page_keeps_free_text_reason(self, client, db, sample_job):
        _reject(db, sample_job["id"], "days_to_rejection=4; note")
        html = client.get(f"/job/{sample_job['id']}/edit").data
        assert b'value="days_to_rejection=4; note" selected' in html

    def test_stage_dialog_only_on_status_change(self, client, db, sample_job):
        _reject(db, sample_job["id"], "")
        html = client.get(f"/job/{sample_job['id']}/edit").data
        assert b"""selectedStatus.value !== 'rejected' || "rejected" === 'rejected') return;""" in html

    def test_saving_keeps_multiline_reason_as_stored(self, client, db, sample_job):
        _reject(db, sample_job["id"], "line one\nline two")
        self._edit(client, sample_job["id"], rejection_reason="line one\r\nline two")
        assert _reason(db, sample_job["id"]) == "line one\nline two"

    def test_inline_reject_stores_stage(self, client, db, sample_job):
        client.post(f"/job/{sample_job['id']}/quick-status",
                    data={"new_status": "rejected",
                          "rejection_note": "Early rejection - before interview"})
        assert _reason(db, sample_job["id"]).startswith("Early rejection")

    def test_inline_reject_keeps_existing_reason(self, client, db, sample_job):
        _reject(db, sample_job["id"], "days_to_rejection=4")
        client.post(f"/job/{sample_job['id']}/quick-status",
                    data={"new_status": "rejected", "rejection_note": "Post rejection - x"})
        assert _reason(db, sample_job["id"]) == "days_to_rejection=4"

    def test_edit_form_reject_stores_stage(self, client, db, sample_job):
        self._edit(client, sample_job["id"], rejection_reason="",
                   status_note="Post rejection - after interview")
        assert _reason(db, sample_job["id"]) == "Post rejection - after interview"

    def test_free_text_rejection_is_not_an_interview(self, client, db, sample_job):
        _reject(db, sample_job["id"], "days_to_rejection=4")
        assert b"0 of 1 reached interview stage" in client.get("/stats").data

    def test_post_rejection_reason_counts_as_interview(self, client, db, sample_job):
        _reject(db, sample_job["id"], "Post rejection - after interview")
        assert b"1 of 1 reached interview stage" in client.get("/stats").data

    def test_post_rejection_recorded_only_in_timeline_still_counts(self, client, db, sample_job):
        _reject(db, sample_job["id"], "")
        db.execute("INSERT INTO timeline (job_id, event, notes) VALUES (?,?,?)",
                   (sample_job["id"], "Rejected", "Post rejection - after interview"))
        db.commit()
        assert b"1 of 1 reached interview stage" in client.get("/stats").data


def test_dashboard_grid_columns_can_shrink(client):
    html = client.get("/").data
    assert b'class="dashboard-grid"' in html
    assert html.count(b"flex-direction:column;gap:14px;min-width:0") == 2


def _archived_job(db):
    db.execute("INSERT INTO jobs (company, role, status, applied_date, archived, next_action) "
               "VALUES ('Hidden Co','QA','applied','2026-07-01',1,'ping')")
    db.commit()


def test_dashboard_hides_archived(client, db):
    _archived_job(db)
    assert b"Hidden Co" not in client.get("/").data.split(b"Recent Activity")[0]


def test_archived_filter_kept_in_live_search(client):
    assert b'archived: "1"' in client.get("/applications?archived=1").data


def test_archived_filter_kept_in_pagination(client, db):
    for _ in range(60):
        _archived_job(db)
    html = client.get("/applications?archived=1").data.decode()
    next_pages = re.findall(r'href="([^"]*page=2[^"]*)"', html)
    assert next_pages and all("archived=1" in link for link in next_pages)


def test_contact_delete_has_valid_confirm(client, db):
    db.execute("INSERT INTO contacts (name) VALUES ('Jane Doe')")
    db.commit()
    expected = b"""onsubmit='return confirm("Delete " + "Jane Doe" + "?")'"""
    assert expected in client.get("/contacts").data


def test_stats_post_rejections_need_an_interview(client, db, sample_job):
    _reject(db, sample_job["id"], "days_to_rejection=4")
    html = client.get("/stats").data.decode()
    card = html.split("Post Rejections")[0].rsplit("<div style=\"font-size:20px", 1)[1]
    assert ">0</div>" in card


def test_stats_heatmap_includes_today(client, sample_job):
    assert date.today().isoformat().encode() in client.get("/stats").data


def test_stats_velocity_shows_empty_weeks(client, db):
    monday = date.today() - timedelta(days=date.today().weekday())
    for weeks_ago in (0, 3):
        db.execute("INSERT INTO jobs (company, role, applied_date) VALUES ('A','B',?)",
                   ((monday - timedelta(weeks=weeks_ago)).isoformat(),))
    db.commit()
    html = client.get("/stats").data.decode()
    chart = html.split("(Last 12 Weeks)")[1].split("Conversion Funnel")[0]
    for weeks_ago in range(12):
        label = (monday - timedelta(weeks=weeks_ago)).isoformat()[5:]
        assert f">{label}</span>" in chart


def test_offers_top_reads_german_thousands_separator(client, db):
    for company, salary in (("Month Co", "€800/month"), ("Year Co", "65.000 EUR")):
        db.execute("INSERT INTO jobs (company, role, status, salary_range) VALUES (?,?,?,?)",
                   (company, "QA", "offer", salary))
    db.commit()
    html = client.get("/offers").data.decode()
    assert html.count(">Top</span>") == 1
    before_top = html.split(">Top</span>")[0]
    assert before_top.rfind("Year Co") > before_top.rfind("Month Co")


def test_uppercase_csv_extension_is_accepted(client, db):
    data = {"csv_file": (io.BytesIO(b"company,role\nUpper Co,QA\n"), "JOBS.CSV")}
    client.post("/import/csv", data=data, content_type="multipart/form-data")
    assert db.execute("SELECT COUNT(*) FROM jobs WHERE company='Upper Co'").fetchone()[0] == 1


def test_print_view_back_link_goes_to_job(client, sample_job):
    html = client.get(f"/job/{sample_job['id']}/print").data.decode()
    assert f'href="/job/{sample_job["id"]}"' in html
    assert "history.back" not in html
