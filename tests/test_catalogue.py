"""The model catalogue (config/models.toml): what is available, what visitors see, and the cost badges."""
from engine.ai import catalogue
from engine.ai.base import Usage

from conftest import fake_spec


def test_repo_catalogue_loads():
    ids = [m.id for m in catalogue.load_catalogue()]
    assert "claude-haiku" in ids and "claude-sonnet" in ids


def test_catalogue_skips_bad_blocks(tmp_path):
    path = tmp_path / "models.toml"
    path.write_text('''
[[model]]
id = "good"
label = "Good"
family = "Claude"
provider = "anthropic"
model = "claude-haiku-5-5"
api_key_env = "ANTHROPIC_API_KEY"

[[model]]
id = "no-provider"
label = "Missing provider"
model = "x"

[[model]]
id = "odd"
label = "Unknown provider"
provider = "carrier-pigeon"
model = "x"
''', encoding="utf-8")
    assert [m.id for m in catalogue.load_catalogue(path)] == ["good"]


GOOD_BLOCK = """
[[model]]
id = "good"
label = "Good"
provider = "anthropic"
model = "claude-haiku-5-5"
"""


def test_a_block_with_a_value_of_the_wrong_type_is_skipped_and_logged(tmp_path, caplog):
    path = tmp_path / "models.toml"
    path.write_text(GOOD_BLOCK + """
[[model]]
id = "quoted-price"
label = "Price typed as text"
provider = "anthropic"
model = "x"
input_price_per_mtok = "0.10"

[[model]]
id = "quoted-flag"
label = "Flag typed as text"
provider = "anthropic"
model = "x"
enabled = "false"
""", encoding="utf-8")
    assert [m.id for m in catalogue.load_catalogue(path)] == ["good"]       # "false" must not enable a model
    assert "input_price_per_mtok" in caplog.text and "enabled" in caplog.text


def test_whole_number_prices_and_unquoted_dates_are_accepted(tmp_path):
    path = tmp_path / "models.toml"
    path.write_text(GOOD_BLOCK + "input_price_per_mtok = 2\npassed_eval = 2026-12-20\n", encoding="utf-8")
    spec = catalogue.load_catalogue(path)[0]
    assert spec.input_price_per_mtok == 2.0 and spec.passed_eval == "2026-12-20"


def test_a_file_that_isnt_valid_toml_lists_no_models_instead_of_failing(tmp_path, caplog):
    path = tmp_path / "models.toml"
    path.write_text(GOOD_BLOCK + 'label = "missing quote\n', encoding="utf-8")
    assert catalogue.load_catalogue(path) == []
    assert "models.toml" in caplog.text


def test_model_is_available_only_when_its_key_is_set(monkeypatch):
    haiku = next(m for m in catalogue.load_catalogue() if m.id == "claude-haiku")
    assert not catalogue.is_available(haiku)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    assert catalogue.is_available(haiku)


def test_model_without_a_model_id_is_never_available():
    assert not catalogue.is_available(fake_spec(model=""))


def test_only_models_with_a_passed_evaluation_are_listed(monkeypatch):
    tested, untested = fake_spec(id="tested"), fake_spec(id="untested", passed_eval="")
    monkeypatch.setattr(catalogue, "load_catalogue", lambda path=None: [tested, untested])
    assert [m.id for m in catalogue.listed_models()] == ["tested"]
    assert catalogue.experimental_models() == []
    monkeypatch.setenv("SHOW_UNTESTED", "true")
    assert [m.id for m in catalogue.experimental_models()] == ["untested"]


def test_cost_usd_uses_price_per_million_tokens():
    spec = fake_spec(input_price_per_mtok=0.10, output_price_per_mtok=0.50)
    assert abs(catalogue.cost_usd(Usage(3000, 1000), spec) - 0.0008) < 1e-12


def test_cost_badge_from_measured_tokens():
    assert catalogue.cost_badge(fake_spec(), Usage(3000, 1000)) == "~$0.0008/invoice"


def test_unverified_price_shows_price_not_set():
    spec = fake_spec(verified=False, prices_checked="", input_price_per_mtok=0.0, output_price_per_mtok=0.0)
    assert catalogue.cost_badge(spec, Usage(3000, 1000)) == "price not set"


def test_free_model_badge_never_says_zero_dollars():
    spec = fake_spec(free_tier=True, input_price_per_mtok=0.0, output_price_per_mtok=0.0)
    assert catalogue.cost_badge(spec, Usage(3000, 1000)) == "Free, limited"


