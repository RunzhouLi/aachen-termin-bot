from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from termin_watch.query import (
    BASE,
    BERLIN,
    ENTRY,
    PLACE,
    SERVICE,
    Captcha,
    QueryError,
    query,
)


def response(html, code=200):
    result = requests.Response()
    result._content = html.encode()
    result.status_code = code
    result.url = BASE + "location?mdt=27"
    return result


@pytest.fixture
def session():
    with patch("requests.Session") as factory:
        client = factory.return_value.__enter__.return_value
        client.post.return_value = response("", 302)
        client.post.return_value.headers["Location"] = "suggest"
        yield client


def calendar(session, name, change=lambda html: html, quantity=2):
    html = (Path(__file__).parent / "fixtures" / f"{name}.html").read_text()
    session.get.side_effect = [
        response(f'''<form method="get" action="location">
        <input type="hidden" name="mdt" value="27"><input type="hidden" name="select_cnc" value="1">
        <h3>Infostelle</h3><div><input name="cnc-6" data-tevis-cncname="Andere">
        <input name="cnc-9" data-tevis-cncname="{SERVICE}"></div></form>'''),
        response(f'''<meta charset="utf-8"><div id="infobox_content"><dl><dd>{quantity} Mal x {SERVICE}</dd></dl></div>
        <form method="post"><dd>Andere</dd><input type="hidden" name="loc" value="4"></form>
        <form method="post"><dd>{PLACE}, Trierer Straße 1</dd><input type="hidden" name="loc" value="17">
        <input type="submit" name="select_location" value="Weiter"></form>'''),
        response(change(html)),
    ]
    return query()


def test_available(session):
    assert calendar(session, "available") == [datetime(2027, 4, 5, 8, 0, tzinfo=BERLIN)]
    assert [c.args[0] for c in session.get.call_args_list] == [ENTRY, BASE + "location", BASE + "suggest"]
    assert session.get.call_args_list[1].kwargs["params"] == {"mdt": "27", "select_cnc": "1", "cnc-9": "2"}
    session.post.assert_called_once_with(BASE + "location?mdt=27",
        data={"loc": "17", "select_location": "Weiter"}, timeout=(10, 30), allow_redirects=False)


def test_empty(session):
    assert calendar(session, "empty") == []


@pytest.mark.parametrize("name,error", [("unknown", QueryError), ("challenge", Captcha)])
def test_problem(session, name, error):
    with pytest.raises(error):
        calendar(session, name)


@pytest.mark.parametrize("before,after", [
    ('type="submit"', 'type="submit" disabled'), (PLACE, "Other"), ("20270405", "20270230"),
    ("20270405", ""), ("2 Mal x", "1 Mal x"), ("2 Mal x", "12 Mal x"),
    ('value="520"', 'value="500"'), ('name="start"', 'name="other"'), ('type="submit"', 'type="submit" aria-disabled="true"'),
])
def test_unrecognized_calendar(session, before, after):
    with pytest.raises(QueryError):
        calendar(session, "available", lambda html: html.replace(before, after))


def test_redirect_cannot_book(session):
    session.post.return_value.headers["Location"] = "booking"
    with pytest.raises(QueryError, match="跳转"):
        calendar(session, "available")
    assert session.get.call_count == 2

def test_reject_single_person_at_location(session):
    with pytest.raises(QueryError, match="数量"):
        calendar(session, "available", quantity=1)
    session.post.assert_not_called()
