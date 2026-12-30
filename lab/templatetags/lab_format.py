from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def euro(value):
    if value in (None, ""):
        return "–"
    return f"{Decimal(str(value)):.2f}\u00a0€".replace(".", ",")


@register.filter
def dollar(value):
    return f"{Decimal(str(value or 0)):.4f} $".replace(".", ",")


@register.filter
def duration(seconds):
    if seconds is None:
        return "–"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"
