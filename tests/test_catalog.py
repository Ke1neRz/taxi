from generator.generation.catalog import (
    _FEMALE_NAMES,
    _FEMALE_SURNAMES,
    _MALE_NAMES,
    _MALE_SURNAMES,
    TaxiCatalog,
)


def test_catalog_creates_related_users_and_drivers_with_gender_agreement() -> None:
    catalog = TaxiCatalog(
        cities=["Moscow", "Kazan"],
        tariffs=["economy", "comfort"],
        weather_types=["clear", "rain"],
        user_count=40,
        seed=7,
    )

    users = catalog.users()
    taxists = catalog.taxists()

    assert len(users) == 40
    assert taxists
    assert len(catalog.all_time_dimensions()) == 1440
    for person in [*users, *taxists]:
        if person.gender == "мужчина":
            assert person.name in _MALE_NAMES
            assert person.second_name in _MALE_SURNAMES
        else:
            assert person.name in _FEMALE_NAMES
            assert person.second_name in _FEMALE_SURNAMES


def test_catalog_is_reproducible_with_seed() -> None:
    settings = {
        "cities": ["Moscow", "Kazan"],
        "tariffs": ["economy", "comfort"],
        "weather_types": ["clear", "rain"],
        "user_count": 20,
        "seed": 11,
    }
    first = TaxiCatalog(**settings)
    second = TaxiCatalog(**settings)

    assert first.users() == second.users()
    assert first.routes() == second.routes()
    assert [first.random_tarif() for _ in range(5)] == [second.random_tarif() for _ in range(5)]


def test_random_routes_have_varied_coordinates_and_positive_distance() -> None:
    catalog = TaxiCatalog(["Moscow", "Kazan"], ["economy"], ["clear"], user_count=10, seed=42)
    samples = [catalog.random_route() for _ in range(20)]

    assert len({r.start_point for r in samples}) > 10
    assert all(3.0 <= r.distance_km <= 32.0 for r in samples)
    assert any(len(r.intermediate_point) > 0 for r in samples)