def test_default_model_prefers_setting_then_claude_haiku(monkeypatch):
    haiku, other = fake_spec(id="claude-haiku"), fake_spec(id="other")
    monkeypatch.setattr(catalogue, "load_catalogue", lambda path=None: [haiku, other])
    assert catalogue.default_model_id() == "claude-haiku"
    monkeypatch.setenv("AI_DEFAULT_MODEL", "other")
    assert catalogue.default_model_id() == "other"


def test_no_default_model_when_nothing_is_listed(monkeypatch):
    monkeypatch.setattr(catalogue, "load_catalogue", lambda path=None: [])
    assert catalogue.default_model_id() is None


def test_shipped_catalogue_loads_every_block_and_every_usable_entry_is_checked():
    import tomllib

    with open(catalogue.CATALOGUE_PATH, "rb") as f:
        blocks = tomllib.load(f)["model"]
    specs = catalogue.load_catalogue()
    assert len(specs) == len(blocks)                     # nothing skipped by a typo
    for spec in specs:
        if spec.enabled and spec.model:                  # could be offered to visitors once its key is set
            assert spec.verified and spec.prices_checked, f"{spec.id} needs checking against the provider's docs"


def test_shipped_catalogue_passes_nested_request_params_through():
    spec = next(s for s in catalogue.load_catalogue() if s.id == "openrouter-gpt")
    assert spec.request_params == {"extra_body": {"provider": {"require_parameters": True}}}


FREE_OPENROUTER = {   # id -> (OpenRouter model, structured output it supports, checked on openrouter.ai 2026-12-17)
    "openrouter-free": ("nvidia/nemotron-3.5-super-vl:free", "json_schema"),
    "openrouter-gemma-31b": ("google/gemma-4-31b-it:free", "json_object"),
    "openrouter-gemma-26b": ("google/gemma-4-26b-a4b-it:free", "json_object"),
}


def test_muse_ember_is_switched_off_since_openrouter_ended_its_free_version(monkeypatch):
    # From 2026-12-17 OpenRouter answers meta/muse-ember-1.1:free with 404 "unavailable for free": every read fell back.
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    spec = next(s for s in catalogue.load_catalogue() if s.id == "openrouter-muse-ember")
    assert not spec.enabled
    assert "openrouter-muse-ember" not in [m.id for m in catalogue.available_models()]


def test_an_openrouter_key_unlocks_only_the_free_models(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    unlocked = [m for m in catalogue.available_models() if m.api_key_env == "OPENROUTER_API_KEY"]
    assert [m.id for m in unlocked] == list(FREE_OPENROUTER)       # best first; the paid GPT route stays off
    for spec in unlocked:
        assert spec.family == "Free models" and spec.free_tier
        assert spec.input_price_per_mtok == 0 and spec.output_price_per_mtok == 0
        assert spec.image_input and not spec.pdf_input              # scans go in as page images


def test_free_models_ask_for_the_strictest_json_they_support_and_refuse_endpoints_that_ignore_it():
    specs = {m.id: m for m in catalogue.load_catalogue()}
    for model_id, (model, structured_output) in FREE_OPENROUTER.items():
        spec = specs[model_id]
        assert (spec.model, spec.structured_output) == (model, structured_output)
        assert spec.request_params == {"extra_body": {"provider": {"require_parameters": True}}}


def test_no_free_openrouter_model_is_offered_to_visitors_until_one_passes(monkeypatch):
    # Live evaluation 2026-12-14: Nemotron 8/9 core (fails the bar). 2026-12-17: both Gemmas took 75-90 s an
    # invoice on the free host (not completed); Muse Ember passed on 2026-12-14 but its free version is gone.
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("AI_DEFAULT_MODEL", "openrouter-muse-ember")    # the old default no longer resolves
    assert catalogue.listed_models() == []
    assert catalogue.default_model_id() is None                        # rules + OCR, no AI


def test_visitors_see_gemini_flash_lite_which_passed_the_live_accuracy_test(monkeypatch):
    # Live evaluation 2026-12-17 on the owner's free Google AI Studio key: 14/14 (10/10 core, 4/4 unseen),
    # 0 false approvals, 100% fields, 4.1 s median, 4/4 email drafts.
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    assert [m.id for m in catalogue.listed_models()] == ["gemini-flash"]
    monkeypatch.setenv("AI_DEFAULT_MODEL", "gemini-flash")
    assert catalogue.default_model_id() == "gemini-flash"
