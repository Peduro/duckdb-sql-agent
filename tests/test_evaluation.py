from sqlagent.evaluation import results_match, values_match


def test_identical_results_match():
    assert results_match([("India", 2), ("UK", 1)], [("India", 2), ("UK", 1)])


def test_row_order_ignored_unless_ordered():
    gold = [("India", 2), ("UK", 1)]
    pred = [("UK", 1), ("India", 2)]
    assert results_match(gold, pred, ordered=False)
    assert not results_match(gold, pred, ordered=True)


def test_column_order_and_extra_columns_are_fine():
    gold = [("India", 2), ("UK", 1)]
    pred = [(2, "India", 0.66), (1, "UK", 0.33)]
    assert results_match(gold, pred, ordered=True)


def test_missing_column_fails():
    assert not results_match([("India", 2)], [("India",)])


def test_different_row_count_fails():
    assert not results_match([(1,), (2,)], [(1,)])


def test_rounding_tolerance():
    assert values_match(25.49, 25.5)  # ROUND(x, 1) vs ROUND(x, 2)
    assert values_match(303910494.10, 303910494.1049)
    assert not values_match(25.49, 25.0)
    assert not values_match(0.2549, 25.49)  # fraction vs percent is a real difference


def test_wrong_value_fails():
    assert not results_match([("India", 2)], [("India", 3)])


def test_none_and_strings():
    assert values_match(None, None)
    assert not values_match(None, 0)
    assert values_match("BUILDING ", "BUILDING")


def test_empty_results_match():
    assert results_match([], [])


def test_numeric_columns_can_swap_but_values_must_line_up():
    gold = [(1, 1), (2, 3)]
    assert results_match(gold, [(1, 1), (3, 2)], ordered=True)  # same answer, columns swapped
    assert not results_match(gold, [(1, 1), (2, 4)], ordered=True)
    assert not results_match(gold, [(1, 3), (2, 1)], ordered=True)  # values from different rows
