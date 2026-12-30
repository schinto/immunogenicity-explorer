"""Tests for the web interface (spec 001, AC9 to AC16b, AC22 to AC24).

The JSON interface belongs to slice 5; this module covers `GET /` with its
filter form, the page parameter and the pagination links, and the
unavailable-data handling.
"""

from __future__ import annotations

import csv
import html as html_module
import logging
import re
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ida.app import app, get_cohorts, reset_cohorts_cache
from ida.data import load_cohorts
from ida.models import Cohort

#: The context notice exactly as written in the page contract.
CONTEXT_NOTICE = (
    "ADA rates of different therapeutics are not comparable without their clinical context. "
    "This page serves research only and makes no medical or regulatory statement."
)

#: Footer facts required on every HTML page.
FOOTER_TEXTS = (
    "Immunogenicity Database Collaborative",
    "CC BY 4.0",
    "10.3389/fimmu.2026.1816949",
)

#: The columns `load_cohorts` requires, written exactly as in the dataset.
DATA_HEADER = (
    "IDC Row identifier",
    "Trial ID",
    "Molecule Assessed for ADA INN Name",
    "Disease Indication Category",
    "Therapeutic Route of Administration",
    "Number of Patients analyzed for ADA",
    "Number of ADA+ patients",
    "Frequency of ADA+ patients",
)

client = TestClient(app)


@pytest.fixture
def use_cohorts() -> Iterator[Callable[[list[Cohort]], TestClient]]:
    """Replace the `get_cohorts` dependency with the given cohorts."""

    def _use(cohorts: list[Cohort]) -> TestClient:
        app.dependency_overrides[get_cohorts] = lambda: cohorts
        return client

    yield _use
    app.dependency_overrides.pop(get_cohorts, None)


def without_comments(html: str) -> str:
    """Return the page with HTML comments removed, so hidden markup never counts."""
    return re.sub(r"<!--.*?-->", "", html, flags=re.S)


def element_text(html: str, element_id: str, tag: str = "p") -> str:
    """Return the stripped text of the visible element with the given id."""
    match = re.search(rf'<{tag} id="{element_id}">(.*?)</{tag}>', without_comments(html), re.S)
    assert match is not None, f"the page has no {tag} element with id {element_id!r}"
    return match.group(1).strip()


def table_body_rows(html: str) -> list[str]:
    """Return the inner HTML of every `<tr>` of the `table#cohorts` body."""
    table = re.search(r'<table id="cohorts">(.*?)</table>', without_comments(html), re.S)
    assert table is not None, "the page has no table with id 'cohorts'"
    bodies = re.findall(r"<tbody>(.*?)</tbody>", table.group(1), re.S)
    assert len(bodies) == 1, "the cohort table must have exactly one body"
    return re.findall(r"<tr>(.*?)</tr>", bodies[0], re.S)


def row_cells(row: str) -> list[str]:
    """Return the stripped text of every `<td>` of one table row.

    Data cells may carry markup attributes such as the explicit `headers`
    association required by spec 003; the assertions still read only the text.
    """
    return [cell.strip() for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]


def cells_by_header(row: str) -> dict[str, str]:
    """Return the text of every cohort cell, keyed by its associated header id.

    Spec 007 adds three context cells between Route and Patients analyzed and a
    Details cell after the rate, so the assertions address a field by its
    explicit `headers` association instead of a positional index.
    """
    cells: dict[str, str] = {}
    for attributes, content in re.findall(r"<td\b([^>]*)>(.*?)</td>", row, re.S):
        header = tag_attributes(attributes)["headers"]
        cells[header] = re.sub(r"<[^>]+>", "", content).strip()
    return cells


def details_cell(row: str) -> str:
    """Return the inner HTML of the row's Details cell, found by its header."""
    match = re.search(r'<td\b[^>]*headers="col-details"[^>]*>(.*?)</td>', row, re.S)
    assert match is not None, "the row has no Details cell"
    return match.group(1)


def details_summary(row: str) -> str:
    """Return the opening tag attributes and text of the row's native summary."""
    match = re.search(r"<summary\b([^>]*)>(.*?)</summary>", details_cell(row), re.S)
    assert match is not None, "the Details cell has no native summary"
    return match.group(1) + "|" + match.group(2).strip()


def details_body(row: str) -> str:
    """Return the text of the closed Details content of one row."""
    return re.sub(r"<[^>]+>", "", details_cell(row)).strip()


def text_of(html: str, element_id: str) -> str:
    """Return the stripped text of the `<p>` with the given id."""
    return element_text(html, element_id)


def footer_text(html: str) -> str:
    """Return the inner text of the visible page footer."""
    return element_text(html, "footer", "footer")


def context_notice_text(html: str) -> str:
    """Return the inner text of the context notice."""
    return element_text(html, "context-notice")


def synthetic_cohorts(
    make_cohort: Callable[..., Cohort], count: int, **overrides: object
) -> list[Cohort]:
    """Return `count` distinct synthetic cohorts in file order."""
    return [
        make_cohort(row_id=f"CT{index:04d}_A1_001", trial_id=f"CT{index:04d}", **overrides)
        for index in range(count)
    ]


def tag_attributes(tag: str) -> dict[str, str]:
    """Return the attributes of one HTML opening tag, keyed by name, unescaped."""
    return {
        name: html_module.unescape(value)
        for name, value in re.findall(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)="([^"]*)"', tag)
    }


def pagination_links(html: str) -> dict[str, str]:
    """Return the `href` of every link in `nav#pagination`, keyed by its text."""
    nav = re.search(r'<nav id="pagination">(.*?)</nav>', without_comments(html), re.S)
    assert nav is not None, "the page has no nav with id 'pagination'"
    links: dict[str, str] = {}
    for attributes, text in re.findall(r"<a\b([^>]*)>(.*?)</a>", nav.group(1), re.S):
        html_attributes = tag_attributes(attributes)
        assert "href" in html_attributes, "a pagination link has no href"
        links[text.strip()] = html_attributes["href"]
    return links


