from app.services.allocation import UNCLASSIFIED, PositionValue, compute_allocation


def test_actual_allocation_percentages():
    positions = [
        PositionValue(value=600, category="Technology"),
        PositionValue(value=400, category="Healthcare"),
    ]
    rows = {r.category: r for r in compute_allocation(positions)}
    assert rows["Technology"].actual_pct == 60.0
    assert rows["Healthcare"].actual_pct == 40.0


def test_drift_vs_target():
    positions = [
        PositionValue(value=700, category="Equity"),
        PositionValue(value=300, category="Bonds"),
    ]
    targets = {"Equity": 60.0, "Bonds": 40.0}
    rows = {r.category: r for r in compute_allocation(positions, targets)}
    assert rows["Equity"].drift_pct == 10.0  # 70 actual - 60 target
    assert rows["Bonds"].drift_pct == -10.0


def test_missing_classification_buckets_as_unclassified():
    positions = [
        PositionValue(value=500, category="Technology"),
        PositionValue(value=500, category=None),
    ]
    rows = {r.category: r for r in compute_allocation(positions)}
    assert UNCLASSIFIED in rows
    assert rows[UNCLASSIFIED].actual_pct == 50.0


def test_target_category_with_zero_actual_still_appears():
    positions = [PositionValue(value=1000, category="Equity")]
    targets = {"Equity": 80.0, "Bonds": 20.0}
    rows = {r.category: r for r in compute_allocation(positions, targets)}
    assert rows["Bonds"].actual_value == 0.0
    assert rows["Bonds"].drift_pct == -20.0


def test_empty_portfolio_does_not_divide_by_zero():
    assert compute_allocation([]) == []
