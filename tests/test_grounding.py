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