def form_inputs(html: str) -> dict[str, str]:
    """Return the filter form's text input values and selected options, keyed by name.

    Spec 007 keeps the INN control a text input and turns Indication category
    and Route into native selects, so the applied value of each field is the
    text input's value or the select's exactly one selected option.
    """
    form = re.search(r"<form\b([^>]*)>(.*?)</form>", without_comments(html), re.S)
    assert form is not None, "the page has no form"
    form_attributes = tag_attributes(form.group(1))
    assert form_attributes.get("method", "").lower() == "get", "the filter form must use GET"
    inputs: dict[str, str] = {}
    for raw in re.findall(r"<input\b([^>]*)>", form.group(2)):
        attributes = tag_attributes(raw)
        assert attributes.get("type") == "text", "every filter input must be a text input"
        inputs[attributes["name"]] = attributes.get("value", "")
    for select_attributes, body in re.findall(
        r"<select\b([^>]*)>(.*?)</select>", form.group(2), re.S
    ):
        name = tag_attributes(select_attributes)["name"]
        selected = [
            tag_attributes(raw)
            for raw in re.findall(r"<option\b([^>]*)>", body)
            if re.search(r"(?:^|\s)selected(?:\s|$)", raw)
        ]
        assert len(selected) == 1, f"the {name} select must have exactly one selected option"
        inputs[name] = selected[0].get("value", "")
    return inputs


