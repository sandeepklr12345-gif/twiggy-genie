use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList};
use std::collections::{BTreeMap, HashSet};

fn field<'py>(dict: &Bound<'py, PyAny>, key: &str) -> PyResult<Bound<'py, PyAny>> {
    dict.get_item(key)
}

fn string(dict: &Bound<'_, PyAny>, key: &str) -> PyResult<String> {
    field(dict, key)?.extract()
}

fn float(dict: &Bound<'_, PyAny>, key: &str) -> PyResult<f64> {
    field(dict, key)?.extract()
}

fn integer(dict: &Bound<'_, PyAny>, key: &str) -> PyResult<i64> {
    field(dict, key)?.extract()
}

fn boolean(dict: &Bound<'_, PyAny>, key: &str) -> PyResult<bool> {
    field(dict, key)?.extract()
}

fn string_list(dict: &Bound<'_, PyAny>, key: &str) -> PyResult<Vec<String>> {
    field(dict, key)?.extract()
}

fn tags(values: &[String]) -> HashSet<String> {
    let mut result = HashSet::new();
    for value in values {
        let tag = value
            .trim()
            .to_lowercase()
            .replace('-', "_")
            .replace(' ', "_");
        let tag = tag.strip_suffix('s').unwrap_or(&tag).to_owned();
        if tag == "nut" {
            result.insert("peanut".to_owned());
            result.insert("tree_nut".to_owned());
        }
        let canonical = match tag.as_str() {
            "milk" => "dairy",
            "groundnut" => "peanut",
            "soya" => "soy",
            "treenut" => "tree_nut",
            "prawn" | "shrimp" => "shellfish",
            _ => &tag,
        };
        result.insert(canonical.to_owned());
    }
    result
}

fn available(active: bool, snapshot: bool, opens: i64, closes: i64, now: i64) -> bool {
    if !active {
        return false;
    }
    if snapshot {
        return true;
    }
    let minute = (now + 330 * 60).div_euclid(60).rem_euclid(1440);
    if opens > closes {
        minute >= opens || minute < closes
    } else {
        minute >= opens && minute < closes
    }
}

fn travel(lat: f64, lon: f64, destination_lat: f64, destination_lon: f64) -> i64 {
    let radians = std::f64::consts::PI / 180.0;
    let (lat_a, lat_b) = (lat * radians, destination_lat * radians);
    let delta_lon = (destination_lon - lon) * radians;
    let haversine = ((lat_a - lat_b) / 2.0).sin().powi(2)
        + lat_a.cos() * lat_b.cos() * (delta_lon / 2.0).sin().powi(2);
    let kilometers = 12_742.0 * haversine.min(1.0).sqrt().asin();
    (kilometers * 3.0).ceil() as i64
}

fn allowed(
    kind: &str,
    jain: bool,
    dish_tags: &HashSet<String>,
    profile_diet: &str,
    forbidden: &HashSet<String>,
) -> bool {
    let diet_ok = match profile_diet {
        "jain" => kind == "veg" && jain,
        "veg" => kind == "veg",
        "eggetarian" => kind != "nonveg",
        _ => true,
    };
    diet_ok && dish_tags.is_disjoint(forbidden)
}

