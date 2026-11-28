from floodalley.features.basins import cell_key, grid_cells_in_polygon


def square(w: float, s: float, e: float, n: float) -> dict[str, object]:
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def test_cell_key_is_exact_for_grid_centers() -> None:
    assert cell_key(30.005) == 30005
    assert cell_key(-98.715) == -98715
    assert cell_key(29.995) == 29995


def test_cells_inside_unit_square() -> None:
    # a 0.1 x 0.1 degree square aligned to the grid contains exactly 10x10 cell centers
    cells = grid_cells_in_polygon(square(-98.10, 30.00, -98.00, 30.10))
    assert len(cells) == 100
    lats = {lat for lat, _ in cells}
    lons = {lon for _, lon in cells}
    assert min(lats) == 30.005 and max(lats) == 30.095
    assert min(lons) == -98.095 and max(lons) == -98.005


def test_centers_on_boundary_are_not_double_counted() -> None:
    # two squares sharing an edge: no cell belongs to both
    left = set(grid_cells_in_polygon(square(-98.10, 30.00, -98.05, 30.10)))
    right = set(grid_cells_in_polygon(square(-98.05, 30.00, -98.00, 30.10)))
    assert not left & right
    assert len(left | right) == 100
