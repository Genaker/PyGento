import re

PRICE = re.compile(r"(\d{1,9}(?:\.\d{1,2})?)?-(\d{1,9}(?:\.\d{1,2})?)?")
OPTIONS = re.compile(r"\d{1,9}(,\d{1,9}){0,19}")


def filters_of(params):
    """The filters in an address: color=49, color=49,50 or price=10-20 (from 10 to below 20). What is not a filter is left out."""
    found = {}
    for code, value in params.items():
        if code == "price":
            price = PRICE.fullmatch(value)
            if price and any(price.groups()):
                found[code] = (float(price[1]) if price[1] else None, round(float(price[2]) - 0.01, 2) if price[2] else None)
        elif OPTIONS.fullmatch(value):
            found[code] = value.split(",")
    return found
