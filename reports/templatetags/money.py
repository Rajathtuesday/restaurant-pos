"""{{ amount|rupees }}: money in a template, the one Rasova way.

Indian grouping, whole rupees unless there are paise (core/money.py, the
same rule as static/js/core/money.js on the screens). Reports wrote
"Rs{{ amount|floatformat:0 }}" by hand: the dashboard said 10,144 and Reports
10144 for the same day (2 Dec 2026, reports/tests/test_rupees_on_reports.py).
Load it with {% load money %}.
"""
from django import template

from core.money import rupees as _rupees

register = template.Library()


@register.filter
def rupees(value, whole=""):
    """{{ amount|rupees }}; {{ average|rupees:"whole" }} rounds to whole
    rupees first, as the dashboard's average does (accounts/dashboard_tiles.py)."""
    if whole == "whole":
        try:
            value = round(float(value or 0))
        except (TypeError, ValueError):
            value = 0
    return _rupees(value)


@register.filter
def payment_method(code):
    """{{ p.method|payment_method }}: a payment method's name for the screen
    ("upi" is "UPI", "cover" is "Cover credit"), from Payment.METHOD_CHOICES.
    For the Payment Methods card, which shows the money by method since
    2 Dec 2026 instead of how many methods were used."""
    from orders.models import Payment
    return dict(Payment.METHOD_CHOICES).get(code, code)
