"""The reader picker's grouping: families in a fixed order, untested models apart, then no AI."""
from engine.ai import catalogue, limits
from ui import picker

from conftest import fake_spec


def use_catalogue(monkeypatch, specs):
    monkeypatch.setattr(catalogue, "load_catalogue", lambda path=None: specs)


def test_groups_follow_family_order_then_no_ai(monkeypatch):
    use_catalogue(monkeypatch, [fake_spec(id="gem", family="Gemini"), fake_spec(id="free", family="Free models"),
                                fake_spec(id="haiku", family="Claude"), fake_spec(id="gpt", family="OpenAI"),
                                fake_spec(id="ds", family="DeepSeek")])
    groups = picker.picker_groups()
    assert [title for title, _ in groups] == ["Claude", "OpenAI", "Gemini", "DeepSeek", "Free models", "No AI"]
    assert groups[-1][1] == [picker.NONE]
    assert picker.reader_choices() == ["haiku", "gpt", "gem", "ds", "free", picker.NONE]


def test_untested_models_appear_only_with_show_untested(monkeypatch):
    use_catalogue(monkeypatch, [fake_spec(id="haiku", family="Claude"),
                                fake_spec(id="new", family="OpenAI", passed_eval="")])
    assert [t for t, _ in picker.picker_groups()] == ["Claude", "No AI"]
    monkeypatch.setenv("SHOW_UNTESTED", "true")
    assert picker.picker_groups()[1] == ("Experimental (not yet tested)", ["new"])


def test_models_hidden_today_are_left_out(monkeypatch):
    use_catalogue(monkeypatch, [fake_spec(id="haiku", family="Claude"), fake_spec(id="gem", family="Gemini")])
    for _ in range(3):
        limits.record_quota_error("gem")
    assert picker.reader_choices() == ["haiku", picker.NONE]


def test_unknown_family_goes_last_among_listed(monkeypatch):
    use_catalogue(monkeypatch, [fake_spec(id="odd", family="Mistral"), fake_spec(id="haiku", family="Claude")])
    assert [t for t, _ in picker.picker_groups()] == ["Claude", "Mistral", "No AI"]


def test_choosing_in_one_group_moves_the_selection_out_of_the_others(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    from conftest import ROOT
    from engine import workspace

    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")      # makes the Claude entries available (no calls made)
    monkeypatch.setenv("SHOW_UNTESTED", "true")
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    untested = app.radio(key="picker_group_experimental__not_yet_tested_")
    no_ai = app.radio(key="picker_group_no_ai")
    assert no_ai.value == picker.NONE and untested.value is None   # nothing listed yet, so no AI by default
    untested.set_value("claude-sonnet").run()
    assert not app.exception
    assert app.session_state["model_id"] == "claude-sonnet"
    assert app.radio(key="picker_group_no_ai").value is None
    assert app.radio(key="picker_group_experimental__not_yet_tested_").value == "claude-sonnet"