def test_ac9_renders_the_thirty_fixture_cohorts(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC9: 200, HTML, 30 body rows and `30 results`."""
    response = use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert len(table_body_rows(response.text)) == 30
    assert text_of(response.text, "total") == "30 results"


def test_ac10_first_page_holds_fifty_of_120_cohorts(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC10: the first page shows PAGE_SIZE rows but the real total."""
    cohorts = list(reversed(synthetic_cohorts(make_cohort, 120)))
    response = use_cohorts(cohorts).get("/cohorts")

    rows = table_body_rows(response.text)
    assert len(rows) == 50
    assert text_of(response.text, "total") == "120 results"
    # The rows are the first page in HTML sort order.
    assert row_cells(rows[0])[0] == "CT0000"
    assert [row_cells(row)[0] for row in rows] == [f"CT{index:04d}" for index in range(50)]
    assert row_cells(rows[-1])[0] == "CT0049"


def test_ac10b_pagination_starts_with_next_only(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC10b: page 1 links to page 2 and has no Previous link."""
    cohorts = synthetic_cohorts(make_cohort, 120)
    links = pagination_links(use_cohorts(cohorts).get("/cohorts").text)

    assert "Previous" not in links
    assert links["Next"] == "?page=2"


def test_ac11_inn_filter_narrows_the_table_and_keeps_the_input(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC11: the `inn` filter narrows the table to the 4 Adalimumab rows."""
    html = use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts?inn=adalimumab").text

    rows = table_body_rows(html)
    assert len(rows) == 4
    assert all("adalimumab" in row_cells(row)[1].lower() for row in rows)
    assert text_of(html, "total") == "4 results"
    assert form_inputs(html)["inn"] == "adalimumab"


def test_ac12_unknown_inn_filter_renders_an_empty_table(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC12: a filter without matches is a 200 page with the empty notice."""
    response = use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts?inn=doesnotexist")

    assert response.status_code == 200
    assert table_body_rows(response.text) == []
    assert text_of(response.text, "total") == "0 results"
    assert text_of(response.text, "empty") == "No results"


@pytest.mark.parametrize("query", ["page=0", "page=-1", "page=abc"])
def test_ac13_invalid_page_is_rejected_with_422(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path, query: str
) -> None:
    """AC13: `page` below 1 or not an integer is answered with 422."""
    response = use_cohorts(load_cohorts(cohorts_csv)).get(f"/cohorts?{query}")

    assert response.status_code == 422


def test_ac14_page_beyond_the_last_is_empty_but_keeps_the_total(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC14: page 2 of 30 cohorts is a 200 page with no rows and the real total."""
    response = use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts?page=2")

    assert response.status_code == 200
    assert table_body_rows(response.text) == []
    assert text_of(response.text, "total") == "30 results"
    assert text_of(response.text, "empty") == "No results"
    links = pagination_links(response.text)
    assert links["Previous"] == "?page=1"
    assert "Next" not in links


def test_ac23_pagination_links_keep_the_inn_filter(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC23: Next and Previous keep `inn=adalimumab` across the pages."""
    cohorts = list(reversed(synthetic_cohorts(make_cohort, 120, inn_name="Adalimumab")))

    first = use_cohorts(cohorts).get("/cohorts?inn=adalimumab")
    first_links = pagination_links(first.text)
    assert "Previous" not in first_links
    assert first_links["Next"] == "?inn=adalimumab&page=2"
    assert form_inputs(first.text)["inn"] == "adalimumab"

    second = use_cohorts(cohorts).get("/cohorts?inn=adalimumab&page=2")
    second_links = pagination_links(second.text)
    assert second_links["Previous"] == "?inn=adalimumab&page=1"
    assert second_links["Next"] == "?inn=adalimumab&page=3"
    # Page 2 holds the 51st to the 100th matching cohort, not the first page again.
    rows = table_body_rows(second.text)
    assert len(rows) == 50
    assert row_cells(rows[0])[0] == "CT0050"
    assert [row_cells(row)[0] for row in rows] == [f"CT{index:04d}" for index in range(50, 100)]


def test_pagination_links_round_trip_filter_values_and_drop_blank_ones(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """The links encode spaces, `&` and `#` intact and omit blank filters."""
    inn = "Mab & Co #1"
    cohorts = synthetic_cohorts(make_cohort, 120, inn_name=inn)
    response = use_cohorts(cohorts).get(
        "/cohorts", params={"inn": inn, "indication": "", "route": "   "}
    )

    assert form_inputs(response.text) == {"inn": inn, "indication": "", "route": ""}
    assert pagination_links(response.text)["Next"] == "?inn=Mab+%26+Co+%231&page=2"


def test_indication_and_route_filters_are_applied_and_kept_in_pagination(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """Whitespace-padded `indication` and `route` filter independently and survive paging."""
    matching = list(
        reversed(
            synthetic_cohorts(
                make_cohort, 120, indication_category="Cancer and neoplasms", route="Subcutaneous"
            )
        )
    )
    decoys = [
        # Right route, wrong indication: fails if `indication` is ignored.
        make_cohort(
            row_id="DECOY1_A1_001",
            trial_id="DECOY1",
            indication_category="Healthy volunteers",
            route="Subcutaneous",
        ),
        # Right indication, wrong route: fails if `route` is ignored.
        make_cohort(
            row_id="DECOY2_A1_001",
            trial_id="DECOY2",
            indication_category="Cancer and neoplasms",
            route="Intravenous",
        ),
    ]
    cohorts = [*matching, *decoys]
    params = {"indication": " Cancer and neoplasms ", "route": " Subcutaneous "}

    first = use_cohorts(cohorts).get("/cohorts", params=params)
    rows = table_body_rows(first.text)
    assert len(rows) == 50
    assert text_of(first.text, "total") == "120 results"
    assert row_cells(rows[0])[0] == "CT0000"
    assert [row_cells(row)[0] for row in rows] == [f"CT{index:04d}" for index in range(50)]
    assert form_inputs(first.text) == {
        "inn": "",
        "indication": "Cancer and neoplasms",
        "route": "Subcutaneous",
    }
    first_links = pagination_links(first.text)
    assert "Previous" not in first_links
    assert first_links["Next"] == "?indication=Cancer+and+neoplasms&route=Subcutaneous&page=2"

    second = use_cohorts(cohorts).get("/cohorts", params={**params, "page": "2"})
    second_links = pagination_links(second.text)
    assert second_links["Previous"] == "?indication=Cancer+and+neoplasms&route=Subcutaneous&page=1"
    assert second_links["Next"] == "?indication=Cancer+and+neoplasms&route=Subcutaneous&page=3"
    assert row_cells(table_body_rows(second.text)[0])[0] == "CT0050"
    assert [row_cells(row)[0] for row in table_body_rows(second.text)] == [
        f"CT{index:04d}" for index in range(50, 100)
    ]


def test_ac24_filter_value_is_escaped(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC24: a script tag in a filter value never reaches the page unescaped."""
    html = (
        use_cohorts(load_cohorts(cohorts_csv))
        .get("/cohorts", params={"inn": "<script>alert(1)</script>"})
        .text
    )

    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_empty_table_renders_the_empty_notice(
    use_cohorts: Callable[[list[Cohort]], TestClient],
) -> None:
    """An empty data set renders the table with no rows and the empty notice."""
    html = use_cohorts([]).get("/cohorts").text

    assert table_body_rows(html) == []
    assert text_of(html, "total") == "0 results"
    assert text_of(html, "empty") == "No results"


def test_ac15_page_carries_footer_and_license(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC15: source attribution, license and DOI are on the page."""
    footer = footer_text(use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts").text)

    for text in FOOTER_TEXTS:
        assert text in footer


def test_ac15b_page_carries_context_notice(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC15b: the context notice is on the page exactly as specified."""
    html = use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts").text

    assert context_notice_text(html) == CONTEXT_NOTICE


def test_ac16_missing_values_render_as_dash(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC16: missing ADA+ count and rate show the en dash, never a number."""
    cohort = make_cohort(n_ada_positive=None, ada_frequency_percent=None)
    html = use_cohorts([cohort]).get("/cohorts").text

    cells = cells_by_header(table_body_rows(html)[0])
    assert cells["col-ada-positive"] == "\u2013"
    assert cells["col-ada-rate"] == "\u2013"
    for header in ("col-ada-positive", "col-ada-rate"):
        assert cells[header] not in {"0", "None", "nan"}


def test_ac16b_numbers_use_the_specified_format(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC16b: 62.7 stays `62.7`, the rate `4.0`, a whole count `25`."""
    cohorts = [
        make_cohort(row_id="CT0001_A1_001", n_ada_positive=62.7, ada_frequency_percent=4.0),
        make_cohort(row_id="CT0002_A1_001", n_ada_positive=25, ada_frequency_percent=2.36),
    ]
    html = use_cohorts(cohorts).get("/cohorts").text

    first, second = (cells_by_header(row) for row in table_body_rows(html))
    assert first["col-ada-positive"] == "62.7"
    assert first["col-ada-rate"] == "4.0"
    assert second["col-ada-positive"] == "25"
    assert second["col-ada-rate"] == "2.4"


def test_ac22_unavailable_data_answers_503_page_and_health_stays_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC22 (HTML and /health): 503 page with footer and notice; /health is 200."""
    data_dir = tmp_path / "idc"
    data_dir.mkdir()
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    reset_cohorts_cache()

    response = client.get("/cohorts")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/html")
    assert "Data not available" in response.text
    footer = footer_text(response.text)
    for text in FOOTER_TEXTS:
        assert text in footer
    assert context_notice_text(response.text) == CONTEXT_NOTICE

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


def test_ac22b_failed_load_is_not_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cohorts_csv: Path
) -> None:
    """AC22b: after providing the file, the next request succeeds without a reset."""
    data_dir = tmp_path / "idc"
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    reset_cohorts_cache()

    first = client.get("/cohorts")
    assert first.status_code == 503

    data_dir.mkdir()
    shutil.copyfile(cohorts_csv, data_dir / "clinical_trials.csv")

    second = client.get("/cohorts")
    assert second.status_code == 200
    assert text_of(second.text, "total") == "30 results"


def test_ac22b_successful_load_is_cached_until_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cohorts_csv: Path
) -> None:
    """AC22b: a successful load survives the file disappearing; reset empties it."""
    data_dir = tmp_path / "idc"
    data_dir.mkdir()
    csv_path = data_dir / "clinical_trials.csv"
    shutil.copyfile(cohorts_csv, csv_path)
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    reset_cohorts_cache()

    first = client.get("/cohorts")
    assert first.status_code == 200
    assert text_of(first.text, "total") == "30 results"

    csv_path.unlink()
    cached = client.get("/cohorts")
    assert cached.status_code == 200
    assert text_of(cached.text, "total") == "30 results"

    reset_cohorts_cache()
    after_reset = client.get("/cohorts")
    assert after_reset.status_code == 503


@pytest.mark.parametrize(
    "path",
    ["/docs", "/docs/", "/redoc", "/redoc/", "/docs/oauth2-redirect"],
)
def test_interactive_api_documentation_is_disabled(path: str) -> None:
    """`/docs`, `/redoc` and the Swagger OAuth redirect are gone, not redirected.

    Those pages are HTML without footer and context notice, so they must not be
    reachable (spec 001, page contract and AGENTS.md "on every page"). A 404 with
    no `Location` header proves the route is absent rather than moved.
    """
    no_redirect_client = TestClient(app, follow_redirects=False)

    response = no_redirect_client.get(path)

    assert response.status_code == 404, f"{path} must not be served"
    assert "location" not in response.headers, f"{path} must not redirect elsewhere"


def test_openapi_schema_is_still_served() -> None:
    """`/openapi.json` stays available and still documents `/api/cohorts`."""
    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    schema = response.json()
    assert "/api/cohorts" in schema["paths"]


def test_health_never_invokes_the_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    """`/health` is a liveness signal and never calls `get_cohorts`."""
    calls: list[tuple[object, ...]] = []

    def spy(*args: object, **kwargs: object) -> None:
        calls.append(args)
        raise AssertionError("/health must not load cohort data")

    monkeypatch.setattr("ida.app.load_cohorts", spy)
    reset_cohorts_cache()

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert calls == []


def test_failed_load_logs_the_exception_type_without_its_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A missing file is logged with its type; the message (with the path) is not."""
    data_dir = tmp_path / "missing"
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    reset_cohorts_cache()

    with caplog.at_level(logging.ERROR):
        response = client.get("/cohorts")

    assert response.status_code == 503
    messages = [record.getMessage() for record in caplog.records]
    assert any("FileNotFoundError" in message for message in messages)
    assert all(str(data_dir) not in message for message in messages)


def test_missing_column_error_message_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A `MissingColumnError` logs its message, which holds only the column name."""
    data_dir = tmp_path / "idc"
    data_dir.mkdir()
    with (data_dir / "clinical_trials.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerow(["IDC Row identifier", "Trial ID"])
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    reset_cohorts_cache()

    with caplog.at_level(logging.ERROR):
        response = client.get("/cohorts")

    assert response.status_code == 503
    messages = [record.getMessage() for record in caplog.records]
    assert any("MissingColumnError" in message for message in messages)
    assert any("Missing required column" in message for message in messages)


def test_data_format_error_answers_503_and_logs_without_the_cell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """AC22: a malformed value is a 503; the log names row and column, not the cell."""
    data_dir = tmp_path / "idc"
    data_dir.mkdir()
    with (data_dir / "clinical_trials.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(DATA_HEADER)
        writer.writerow(
            [
                "CT9999_A1_001",
                "CT9999",
                "Testmab",
                "Healthy volunteers",
                "Subcutaneous",
                "100",
                "abc",
                "5.0",
            ]
        )
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    reset_cohorts_cache()

    with caplog.at_level(logging.ERROR):
        response = client.get("/cohorts")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/html")
    assert "Data not available" in response.text
    messages = [record.getMessage() for record in caplog.records]
    assert any("DataFormatError" in message for message in messages)
    assert any("Number of ADA+ patients" in message for message in messages)
    assert any("CT9999_A1_001" in message for message in messages)
    # The malformed cell itself must never reach the log.
    assert all("abc" not in message for message in messages)


def test_spec007_html_cohort_sort_after_filters_before_paging(
    tmp_path: Path, use_cohorts: Callable[[list[Cohort]], TestClient]
) -> None:
    """Spec 007: HTML sort uses the complete key after filtering and before paging."""
    columns = [
        *DATA_HEADER,
        "Trial Arm Description",
        "Trial Arm Timepoint Description",
        "Immunogenicity Assessment Reported Up To (Days)",
        "Dosing Description",
        "ADA detection assay used",
    ]

    def measured_row(
        row_id: str,
        trial_id: str,
        inn_name: str,
        indication: str,
        route: str,
        rate: str,
        arm: str,
        horizon: str,
    ) -> list[str]:
        return [
            row_id,
            trial_id,
            inn_name,
            indication,
            route,
            "100",
            "1",
            rate,
            arm,
            "Day 1",
            horizon,
            "Dose",
            "Assay",
        ]

    plain_rates = [(index * 7 % 53) + 1 for index in range(52)]
    plain_rows = [
        measured_row(
            f"CT{100 + index:04d}_A1_001",
            f"TRIAL-{100 + index:04d}",
            ["Adalimumab", " ADALIMUMAB ", "adalimumab"][index % 3],
            "Healthy volunteers",
            "Subcutaneous",
            f"{plain_rates[index]}.0",
            "Arm A",
            "10",
        )
        for index in range(51, -1, -1)
    ]
    special_specs = [
        (1, "TRIAL-0200", "Adalimumab", " beta ", "10", 11.0),
        (2, "trial-0200", "Adalimumab", "ALPHA", "2", 12.0),
        (3, "TRIAL-0200", "Adalimumab", " alpha ", "2.5", 13.0),
        (4, "trial-0200", "Adalimumab", "Alpha", "0", 14.0),
        (5, "TRIAL-0200", "Adalimumab", "alpha", "+3", 15.0),
        (6, "trial-0200", "Adalimumab", "alpha", "3e1", 16.0),
        (7, "TRIAL-0200", "Adalimumab", "alpha", "2-5", 17.0),
        (8, "trial-0200", "Adalimumab", "alpha", "30.", 18.0),
        (9, "TRIAL-0200", "Adalimumab", "alpha", "about 2", 19.0),
        (10, "trial-0200", "Adalimumab", "alpha", "", 20.0),
        (11, "TRIAL-0200", "Adalimumab", "alpha", "2.0", 21.0),
        (12, "trial-0200", "Adalimumab", "alpha", " 10 ", 22.0),
        (13, "TRIAL-0200", "Adalimumab", "alpha", "2.50", 23.0),
        (14, "trial-0200", "Adalimumab", "alpha", "002", 24.0),
        (15, "TRIAL-0200", "Adalimumab", "", "0", 25.0),
        (16, "TRIAL-0200", "Adalimumab", "Beta", "1", 26.0),
        (17, "", "Adalimumab", "A", "0", 30.0),
        (18, "", "Adalimumab", "A", "1", 31.0),
        (19, "TRIAL-0400", "Adalimumab", "A", "5", 44.0),
        (20, "TRIAL-0400", "Adalimumab", "A", "5", 44.0),
        (21, "TRIAL-0001", "Zetamab", "A", "0", 60.0),
        (22, "TRIAL-0002", "", "A", "0", 70.0),
        (23, "TRIAL-0001", "   ", "A", "0", 71.0),
        # Trial key: NFC-equivalent identifiers must tie, so the horizon decides.
        # A key without NFC normalization orders the decomposed form first.
        (30, "TRIAL-\u00c5", "Betamab", "Arm A", "4", 80.0),
        (31, "TRIAL-A\u030a", "Betamab", "Arm A", "6", 81.0),
        # Trial key: casefold-equivalent identifiers must tie, so the horizon
        # decides. A key using lower() only orders "TRIAL-SS" first.
        (32, "TRIAL-\u00df", "Betamab", "Arm A", "1", 82.0),
        (33, "TRIAL-SS", "Betamab", "Arm A", "2", 83.0),
        # Horizon key: both values collapse to float 2.0; only exact decimals
        # separate them, and the larger value is earlier in source order.
        (34, "TRIAL-0800", "Deltamab", "Arm A", "2.0000000000000001", 84.0),
        (35, "TRIAL-0800", "Deltamab", "Arm A", "2.0", 85.0),
        # Arm key: casefold-equivalent arms must tie, so the horizon decides.
        # A key using lower() only orders "ARM-SS" first.
        (36, "TRIAL-0700", "Gammamab", "ARM-SS", "3", 86.0),
        (37, "TRIAL-0700", "Gammamab", "ARM-\u00df", "2", 87.0),
        # Arm key: NFC-equivalent arms must tie, so the horizon decides. A key
        # without NFC normalization orders the decomposed form first.
        (38, "TRIAL-0700", "Gammamab", "A\u030arm", "9", 88.0),
        (39, "TRIAL-0700", "Gammamab", "\u00c5rm", "1", 89.0),
        # Substance key: casefold-equivalent names must tie, so the trial
        # decides. A key using lower() only orders "STRASSE" first.
        (40, "TRIAL-0600", "Stra\u00dfe", "Arm A", "0", 90.0),
        (41, "TRIAL-0601", "STRASSE", "Arm A", "0", 91.0),
        # Substance key: NFC-equivalent names must tie, so the trial decides. A
        # key without NFC normalization orders the decomposed form first.
        (42, "TRIAL-0400", "\u00c5dalimumab", "Arm A", "0", 92.0),
        (43, "TRIAL-0500", "A\u030adalimumab", "Arm A", "0", 93.0),
    ]
    special_rows = [
        measured_row(
            "DUP_A1_001" if seq in {19, 20} else f"SP{seq:02d}_A1_001",
            trial,
            inn,
            "Healthy volunteers",
            "Subcutaneous",
            f"{rate:.1f}",
            arm,
            horizon,
        )
        for seq, trial, inn, arm, horizon, rate in special_specs
    ]
    decoy_rows = [
        measured_row(
            "DECOY1_A1_001",
            "DECOY-A",
            "Adalimumab",
            "Healthy volunteers",
            "Intravenous",
            "99.0",
            "Arm A",
            "0",
        ),
        measured_row(
            "DECOY2_A1_001",
            "DECOY-B",
            "Adalimumab",
            "Other indication",
            "Subcutaneous",
            "98.0",
            "Arm A",
            "0",
        ),
    ]
    input_rows = [decoy_rows[0], *plain_rows, decoy_rows[1], *special_rows]
    csv_path = tmp_path / "clinical_trials.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        writer.writerows(input_rows)

    cohorts = load_cohorts(csv_path)
    params = {"indication": " Healthy volunteers ", "route": " Subcutaneous "}

    first = use_cohorts(cohorts).get("/cohorts", params=params)
    assert first.status_code == 200
    assert text_of(first.text, "total") == "89 results"
    first_rows = table_body_rows(first.text)
    assert len(first_rows) == 50
    assert [row_cells(row)[0] for row in first_rows] == [
        f"TRIAL-{100 + index:04d}" for index in range(50)
    ]
    assert [cells_by_header(row)["col-ada-rate"] for row in first_rows] == [
        f"{plain_rates[index]:.1f}" for index in range(50)
    ]
    assert "DECOY-A" not in first.text
    assert "DECOY-B" not in first.text
    first_links = pagination_links(first.text)
    assert "Previous" not in first_links
    assert first_links["Next"] == "?indication=Healthy+volunteers&route=Subcutaneous&page=2"

    second = use_cohorts(cohorts).get("/cohorts", params={**params, "page": "2"})
    assert second.status_code == 200
    assert text_of(second.text, "total") == "89 results"
    second_rows = table_body_rows(second.text)
    assert len(second_rows) == 39
    second_links = pagination_links(second.text)
    assert second_links["Previous"] == "?indication=Healthy+volunteers&route=Subcutaneous&page=1"
    assert "Next" not in second_links

    expected_special_order = [
        4,
        2,
        11,
        14,
        3,
        13,
        12,
        5,
        6,
        7,
        8,
        9,
        10,
        16,
        1,
        15,
        19,
        20,
        17,
        18,
        32,
        33,
        30,
        31,
        35,
        34,
        37,
        36,
        39,
        38,
        40,
        41,
        21,
        42,
        43,
        23,
        22,
    ]
    specs_by_seq = {seq: (trial, rate) for seq, trial, _, _, _, rate in special_specs}
    expected_pairs = [
        (f"TRIAL-{100 + index:04d}", f"{plain_rates[index]:.1f}") for index in (50, 51)
    ]
    expected_pairs += [
        (
            "\u2013" if specs_by_seq[seq][0] == "" else specs_by_seq[seq][0],
            f"{specs_by_seq[seq][1]:.1f}",
        )
        for seq in expected_special_order
    ]
    assert [
        (cells_by_header(row)["col-trial-id"], cells_by_header(row)["col-ada-rate"])
        for row in second_rows
    ] == expected_pairs

    duplicate_rows = [
        row
        for row in second_rows
        if cells_by_header(row)["col-trial-id"] == "TRIAL-0400"
        and cells_by_header(row)["col-ada-rate"] == "44.0"
    ]
    assert len(duplicate_rows) == 2
    # The other ten displayed fields are identical in value.
    assert row_cells(duplicate_rows[0])[:10] == row_cells(duplicate_rows[1])[:10]
    # Each duplicate keeps its own 1-based source ordinal: the first record after
    # the two decoys, the 52 plain rows and 18 earlier special rows.
    first_name, second_name = (details_summary(row) for row in duplicate_rows)
    assert 'aria-label="Row details for TRIAL-0400, record 73"' in first_name
    assert 'aria-label="Row details for TRIAL-0400, record 74"' in second_name
    assert first_name.endswith("|Details") and second_name.endswith("|Details")
    assert 'id="cohort-row-73"' in details_cell(duplicate_rows[0])
    assert 'id="cohort-row-74"' in details_cell(duplicate_rows[1])

    followed = use_cohorts(cohorts).get("/cohorts" + first_links["Next"])
    assert table_body_rows(followed.text) == second_rows

    # Existing redirect, empty/reset and invalid request behavior stays intact.
    redirect = TestClient(app, follow_redirects=False).get("/?inn=testmab")
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "/cohorts?inn=testmab"
    empty = use_cohorts(cohorts).get("/cohorts?route=NoSuchRoute")
    assert empty.status_code == 200
    assert table_body_rows(empty.text) == []
    assert text_of(empty.text, "total") == "0 results"
    assert 'id="reset-filters"' in empty.text
    assert use_cohorts(cohorts).get("/cohorts?page=0").status_code == 422


CONTEXT_HEADER = (
    "Trial Arm Description",
    "Trial Arm Timepoint Description",
    "Immunogenicity Assessment Reported Up To (Days)",
    "Dosing Description",
    "ADA detection assay used",
)

#: Pinned 1,757-character dosing witness of the approved r4g open-row mockup.
LONG_DOSING_WITNESS = (
    "Atezo-g-benda: atezolizumab 840 milligrams (mg) intravenously (iv) on days 1 and 15 of "
    "cycles 2-6, during induction treatment, followed by 840 mg iv on days 1 and 2 of each "
    "month, starting with month 1, during maintenance treatment. atezo-g-chop: atezolizumab "
    "1200 mg iv on day 1 cycles 2-6, during induction treatment, followed by 840 mg iv on "
    "days 1 and 2 of each month, starting with month 1. atezo-r-chop: atezolizumab 1200 mg "
    "iv on day 1 cycles 2-8, during induction treatment, followed by 1200 mg iv on day 1 of "
    "cycles 9-25\n"
    "cyclophosphamide will be administered at a dose of 750 mg/m2 iv on day 1 of cycle 1-6/8, "
    "during induction treatment\n"
    "doxorubicin will be administered at a dose of 50 mg/m2 iv on day 1 of cycle 1-6/8, "
    "during induction treatment\n"
    "atezo-g-benda: obinutuzumab will be administered at a dose of 1000 mg iv on days 1, 8, "
    "and 15 of cycle 1 and 1000 mg iv on day 1 of cycles 2-6, during induction treatment, "
    "followed by 1000 mg iv on day 1 of every other month, starting with month 1, during "
    "maintenance treatment. atezo-g-chop: obinutuzumab will be administered at a dose of "
    "1000 mg iv on days 1, 8, and 15 of cycle 1 and 1000 mg iv on day 1 of cycles 2-6 during "
    "induction treatment, followed by 1000 mg iv on day 1 of every other month, starting "
    "with month 1 during maintenance treatment\n"
    "prednisone will be administered at a dose of 40 mg/m2 orally on days 1-5 of cycle 1-6/8, "
    "during induction treatment. prednisolone may be given if prednisone is unavailable. "
    "the 40 mg/m2 dose of prednisone on day 1 will be replaced by oral corticosteroids given "
    "as premedication on day 1 of cycle 1 (and subsequent cycles)\n"
    "vincristine will be administered at a dose of 1.4 mg/m2 (maximum 2 mg) iv on day 1 of "
    "cycle 1-6/8, during induction treatment"
)

#: The 13 measured indication categories and 6 routes of the pinned dataset.
MEASURED_INDICATIONS = (
    "Blood Disorders",
    "Cancer and neoplasms",
    "Cardiovascular",
    "Healthy Volunteer",
    "Infectious diseases",
    "Inflammation and autoimmunity",
    "Metobolic and endocrine disorders",
    "Musculoskeletal",
    "Neurological",
    "Non-inflammatory respiratory diseases",
    "Non-inflammatory skin diseases",
    "Renal and urogenital",
    "Unspecified",
)
MEASURED_ROUTES = (
    "Intramuscular",
    "Intravenous",
    "Not Applicable",
    "Ophthalmic",
    "Subcutaneous",
    "Subcutaneous or Intravenous",
)


def write_context_csv(path: Path, rows: list[list[str]]) -> Path:
    """Write a cohort CSV with the optional spec 007 context columns."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow((*DATA_HEADER, *CONTEXT_HEADER))
        writer.writerows(rows)
    return path


def select_options(html: str, field: str) -> list[dict[str, str]]:
    """Return value, label and selected state of one filter select's options."""
    match = re.search(rf'<select id="{field}"[^>]*>(.*?)</select>', without_comments(html), re.S)
    assert match is not None, f"the {field} select is missing"
    options: list[dict[str, str]] = []
    for raw in re.findall(r"<option\b([^>]*)>(.*?)</option>", match.group(1), re.S):
        attributes = tag_attributes(raw[0])
        options.append(
            {
                "value": attributes.get("value", ""),
                "label": raw[1].strip(),
                "selected": "yes" if re.search(r"(?:^|\s)selected(?:\s|$)", raw[0]) else "",
            }
        )
    return options


def test_spec007_context_fields_and_details_render_exact_source_values(
    use_cohorts: Callable[[list[Cohort]], TestClient], tmp_path: Path
) -> None:
    """AC4: the six added fields show exact text, missing stays explicit, zero stays zero."""
    long_dosing = LONG_DOSING_WITNESS
    assert len(long_dosing) == 1757
    assert long_dosing.count("\n") == 5
    csv_path = write_context_csv(
        tmp_path / "context.csv",
        [
            [
                "CT1000_A1_001",
                "CT1000",
                "Longmab",
                "Inflammation and autoimmunity",
                "Subcutaneous",
                "10",
                "2",
                "20.0",
                "Arm one",
                "Day 1",
                "0",
                long_dosing,
                "Not reported",
            ],
            [
                "CT1001_A1_001",
                "CT1001",
                "Longmab",
                "Inflammation and autoimmunity",
                "Subcutaneous",
                "10",
                "1",
                "10.0",
                "Arm two",
                "Day 2",
                "not numerically parsed",
                "",
                "",
            ],
        ],
    )
    html = use_cohorts(load_cohorts(csv_path)).get("/cohorts").text
    first, second = table_body_rows(html)

    cells = cells_by_header(first)
    assert cells["col-trial-arm"] == "Arm one"
    assert cells["col-timepoint"] == "Day 1"
    assert cells["col-assessment-through"] == "0"
    assert cells["col-patients-analyzed"] == "10"
    assert cells["col-ada-positive"] == "2"
    assert cells["col-ada-rate"] == "20.0"

    body = details_body(first)
    assert "Dosing Description" in body
    assert "Not reported" in body
    assert "CT1000_A1_001" in body
    # The whole 1,757-character value is present, line breaks included, and
    # escaped as text rather than truncated or rendered as markup.
    details_html = details_cell(first)
    dosing_match = re.search(r"<dt>Dosing Description</dt><dd>(.*?)</dd>", details_html, re.S)
    assert dosing_match is not None
    rendered_dosing = html_module.unescape(dosing_match.group(1))
    assert rendered_dosing == long_dosing
    assert rendered_dosing.count("\n") == 5
    assert "<script" not in details_html
    assay_match = re.search(r"<dt>ADA detection assay used</dt><dd>(.*?)</dd>", details_html, re.S)
    assert assay_match is not None
    assert html_module.unescape(assay_match.group(1)) == "Not reported"
    row_id_match = re.search(r"<dt>IDC Row identifier</dt><dd>(.*?)</dd>", details_html, re.S)
    assert row_id_match is not None
    assert html_module.unescape(row_id_match.group(1)) == "CT1000_A1_001"

    missing = cells_by_header(second)
    assert missing["col-trial-arm"] == "Arm two"
    assert missing["col-assessment-through"] == "not numerically parsed"
    assert "Missing" in details_body(second)


def test_spec007_duplicate_records_keep_distinct_disclosure_names(
    use_cohorts: Callable[[list[Cohort]], TestClient], tmp_path: Path
) -> None:
    """AC4: identical trial and source IDs still get two independent disclosures."""
    row = [
        "CT0003_A1_001",
        "CT0003",
        "Adalimumab",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "100",
        "5",
        "5.0",
        "Experimental: adalimumab",
        "Week 0",
        "0",
        "Dose",
        "Assay",
    ]
    csv_path = write_context_csv(tmp_path / "duplicates.csv", [row, list(row)])
    rows = table_body_rows(use_cohorts(load_cohorts(csv_path)).get("/cohorts").text)

    assert len(rows) == 2
    first, second = (details_summary(candidate) for candidate in rows)
    assert 'aria-label="Row details for CT0003, record 1"' in first
    assert 'aria-label="Row details for CT0003, record 2"' in second
    assert first != second


def test_spec007_filter_offers_cover_the_full_measured_set(
    use_cohorts: Callable[[list[Cohort]], TestClient], tmp_path: Path
) -> None:
    """AC5: the selects offer every measured value, not the current page's values."""
    rows = [
        [
            f"CT{index:04d}_A1_001",
            f"CT{index:04d}",
            "Testmab",
            indication,
            route,
            "10",
            "1",
            "10.0",
            "Arm",
            "Day 1",
            "7",
            "Dose",
            "Assay",
        ]
        for index, (indication, route) in enumerate(
            [("Blood Disorders", "Intramuscular"), ("Neurological", "Ophthalmic")]
        )
    ]
    csv_path = write_context_csv(tmp_path / "offers.csv", rows)
    html = use_cohorts(load_cohorts(csv_path)).get("/cohorts?inn=Testmab&page=1").text

    assert [option["label"] for option in select_options(html, "indication")] == [
        "All categories",
        "Blood Disorders",
        "Neurological",
    ]
    assert [option["label"] for option in select_options(html, "route")] == [
        "All routes",
        "Intramuscular",
        "Ophthalmic",
    ]
    # The INN control stays permissive text with native suggestions.
    form = re.search(r"<form\b([^>]*)>(.*?)</form>", without_comments(html), re.S)
    assert form is not None
    inn_input = re.search(r"<input\b([^>]*)>", form.group(2))
    assert inn_input is not None and tag_attributes(inn_input.group(1)).get("list") == "substances"
    datalist = re.search(r'<datalist id="substances">(.*?)</datalist>', html, re.S)
    assert datalist is not None
    assert re.findall(r'value="([^"]+)"', datalist.group(1)) == ["Testmab"]


def test_spec007_legacy_direct_select_values_stay_selected_and_escaped(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC5: a direct legacy value stays an escaped selected option, never broadened."""
    html = (
        use_cohorts(load_cohorts(cohorts_csv))
        .get("/cohorts", params={"indication": "Legacy <b>thing</b>", "route": "NoSuchRoute"})
        .text
    )

    indication = select_options(html, "indication")
    legacy = [option for option in indication if option["label"].startswith("Current URL value: ")]
    assert [option["value"] for option in legacy] == ["Legacy <b>thing</b>"]
    assert legacy[0]["label"] == "Current URL value: Legacy &lt;b&gt;thing&lt;/b&gt;"
    assert legacy[0]["selected"] == "yes"
    assert "Legacy <b>thing</b>" not in html
    assert "Current URL value: Legacy &lt;b&gt;thing&lt;/b&gt;" in html

    route = select_options(html, "route")
    legacy_route = [option for option in route if option["label"].startswith("Current URL value: ")]
    assert [option["label"] for option in legacy_route] == ["Current URL value: NoSuchRoute"]
    assert legacy_route[0]["selected"] == "yes"
    assert table_body_rows(html) == []
    assert text_of(html, "total") == "0 results"


def _raw_cell(row: str, header: str) -> str:
    """Return a row cell's unescaped source text without stripping whitespace."""
    for attributes, content in re.findall(r"<td\b([^>]*)>(.*?)</td>", row, re.S):
        if tag_attributes(attributes)["headers"] == header:
            return html_module.unescape(content)
    raise AssertionError(f"the row has no cell for {header}")


def _details_value(row: str, label: str) -> str:
    """Return the unescaped text of one Details `dd` bound to its `dt` label."""
    match = re.search(rf"<dt>{re.escape(label)}</dt><dd>(.*?)</dd>", details_cell(row), re.S)
    assert match is not None, f"the Details cell has no {label!r} entry"
    return html_module.unescape(match.group(1))


def test_spec007_context_fields_keep_nonblank_source_text_literally(
    use_cohorts: Callable[[list[Cohort]], TestClient], tmp_path: Path
) -> None:
    """AC4/D: nonblank context keeps its exact text; whitespace-only is Missing."""
    source = {
        "trial_arm": "  Arm with boundary spaces  ",
        "timepoint": "\nDay 1\n",
        "assessment_horizon": " 4 ",
        "dosing_description": "  Line 1\nLine 2  ",
        "assay": "  Assay X  ",
    }
    csv_path = write_context_csv(
        tmp_path / "literal.csv",
        [
            [
                "CT2000_A1_001",
                "CT2000",
                "Literalmab",
                "Blood Disorders",
                "Intravenous",
                "10",
                "1",
                "10.0",
                source["trial_arm"],
                source["timepoint"],
                source["assessment_horizon"],
                source["dosing_description"],
                source["assay"],
            ],
            [
                "CT2001_A1_001",
                "CT2001",
                "Literalmab",
                "Blood Disorders",
                "Intravenous",
                "10",
                "1",
                "10.0",
                "   ",
                "\t\n",
                "  ",
                " \n ",
                "   ",
            ],
        ],
    )
    html = use_cohorts(load_cohorts(csv_path)).get("/cohorts").text
    first, second = table_body_rows(html)

    assert _raw_cell(first, "col-trial-arm") == source["trial_arm"]
    assert _raw_cell(first, "col-timepoint") == source["timepoint"]
    assert _raw_cell(first, "col-assessment-through") == source["assessment_horizon"]
    assert _details_value(first, "Dosing Description") == source["dosing_description"]
    assert _details_value(first, "ADA detection assay used") == source["assay"]

    assert _raw_cell(second, "col-trial-arm") == "Missing"
    assert _raw_cell(second, "col-timepoint") == "Missing"
    assert _raw_cell(second, "col-assessment-through") == "Missing"
    assert _details_value(second, "Dosing Description") == "Missing"
    assert _details_value(second, "ADA detection assay used") == "Missing"


def test_spec007_full_measured_option_inventory_stays_complete(
    use_cohorts: Callable[[list[Cohort]], TestClient], tmp_path: Path
) -> None:
    """AC5/D: 13 categories and 6 routes plus neutral options, independent of page."""
    rows: list[list[str]] = []
    index = 0
    for indication in MEASURED_INDICATIONS:
        for route in MEASURED_ROUTES:
            rows.append(
                [
                    f"CT{index:04d}_A1_001",
                    f"CT{index:04d}",
                    "Inventorymab",
                    indication,
                    route,
                    "10",
                    "1",
                    "10.0",
                    "Arm",
                    "Day 1",
                    "7",
                    "Dose",
                    "Assay",
                ]
            )
            index += 1
    csv_path = write_context_csv(tmp_path / "inventory.csv", rows)
    html = (
        use_cohorts(load_cohorts(csv_path))
        .get(
            "/cohorts",
            params={
                "inn": "Inventorymab",
                "indication": "Cancer and neoplasms",
                "route": "Subcutaneous",
                "page": "2",
            },
        )
        .text
    )

    indications = select_options(html, "indication")
    assert [option["value"] for option in indications] == [
        "",
        *MEASURED_INDICATIONS,
    ]
    assert [option["label"] for option in indications] == [
        "All categories",
        *MEASURED_INDICATIONS,
    ]
    assert [option["value"] for option in indications if option["selected"] == "yes"] == [
        "Cancer and neoplasms"
    ]

    routes = select_options(html, "route")
    assert [option["value"] for option in routes] == ["", *MEASURED_ROUTES]
    assert [option["label"] for option in routes] == ["All routes", *MEASURED_ROUTES]
    assert [option["value"] for option in routes if option["selected"] == "yes"] == ["Subcutaneous"]

    datalist = re.search(r'<datalist id="substances">(.*?)</datalist>', html, re.S)
    assert datalist is not None
    assert re.findall(r'value="([^"]+)"', datalist.group(1)) == ["Inventorymab"]

    legacy_html = (
        use_cohorts(load_cohorts(csv_path))
        .get(
            "/cohorts",
            params={
                "indication": "Legacy <b>category</b>",
                "route": "Subcutaneous",
            },
        )
        .text
    )
    legacy_indications = select_options(legacy_html, "indication")
    assert [option["value"] for option in legacy_indications] == [
        "",
        "Legacy <b>category</b>",
        *MEASURED_INDICATIONS,
    ]
    legacy_options = [
        option for option in legacy_indications if option["label"].startswith("Current URL value: ")
    ]
    assert len(legacy_options) == 1
    assert legacy_options[0]["selected"] == "yes"
    assert legacy_options[0]["label"] == ("Current URL value: Legacy &lt;b&gt;category&lt;/b&gt;")


def test_spec007_rate_rounding_controls_stay_exact(
    use_cohorts: Callable[[list[Cohort]], TestClient], tmp_path: Path
) -> None:
    """AC4: the one-decimal rate formatter keeps `100.0` and `24.0`."""
    rows = []
    for index, (analyzed, positive, frequency) in enumerate(
        [("10", "10", "100.0"), ("25", "6", "24.0"), ("4", "0", "0.0")]
    ):
        rows.append(
            [
                f"CT{index:04d}_A1_001",
                f"CT{index:04d}",
                "Roundmab",
                "Blood Disorders",
                "Subcutaneous",
                analyzed,
                positive,
                frequency,
                "Arm",
                "Day 1",
                "14",
                "Dose",
                "Assay",
            ]
        )
    csv_path = write_context_csv(tmp_path / "rounding.csv", rows)
    html = use_cohorts(load_cohorts(csv_path)).get("/cohorts").text
    rendered = [cells_by_header(row) for row in table_body_rows(html)]
    assert [cell["col-ada-rate"] for cell in rendered] == ["100.0", "24.0", "0.0"]
    assert [cell["col-patients-analyzed"] for cell in rendered] == ["10", "25", "4"]
    assert [cell["col-ada-positive"] for cell in rendered] == ["10", "6", "0"]


def test_spec007_html_sort_notice_precedes_cohort_table(
    use_cohorts: Callable[[list[Cohort]], TestClient],
    cohorts_csv: Path,
    make_cohort: Callable[..., Cohort],
) -> None:
    """Spec 007: the approved order paragraph belongs directly above the table."""
    order_notice = (
        "Order: active substance, trial, arm, then assessment horizon in days "
        "(missing or non-numeric last within the arm); ties keep source order. "
        "Downloads and the API keep their original order, so do not match rows "
        "by page position."
    )
    paragraph = f"<p>{order_notice}</p>"
    directly_above = re.compile(re.escape(paragraph) + r'\s*<table id="cohorts">')

    unavailable = client.get("/cohorts")
    assert unavailable.status_code == 503
    assert order_notice not in unavailable.text
    assert '<table id="cohorts">' not in unavailable.text

    states = [
        use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts").text,
        use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts?inn=adalimumab").text,
        use_cohorts(synthetic_cohorts(make_cohort, 60)).get("/cohorts?page=2").text,
        use_cohorts([]).get("/cohorts").text,
    ]
    for html in states:
        assert html.count(paragraph) == 1
        assert directly_above.search(html) is not None
        assert context_notice_text(html) == CONTEXT_NOTICE
        for text in FOOTER_TEXTS:
            assert text in footer_text(html)
        assert "Downloads and the API keep their original order" in html

    empty_html = states[-1]
    reset_link = '<a id="reset-filters" class="reset-link" href="/cohorts">Reset filters</a>'
    assert empty_html.index('<p id="empty">No results</p>') < empty_html.index(paragraph)
    assert empty_html.index(reset_link) < empty_html.index(paragraph)
    assert empty_html.index(paragraph) < empty_html.index('<table id="cohorts">')

    invalid = use_cohorts(load_cohorts(cohorts_csv)).get("/cohorts?page=0")
    assert invalid.status_code == 422
    assert order_notice not in invalid.text
    assert '<table id="cohorts">' not in invalid.text
