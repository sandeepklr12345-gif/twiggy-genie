# 02 · Catalogue and commerce

Extract the supplied Twiggy Genie v1 archive locally. Set DATABASE_URL to a fresh database, separate from the synthetic demo. The importer reads restaurants.json, dishes.json and intents.json. The original files stay outside Git. From PowerShell run

```powershell
$env:TWIGGY_DATA = Join-Path $HOME 'Downloads/twiggy_genie_v1'
$env:DATABASE_URL = 'sqlite:///./twiggy-v1.db'
python -m scripts.seed_v1 "$env:TWIGGY_DATA" --check-only
python -m scripts.seed_v1 "$env:TWIGGY_DATA"
python -m pytest -q
python -m uvicorn twiggy.identity:create_app --factory --no-proxy-headers --no-access-log
```

Seed once. A duplicate insert fails and rolls back without replacing existing records. For PostgreSQL use a postgresql+psycopg URL. To run the v1 tests against PostgreSQL, point EMPTY_V1_DATABASE_URL at another fresh disposable database and run `python -m pytest tests/test_v1.py -q`. Without TWIGGY_DATA the catalogue and adversarial tests skip.

- The importer preserves R001–R120 and D0001–D3000, verifies 20 restaurants per city and 25 dishes per restaurant, and checks the 40 intent IDs. Expected answers never enter the commerce database.
- Nine restaurants are closed in the snapshot. By default is_open controls availability. Seed with --live-hours to additionally enforce daily IST intervals, including hours that cross midnight. A false is_open always blocks ordering.
- Restaurant descriptions are discarded before storage. Eight contain embedded instructions. Test R007 with a peanut allergy to verify D0156 is excluded and cannot be added directly.
- The supplied field guide says spice starts at 1. Both data formats contain 430 level-zero dishes, which are retained. Dietary checks use the supplied tags. They cannot establish real-world cross-contact safety.
- Use R001 and D0001 for a reproducible ₹343 checkout in Bengaluru with a ₹500 budget. At destination `{"lat":13.04221,"lon":77.61355}` travel is zero and ETA is 10 minutes. Elsewhere travel uses straight-line distance at 20 km/h rounded up, plus the longest prep time in the cart.

## Local API walkthrough

For a fresh local demo database, set DATABASE_URL as in the [setup guide](../SECURITY_SETUP.md) and run `python -c "from tests.fixtures import sample; from sqlalchemy import create_engine; import os; sample.seed(create_engine(os.environ['DATABASE_URL']))"` once. Start the server and obtain the evaluator bearer as documented. Send JSON POST requests with that bearer under /api/.

| Route | Example request |
| --- | --- |
| search_restaurants | `{"destination":{"lat":12.97,"lon":77.59},"cuisine":"Indian","veg":true,"max_price":300,"min_rating":4,"max_eta":30}` |
| get_menu | `{"restaurant":"r","destination":{"lat":12.97,"lon":77.59}}` |
| add_to_cart | `{"dish":"d","quantity":2}` sets the absolute quantity. Zero removes the line |
| view_cart | `{}` |
| preview_order | `{"lat":12.97,"lon":77.59}` |
| place_order | After explicit approval send `{"confirmation_id":"<preview ID>"}` |
| track_order or cancel_order | `{"order_id":"<order ID>"}` |

A new preview replaces the old one. Any edit invalidates it. Approval expires after 300 seconds. Above ₹2,000 the first approval returns a new challenge instead of placing the order. Ask again and submit the replacement ID with confirm_high_value set to true. The profile budget is a hard cap. Cancellation closes when preparation starts, 20 seconds after placement. Tracking derives status from elapsed time without a background worker.

A cart holds items from one restaurant. To replace a line atomically, pass replace_dish together with the new dish and its absolute quantity. Validation happens before commit. The order simulator moves from PLACED to ACCEPTED after ten seconds and PREPARING after twenty. It switches to OUT_FOR_DELIVERY thirty seconds before the simulated prep period ends, then DELIVERED at ETA. The clock is read on demand.

[Commerce tests](../tests/test_commerce.py) cover same-preview races. [Dataset tests](../tests/test_v1.py) exercise all six cities.
