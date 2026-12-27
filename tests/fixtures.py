"""Synthetic menu shared by isolated tests."""
from twiggy.catalog import Catalog

point = dict(lat=12.97, lon=77.59)
shop = dict(id="r", name="Cafe", city="Bengaluru", cuisines=["Indian"],
            opens=0, closes=1440, rating=4.5, **point)
dish = dict(id="d", restaurant="r", name="Rice", diet="veg", jain=True,
            allergens=[], price=150, prep=10, spice=3)
sample = Catalog(restaurants=[shop, dict(shop, id="closed", active=False)],
                 dishes=[dish, dict(dish, id="meat", diet="nonveg", jain=False),
                         dict(dish, id="egg", diet="egg", jain=False),
                         dict(dish, id="onion", jain=False),
                         dict(dish, id="nut", allergens=["Peanuts"]),
                         dict(dish, id="x", restaurant="closed")])
