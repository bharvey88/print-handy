"""Layout of the chat panel, spool tools, cost result and sliced cards."""
from print_handy.webui import chat, cost_page, shell, sliced, spools


class _Service:
    def busy(self):
        return False

    def open_prompt(self):
        return None

    def entries(self):
        return [{"seq": 1, "kind": "operator", "content": "hello"}]


def test_chat_keeps_the_composer_in_view_and_scrolls_the_thread():
    page = chat.render_chat_page(_Service(), form_token="t", conversations=[
        {"id": "main", "title": "hello", "current": True},
    ])
    assert 'id="chat-thread"' in page
    assert page.index('id="chat-thread"') < page.index('id="live-region"')
    assert page.index('id="live-region"') < page.index('class="chat-composer"')
    assert page.index('class="chat-composer"') < page.index(">Attach a file</summary>")
    assert "scrollIntoView" not in page
    assert "printHandyPinChat" in page
    assert "scrollTop" in page
    assert "innerHTML" not in page
    assert "Start print intake" in page and 'action="/chat/attach"' in page
    assert "Upload and edit" in page and 'action="/chat/upload"' in page
    assert 'src="/static/icon-64.png"' in page
    assert ">PH<" not in page
    # The thread, not the window, is what a reply moves.
    assert "window.printHandyPinChat(false)" in chat.poll_script(1)


def test_spool_tools_sit_behind_one_disclosure_and_open_for_a_purchase():
    view = {
        "id": "garage", "name": "Garage",
        "slots": [{"slot": 1, "spool": None}],
        "shelf": [], "spools": [], "conflicts": [],
    }
    page = spools.render_spools_page(view, form_token="t")
    assert page.index("<h2>Add a spool</h2>") < page.index(">More spool tools</summary>")
    assert page.index(">More spool tools</summary>") < page.index("<h2>Assign a spool to a slot</h2>")
    assert "<h2>Spools</h2>" in page
    assert 'data-component="disclosure"' in page
    assert "Add a spool</h2>" in page.split("<h2>Assign a spool")[0]
    opened = spools.render_spools_page(view, form_token="t", error="Check the link")
    assert 'data-component="disclosure" open' in opened


def test_cost_result_leads_with_the_two_numbers():
    from print_handy import settings
    from print_handy.core import cost

    data = settings.load()
    form = {"technology": ["fdm"], "amount": ["50"], "hours": ["3"], "parts": ["1"],
            "price_per_kg": ["20"]}
    job, profile, workspace = cost_page.job_from_form(form, data)
    result = cost.compute(job, profile, workspace)
    page = cost_page.render_cost_page(data, form=form, result=result)
    assert 'class="cost-hero"' in page
    assert page.index('class="cost-hero"') < page.index("<h2>Result</h2>")
    assert f"{result.cost_per_build:.2f}" in page
    assert "per build" in page and "per part" in page
    assert "Cost per build" in page
    assert ".cost-hero" in shell.CSS


def test_sliced_cards_name_the_model_once():
    rows = [
        {"job_id": "job-1", "title": "Duplo swing", "when": "2026-03-02 10:00",
         "plates": [{"index": 0, "name": "plate_1.gcode", "size": 1200}],
         "settings_report": False, "has_source": False},
        {"job_id": "job-2", "title": "Duplo swing", "when": "2026-03-03 10:00",
         "plates": [{"index": 0, "name": "plate_1.gcode", "size": 800}],
         "settings_report": False, "has_source": False},
    ]
    page = sliced.render_sliced_page(rows)
    assert page.count("<h2>Duplo swing</h2>") == 1
    assert "2 slices" in page
    assert "plate_1.gcode" not in page
    assert page.count(">Download</a>") == 2
