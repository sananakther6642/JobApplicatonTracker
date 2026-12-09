"""Cold email log: follow-up date, stop rule, routes and private templates."""
import json
from datetime import date, timedelta
from pathlib import Path

import app as app_module


def _log(client, **over):
    data = {
        "name": "Test Person", "company": "Acme", "email": "t@acme.example",
        "address_source": "ad", "version": "A", "proof": "flashing",
        "sent_date": "2026-12-01",
    }
    data.update(over)
    return client.post("/cold-emails/add", data=data, follow_redirects=True)


def _rows(db, table="cold_emails"):
    return db.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()


class TestFollowUpDate:
    def test_seven_working_days_skip_weekends(self):
        assert app_module.follow_up_due(date(2026, 12, 1)) == date(2026, 12, 10)

    def test_year_end_break_is_not_working_time(self):
        # 16 to 18 December are three days, the other four come after 6 January
        assert app_module.follow_up_due(date(2026, 12, 15)) == date(2027, 1, 12)


class TestStopRule:
    def test_below_20_without_reply_continues(self):
        assert app_module.cold_email_verdict(["none"] * 19) == "go"

    def test_20_without_reply_stops(self):
        assert app_module.cold_email_verdict(["none"] * 20) == "stop"

    def test_30_with_replies_but_no_forward_slows(self):
        assert app_module.cold_email_verdict(["no"] + ["none"] * 29) == "slow"

    def test_forward_keeps_going(self):
        assert app_module.cold_email_verdict(["forward"] + ["none"] * 29) == "go"


class TestLog:
    def test_page_loads(self, client):
        assert client.get("/cold-emails").status_code == 200

    def test_saves_email_and_contact(self, client, db):
        _log(client)
        assert _rows(db)[0]["outcome"] == "none"
        assert _rows(db, "contacts")[0]["email"] == "t@acme.example"

    def test_known_address_adds_no_second_contact(self, client, db):
        _log(client)
        _log(client, email="T@acme.example")
        assert len(_rows(db, "contacts")) == 1

    def test_refuses_a_guessed_address(self, client, db):
        resp = _log(client, address_source="guessed")
        assert _rows(db) == []
        assert b"where the address came from" in resp.data

    def test_refuses_address_that_said_no(self, client, db):
        _log(client)
        client.post(f"/cold-emails/{_rows(db)[0]['id']}/update", data={"outcome": "no"})
        resp = _log(client, email="T@ACME.example")
        assert len(_rows(db)) == 1
        assert b"said no" in resp.data

    def test_follow_up_is_listed_once_due_then_cleared(self, client, db):
        _log(client, sent_date=(date.today() - timedelta(days=60)).isoformat())
        assert b"Follow up due" in client.get("/cold-emails").data
        assert b"cold email follow-up" in client.get("/").data
        client.post(f"/cold-emails/{_rows(db)[0]['id']}/followed-up")
        assert b"Follow up due" not in client.get("/cold-emails").data
        assert b"cold email follow-up" not in client.get("/").data

    def test_delete(self, client, db):
        _log(client)
        client.post(f"/cold-emails/{_rows(db)[0]['id']}/delete")
        assert _rows(db) == []


class TestOwnTemplates:
    def _path(self):
        return Path(app_module.DB).with_name("my_email_templates.json")

    def test_listed_on_emails_page(self, client):
        self._path().write_text(json.dumps(
            [{"title": "My own opener", "subject": "Hi", "body": "Text"}]))
        assert b"My own opener" in client.get("/email-templates").data

    def test_broken_file_does_not_break_the_page(self, client):
        self._path().write_text("{not json")
        assert client.get("/email-templates").status_code == 200
