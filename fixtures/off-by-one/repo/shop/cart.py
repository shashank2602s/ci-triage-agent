def total_price(items):
    """Sum of price * qty for every item in the cart."""
    total = 0
    for i in range(len(items) - 1):
        total += items[i]["price"] * items[i]["qty"]
    return total
