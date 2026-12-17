import pytest

from risk.model import p_miss, spread


@pytest.mark.parametrize(
    "age, expected",
    [(0, 2.0), (8, 4.0), (52, 15.0), (500, 15.0), (-5, 2.0)],
)
def test_spread(age, expected):
    assert spread(age) == pytest.approx(expected)


@pytest.mark.parametrize(
    "margin, expected", [(10, 0.013), (3, 0.251), (2, 0.327), (-5, 0.868)]
)
def test_spec_worked_examples(margin, expected):
    # 8-minute-old update: arrival sd 4, walk sd 2, walk 5.
    assert p_miss(arr=0, arr_sd=4, dep=margin + 5) == pytest.approx(expected, abs=1e-3)


def test_zero_margin_is_a_coin_flip():
    assert p_miss(arr=0, arr_sd=4, dep=5) == pytest.approx(0.5)


def test_only_the_time_difference_matters():
    assert p_miss(100, 4, 110) == pytest.approx(p_miss(0, 4, 10))


def test_independent_variances_add():
    # 3-4-5 triangle: adding the sds directly would give 7, not 5.
    combined = p_miss(0, 5, 10, walk_sd=0)
    assert p_miss(0, 3, 10, walk_sd=4) == pytest.approx(combined)
    assert p_miss(0, 3, 10, dep_sd=4, walk_sd=0) == pytest.approx(combined)


@pytest.mark.parametrize("margin, expected", [(1, 0.0), (0, 0.0), (-1, 1.0)])
def test_zero_uncertainty_is_certain(margin, expected):
    assert p_miss(0, 0, margin + 5, walk_sd=0) == expected


def test_stale_data_raises_risk_for_positive_margin_and_lowers_it_for_negative():
    fresh, stale = spread(0), spread(40)
    assert p_miss(0, stale, 10) > p_miss(0, fresh, 10)
    assert p_miss(0, stale, 0) < p_miss(0, fresh, 0)
