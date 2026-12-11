import re


MAX_QUANTITY = 100_000
MAX_CART_LINES = 50
MAX_TITLE_LENGTH = 255
MAX_PURPOSE_LENGTH = 4000


class CartError(ValueError):
    def __init__(self, message, *, available=None):
        super().__init__(message)
        self.available = available


def parse_quantity(value, *, form=False, minimum=0):
    if form and isinstance(value, str) and re.fullmatch(r'[0-9]{1,10}', value.strip()):
        value = int(value)
    if type(value) is not int or not minimum <= value <= MAX_QUANTITY:
        raise CartError(f'Enter a whole quantity from {minimum} to {MAX_QUANTITY:,}.')
    return value


def component_id(value):
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,10}', value):
        value = int(value)
    if type(value) is not int or not 1 <= value <= 2_147_483_647:
        raise CartError('Invalid component ID.')
    return value


def check_stock(component, quantity):
    if not component or not component.is_active:
        raise CartError('Component is unavailable.')
    if quantity > component.available_stock:
        raise CartError(f'Only {component.available_stock} available', available=component.available_stock)


def update_cart(items, identity, quantity, lookup, *, add=False):
    key = str(identity)
    if add:
        quantity = parse_quantity(quantity, minimum=1)
        quantity = parse_quantity(quantity + items.get(key, 0), minimum=1)
    if quantity == 0:
        items.pop(key, None)  # Stale lines must be removable without a stock lookup.
        return
    check_stock(lookup(identity), quantity)
    if key not in items and len(items) >= MAX_CART_LINES:
        raise CartError(f'Maximum {MAX_CART_LINES} distinct items per request')
    items[key] = quantity


def request_text(value, label, limit):
    if not value.strip():
        raise CartError(f'{label} is required.')
    if len(value) > limit or '\x00' in value:
        raise CartError(f'{label} must be valid text of at most {limit:,} characters.')
    return value.strip()
