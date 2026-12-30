from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def euro(value):
    if value in (None, ""):
        return "–"
    number = f"{Decimal(str(value)):,.2f}".translate(str.maketrans(",.", ".,"))
    return f"{number}\u00a0€"


@register.filter
def each(total, quantity):
    """Stückpreis als Zusatz. Leer, wenn er nicht auf den Cent aufgeht, wie bei alten Läufen mit Paketpreisen."""
    if quantity == 1 or total is None or total * 100 % quantity:
        return ""
    return f"{euro(total / quantity)} je Stück"


@register.filter
def signed(value):
    """Betrag mit Vorzeichen, damit Verluste ins Auge fallen."""
    if value in (None, ""):
        return "–"
    return f"{'+' if Decimal(str(value)) > 0 else ''}{euro(value)}"


@register.filter
def tone(value):
    number = Decimal(str(value or 0))
    return "plus" if number > 0 else "minus" if number < 0 else ""


@register.filter
def amount(value):
    return f"{int(value):,}".replace(",", ".")


@register.filter
def dollar(value):
    return f"{Decimal(str(value or 0)):.4f} $".replace(".", ",")


@register.filter
def duration(seconds):
    if seconds is None:
        return "–"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"
