"""Read the Arkaden calendar. Never submit a time selection."""

import re
from datetime import datetime
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

BERLIN = ZoneInfo("Europe/Berlin")
BASE = "https://termine.staedteregion-aachen.de/auslaenderamt/"
ENTRY = BASE + "select2?md=1"
SERVICE = "Beratungs- und Antragsservice"
PLACE = "Ausländeramt Aachen - Aachen Arkaden"
TIMEOUT = (10, 30)


class QueryError(Exception):
    pass


class Captcha(QueryError):
    pass


def page(response):
    soup = BeautifulSoup(response.content, "html.parser")
    if soup.select_one(
        'input[name*="captcha" i], img[src*="captcha" i], iframe[src*="captcha" i], '
        'input[id*="captcha" i], .g-recaptcha, .h-captcha, .cf-turnstile, #challenge-form'
    ) or re.search(
        r"\bcaptcha\b|verify you are human|ich bin kein roboter|sicherheitsabfrage",
        soup.get_text(" ", strip=True), re.IGNORECASE,
    ):
        raise Captcha("官网要求验证")
    if response.status_code != 200:
        raise QueryError(f"官网 HTTP {response.status_code}")
    return soup


def service_fields(soup):
    header = soup.find("h3", string=re.compile(r"^\s*Infostelle\s*$"))
    section = header and header.find_next_sibling()
    choices = section.find_all("input", attrs={"data-tevis-cncname": SERVICE}) if section else []
    if len(choices) != 1:
        raise QueryError("无法定位 Infostelle 业务")
    choice = choices[0]
    form = choice.find_parent("form")
    if (not form or form.get("action") != "location" or form.get("method") != "get"
            or not choice.get("name", "").startswith("cnc-") or choice.has_attr("disabled")):
        raise QueryError("业务表单已变化")
    fields = {i["name"]: i.get("value") for i in form.select('input[type="hidden"][name]')}
    if not fields.get("mdt") or not fields.get("select_cnc"):
        raise QueryError("业务参数缺失")
    return {**fields, choice["name"]: "1"}


def location_fields(soup):
    info = soup.select_one("#infobox_content")
    if not info or SERVICE not in info.get_text(" ", strip=True):
        raise QueryError("地点页业务不匹配")
    matches = [
        form for form in soup.select('form[method="post"]')
        if any(dd.get_text(strip=True).split(",")[0] == PLACE for dd in form.select("dd"))
    ]
    if len(matches) != 1:
        raise QueryError("无法定位 Aachen Arkaden")
    form = matches[0]
    fields = {i["name"]: i.get("value") for i in form.select('input[type="hidden"][name]')}
    submit = form.select_one('input[type="submit"][name="select_location"]:not([disabled])')
    if form.get("action") or not fields.get("loc") or not submit or not submit.get("value"):
        raise QueryError("地点表单已变化")
    return {**fields, "select_location": submit["value"]}


def slots(soup) -> list[datetime]:
    info = soup.select_one("#infobox_content")
    summary = info.get_text(" ", strip=True) if info else ""
    if SERVICE not in summary or PLACE not in summary:
        raise QueryError("时间页业务或地点不匹配")
    buttons = soup.select(
        'form.suggestion_form button.suggest_btn[type="submit"]:enabled'
        ':not([aria-disabled="true"]):not([hidden])'
    )
    if not buttons:
        if "Kein freier Termin verfügbar" in soup.get_text(" ", strip=True):
            return []
        raise QueryError("时间页没有可用按钮或明确的无号提示")
    times = set()
    for button in buttons:
        field = button.find_parent("form").select_one('input[name="date"]')
        day = field.get("value", "") if field else ""
        clock = button.get_text(strip=True)
        if not re.fullmatch(r"\d{8} \d{2}:\d{2}", f"{day} {clock}"):
            raise QueryError("时段字段缺失")
        try:
            stamp = datetime.strptime(f"{day} {clock}", "%Y%m%d %H:%M")
        except ValueError as exc:
            raise QueryError("时段格式异常") from exc
        times.add(stamp.replace(tzinfo=BERLIN))
    return sorted(times)


def query() -> list[datetime]:
    with requests.Session() as session:
        start = page(session.get(ENTRY, timeout=TIMEOUT, allow_redirects=False))
        location = session.get(BASE + "location", params=service_fields(start),
                               timeout=TIMEOUT, allow_redirects=False)
        fields = location_fields(page(location))
        # Never follow an arbitrary redirect or POST a suggestion form.
        result = session.post(location.url, data=fields, timeout=TIMEOUT, allow_redirects=False)
        if result.status_code in (302, 303):
            target = urljoin(location.url, result.headers.get("Location", ""))
            if target != BASE + "suggest":
                raise QueryError("时间页跳转地址异常")
            result = session.get(target, timeout=TIMEOUT, allow_redirects=False)
        return slots(page(result))


if __name__ == "__main__":
    results = query()
    print(f"{len(results)} available, earliest: {results[0] if results else 'none'}")
