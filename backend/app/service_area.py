"""The fictional company's service area: Denver metro."""

CITIES: dict[str, list[str]] = {
    "Denver": ["80202", "80205", "80209", "80218"],
    "Aurora": ["80010", "80012", "80013", "80016"],
    "Lakewood": ["80214", "80226", "80228", "80232"],
    "Littleton": ["80120", "80123", "80127", "80129"],
    "Arvada": ["80002", "80003", "80004", "80005"],
    "Centennial": ["80015", "80111", "80112", "80122"],
    "Westminster": ["80021", "80030", "80031", "80234"],
    "Thornton": ["80229", "80233", "80241", "80260"],
}


def in_service_area(city: str | None) -> bool | None:
    """True/False when we know the city, None when we have nothing to judge by."""
    if not city or not city.strip():
        return None
    return city.strip().title() in CITIES
