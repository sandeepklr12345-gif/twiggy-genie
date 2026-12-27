from twiggy.agent.intent import Preferences, parse


def test_broad_meal_does_not_become_a_menu_title():
    guess = Preferences(dish="light vegetarian lunch", cuisine="Italian", venue="Garden Cafe")
    result = parse("a light vegetarian lunch under 400", guess)
    assert (result.dish, result.cuisine, result.venue) == (None, None, None)
    assert result.veg and result.budget == 400


def test_named_items_survive_grounding():
    guess = Preferences(dish="Rava Upma", venue="Chaat Hub 1")
    result = parse("Rava Upma from Chaat Hub 1", guess)
    assert result.dish == "Rava Upma" and result.venue == "chaat hub 1"


def test_restaurant_name_is_not_a_dish():
    result = parse("Order from Dosa Junction 7, whatever they recommend", Preferences(dish="Dosa"))
    assert result.dish is None and result.venue == "dosa junction 7"


def test_unrelated_number_cannot_authorize_a_model_quantity_or_budget():
    result = parse("order rice in 30 minutes", Preferences(quantity=30, minutes=90, budget=9999))
    assert result.minutes == 30
    assert result.quantity is None and result.budget is None


def test_lists_and_venue_suffixes_survive_grounding():
    result = parse("rice from Cafe without peanuts, tree nuts and dairy under ₹1,200", Preferences())
    assert result.venue == "cafe" and result.budget == 1200
    assert result.avoid == ["dairy", "peanut", "tree nut"]
    assert parse("no eggs or soya, gluten-free", Preferences()).avoid == ["egg", "gluten", "soya"]
    assert parse("prawn curry with peanut chikki", Preferences()).avoid == []


def test_specific_food_names_are_not_broadened_by_rules():
    for name in ("egg biryani", "masla dosa", "peanut chikki", "paneer butter masala", "cold coffee"):
        assert parse("order " + name + " under 300", Preferences()).dish == name
