import ipaddress
import json
import logging
from datetime import timedelta, datetime, time
from functools import lru_cache

from django.conf import settings
from django.db.models import DateTimeField, ExpressionWrapper, F
from django.db.models.functions import TruncDate
from django.utils import timezone

logger = logging.getLogger("pos.core")


@lru_cache(maxsize=None)
def _networks(cidrs):
    return tuple(ipaddress.ip_network(c.strip(), strict=False) for c in cidrs if c.strip())


def _valid_ip(value):
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def ip_in(ip, cidrs):
    """True when `ip` is a valid address inside any of `cidrs` (plain IPs count as /32)."""
    try:
        address = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return False
    return any(address in network for network in _networks(tuple(cidrs)))


_warned_missing_real_ip = False


def get_client_ip(request):
    """
    The real visitor's IP behind Cloudflare -> nginx -> gunicorn.

    Every header a request carries can be written by whoever sends it, so a
    header is only believed when the machine that handed it over is one we
    trust to have set it:

    1. gunicorn listens on 127.0.0.1, so REMOTE_ADDR is nginx. nginx sets
       X-Real-IP to the address of whoever connected to it, replacing any
       X-Real-IP the client sent (`proxy_set_header`, nginx_rasova.conf).
       So X-Real-IP is believed only when REMOTE_ADDR is a trusted proxy.
    2. CF-Connecting-IP is believed only when that connecting address is
       one of Cloudflare's own (settings.CLOUDFLARE_IP_RANGES). Anyone who
       reaches the server directly, around Cloudflare, can send the header,
       and used to be taken at their word: any IP they liked, including
       127.0.0.1, the aggregator allowlist's default.
    3. X-Forwarded-For is never believed: nginx appends to whatever the
       client sent, so its first hop is the client's own claim.

    Rate limits, login lockouts (axes) and the aggregator allowlist all ask
    this one function.
    """
    meta = request.META
    peer = _connecting_peer(meta)
    if ip_in(peer, settings.CLOUDFLARE_IP_RANGES):
        visitor = str(meta.get("HTTP_CF_CONNECTING_IP", "") or "").strip()
        if _valid_ip(visitor):
            return visitor
    return peer


def _connecting_peer(meta):
    """Whoever connected to nginx: X-Real-IP, believed only from a trusted proxy (rule 1 above)."""
    global _warned_missing_real_ip
    peer = str(meta.get("REMOTE_ADDR", "") or "").strip()
    if ip_in(peer, settings.TRUSTED_PROXY_IPS):
        real_ip = str(meta.get("HTTP_X_REAL_IP", "") or "").strip()
        if _valid_ip(real_ip):
            return real_ip
        if meta.get("HTTP_CF_CONNECTING_IP") and not _warned_missing_real_ip:
            # Cloudflare traffic arriving from nginx without X-Real-IP means
            # nginx is not configured as in nginx_rasova.conf: every visitor
            # would share one IP for rate limits and lockouts.
            _warned_missing_real_ip = True
            logger.warning(
                "Proxied request has CF-Connecting-IP but no X-Real-IP: "
                "check nginx sets `proxy_set_header X-Real-IP $remote_addr`."
            )
    return peer


def visitor_used_https(request):
    """
    True when the visitor reached Cloudflare over https.

    Cloudflare talks to nginx over plain http, so nginx's X-Forwarded-Proto is
    always "http" and Django would think every visitor is on http: links built
    with build_absolute_uri (payment and aggregator webhook URLs, WhatsApp bill
    links) came out as http://, which Cloudflare now answers with a redirect
    that webhook senders do not follow.

    Cloudflare reports the visitor's own scheme in CF-Visitor
    ({"scheme":"https"}). Like CF-Connecting-IP, it is believed only when the
    machine that connected to nginx is one of Cloudflare's: anyone reaching the
    server directly could send the header themselves.
    """
    if not ip_in(_connecting_peer(request.META), settings.CLOUDFLARE_IP_RANGES):
        return False
    try:
        visitor = json.loads(request.META.get("HTTP_CF_VISITOR", "") or "")
    except ValueError:
        return False
    return isinstance(visitor, dict) and visitor.get("scheme") == "https"


def _cutoff_hour(outlet=None, tenant=None):
    """The hour a business day starts: the outlet's own. With no outlet (a
    report of every branch) it is the hour the tenant's outlets share, so a
    restaurant with one outlet that opens its day at 4 AM sees the same day
    on Reports as on its Dashboard and Z-report; 6 AM when nothing is known,
    or when the branches start their days at different hours."""
    if outlet and hasattr(outlet, 'business_day_start_hour'):
        return outlet.business_day_start_hour
    if tenant is not None:
        from tenants.models import Outlet
        hours = list(
            Outlet.objects.filter(tenant_id=tenant.pk).order_by()
            .values_list("business_day_start_hour", flat=True).distinct()[:2]
        )
        if len(hours) == 1:
            return hours[0]
    return 6


def get_business_date(dt=None, outlet=None, tenant=None):
    """
    Returns the business date for a given datetime based on the outlet's
    business day start hour. If no datetime is provided, uses current time.
    With no outlet, pass the tenant: see _cutoff_hour().
    """
    if not dt:
        dt = timezone.now()
    
    # Convert to local time
    local_dt = timezone.localtime(dt)
    
    cutoff_hour = _cutoff_hour(outlet, tenant)
    if local_dt.hour < cutoff_hour:
        return local_dt.date() - timedelta(days=1)

    return local_dt.date()


def get_business_date_range(business_date, outlet=None, tenant=None):
    """
    Returns the (start, end) timezone-aware datetime bounds of a business
    day: from the outlet's cutoff hour on business_date to the same cutoff
    hour the next calendar day.

    Any "today's sales" style report that filters on a plain
    `created_at__date=` will silently misattribute orders placed after
    midnight but before the cutoff (e.g. 1 AM at a restaurant open past
    midnight) to the wrong business day: they'd count as "tomorrow" on a
    calendar-date filter, while get_business_date() correctly treats them
    as still belonging to the previous business day. Use this range with
    `created_at__gte=start, created_at__lt=end` to match that. With no
    outlet (every branch), pass the tenant: see _cutoff_hour().
    """
    naive_start = datetime.combine(business_date, time(hour=_cutoff_hour(outlet, tenant)))
    current_tz = timezone.get_current_timezone()
    start = timezone.make_aware(naive_start, current_tz)
    end = start + timedelta(days=1)
    return start, end


def get_business_period(start_date, end_date, outlet=None, tenant=None):
    """The (start, end) bounds of the business days start_date to end_date,
    both included: from the cutoff hour on start_date to the cutoff hour after
    end_date. Filter with `created_at__gte=start, created_at__lt=end`, as for
    one day with get_business_date_range(). Every report that counts a day, a
    week or a month counts it this way, so they all agree on where a sale at
    1 AM belongs."""
    start, _ = get_business_date_range(start_date, outlet, tenant)
    _, end = get_business_date_range(end_date, outlet, tenant)
    return start, end


def business_date_of(field, outlet=None, tenant=None):
    """A database expression for the business day a timestamp falls in, to
    group rows by day: the local date once the clock is moved back by the
    cutoff hour, so a payment at 1 AM counts on the day still trading. (A
    plain TruncDate groups by the calendar day.)"""
    shifted = ExpressionWrapper(F(field) - timedelta(hours=_cutoff_hour(outlet, tenant)), output_field=DateTimeField())
    return TruncDate(shifted)