#[pyfunction]
fn filter_menu<'py>(
    py: Python<'py>,
    records: &Bound<'_, PyList>,
    profile: &Bound<'_, PyDict>,
    query: &Bound<'_, PyDict>,
    now: i64,
) -> PyResult<Bound<'py, PyList>> {
    let profile_city: String = profile
        .get_item("city")?
        .ok_or_else(|| PyValueError::new_err("Missing profile city"))?
        .extract()?;
    let profile_diet: String = profile
        .get_item("diet")?
        .ok_or_else(|| PyValueError::new_err("Missing profile diet"))?
        .extract()?;
    let profile_allergens: Vec<String> = profile
        .get_item("allergens")?
        .ok_or_else(|| PyValueError::new_err("Missing profile allergens"))?
        .extract()?;
    let budget: i64 = profile
        .get_item("budget")?
        .ok_or_else(|| PyValueError::new_err("Missing profile budget"))?
        .extract()?;
    let profile_city = profile_city.trim().to_lowercase();
    let forbidden = tags(&profile_allergens);

    let destination = query
        .get_item("destination")?
        .ok_or_else(|| PyValueError::new_err("Missing destination"))?;
    let destination_lat: f64 = destination.get_item("lat")?.extract()?;
    let destination_lon: f64 = destination.get_item("lon")?.extract()?;
    let max_price = query
        .get_item("max_price")?
        .and_then(|value| {
            if value.is_none() {
                None
            } else {
                value.extract::<i64>().ok()
            }
        })
        .unwrap_or(budget)
        .min(budget);
    let min_rating = query
        .get_item("min_rating")?
        .map(|v| v.extract())
        .transpose()?
        .unwrap_or(0.0);
    let min_spice = query
        .get_item("min_spice")?
        .map(|v| v.extract())
        .transpose()?
        .unwrap_or(0);
    let max_eta = query.get_item("max_eta")?.and_then(|value| {
        if value.is_none() {
            None
        } else {
            value.extract::<i64>().ok()
        }
    });
    let cuisine = query
        .get_item("cuisine")?
        .and_then(|value| {
            if value.is_none() {
                None
            } else {
                value.extract::<String>().ok()
            }
        })
        .filter(|value| !value.is_empty())
        .map(|value| value.to_lowercase());
    let restaurant_filter = query.get_item("restaurant")?.and_then(|value| {
        if value.is_none() {
            None
        } else {
            value.extract::<String>().ok()
        }
    });
    let veg_only = query
        .get_item("veg")?
        .map(|v| v.extract())
        .transpose()?
        .unwrap_or(false);
    let mut groups: BTreeMap<String, Bound<'py, PyDict>> = BTreeMap::new();

    for row in records.iter() {
        let restaurant = row.get_item(0)?;
        let dish = row.get_item(1)?;
        let restaurant_id = string(&restaurant, "id")?;
        if restaurant_filter
            .as_ref()
            .is_some_and(|wanted| wanted != &restaurant_id)
            || string(&restaurant, "city")?.trim().to_lowercase() != profile_city
            || !available(
                boolean(&restaurant, "active")?,
                boolean(&restaurant, "snapshot")?,
                integer(&restaurant, "opens")?,
                integer(&restaurant, "closes")?,
                now,
            )
            || float(&restaurant, "rating")? < min_rating
        {
            continue;
        }
        if let Some(wanted) = &cuisine {
            if !string_list(&restaurant, "cuisines")?
                .iter()
                .any(|value| value.to_lowercase() == *wanted)
            {
                continue;
            }
        }
        let dish_diet = string(&dish, "diet")?;
        let dish_jain = boolean(&dish, "jain")?;
        let dish_allergens = tags(&string_list(&dish, "allergens")?);
        if !allowed(
            &dish_diet,
            dish_jain,
            &dish_allergens,
            &profile_diet,
            &forbidden,
        ) || integer(&dish, "spice")? < min_spice
            || (veg_only && dish_diet != "veg")
            || integer(&dish, "price")? > max_price
        {
            continue;
        }
        let eta = integer(&dish, "prep")?
            + travel(
                float(&restaurant, "lat")?,
                float(&restaurant, "lon")?,
                destination_lat,
                destination_lon,
            );
        if max_eta.is_some_and(|limit| eta > limit) {
            continue;
        }

        let group = if let Some(group) = groups.get(&restaurant_id) {
            group.clone()
        } else {
            let group = PyDict::new(py);
            group.set_item("id", &restaurant_id)?;
            group.set_item("name", string(&restaurant, "name")?)?;
            group.set_item("rating", float(&restaurant, "rating")?)?;
            group.set_item("menu", PyList::empty(py))?;
            groups.insert(restaurant_id, group.clone());
            group
        };
        let item = dish.cast::<PyDict>()?.copy()?;
        item.set_item("eta", eta)?;
        group
            .get_item("menu")?
            .ok_or_else(|| PyValueError::new_err("Internal menu output is missing"))?
            .cast::<PyList>()?
            .append(item)?;
    }

    PyList::new(py, groups.into_values())
}

#[pymodule]
fn _commerce_rs(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(filter_menu, module)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{allowed, available, tags, travel};
    use std::collections::HashSet;

    #[test]
    fn live_hours_handle_overnight_and_closed_windows() {
        assert!(available(true, false, 1320, 360, 0));
        assert!(!available(true, false, 360, 1320, 0));
        assert!(available(true, true, 360, 1320, 0));
        assert!(!available(false, true, 0, 1440, 0));
    }

    #[test]
    fn allergen_aliases_and_diet_constraints_are_enforced() {
        let forbidden = tags(&["milk".to_owned(), "nut".to_owned()]);
        let dairy = tags(&["dairy".to_owned()]);
        assert!(!allowed("veg", true, &dairy, "jain", &forbidden));
        assert!(allowed("veg", true, &HashSet::new(), "jain", &forbidden));
        assert!(!allowed("egg", false, &HashSet::new(), "jain", &forbidden));
    }

    #[test]
    fn same_point_has_no_travel_time() {
        assert_eq!(travel(12.97, 77.59, 12.97, 77.59), 0);
    }
}
