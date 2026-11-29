from shop.cart import total_price


def test_empty_cart():
    assert total_price([]) == 0


def test_single_item():
    assert total_price([{"price": 5, "qty": 2}]) == 10


def test_multiple_items():
    items = [{"price": 5, "qty": 2}, {"price": 3, "qty": 1}, {"price": 1, "qty": 4}]
    assert total_price(items) == 17
