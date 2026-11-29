"""
Setup > Printers: every printer of the outlet on one page (22 Nov 2026).

Before, a printer's settings were spread over four places: Kitchen Stations
(each printer's address, paper, cut, code page, and a Test Print that only
worked with a PC agent on the same device), Setup > Printer (the counter
printer's address again, its paper again, its MAC, and a Test Print through
the queue), Outlet Settings (a summary, and a save that wiped the MAC, the
PC agent's address and QZ Tray on every press) and the Django admin (KOT big
letters, totals on the KOT, the bill's margins), which no owner can reach.

Now: one row per printer with its live state from the print queue and a
Test Print that goes through the queue, so it works the same on a box (the
box prints it) and in the cloud (the phone app or PC agent collects it);
and one form for what applies to every printer. Kitchen Stations keeps
what is about stations (which dishes go where, the default, "made as soon
as sent") and links here for the printer.
"""
import json
import logging
import re
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.demo_restrictions import BLOCKED_MESSAGE, is_demo_trailer
from box.edition import is_box
from core import offline_copy
from core.decorators import role_required, tenant_required
from printing.services.status import printing_state, replace_agent_key
from setup.models import KitchenStation
from setup.services import printers as svc

logger = logging.getLogger("pos.setup")


def _station(request, station_id):
    return get_object_or_404(KitchenStation, id=station_id, tenant=request.user.tenant, outlet=request.user.outlet)


def page_data(outlet):
    """What static/js/setup/printers.js reads; 0 stands in for an id. "pc":
    the counter PC's state when the page was drawn (when its agent last
    collected, what is waiting); the 8-second notifications answer carries
    the same facts after that (core/app.js passes them on)."""
    return {
        "box": is_box(),
        "agentHost": (outlet.agent_host or "localhost") if outlet else "localhost",
        "pc": None if is_box() else printing_state(outlet),
        "urls": {
            "save": reverse("printer_save", args=[0]),
            "test": reverse("printer_test", args=[0]),
            "job_status": reverse("print-job-status", args=[0]),
        },
    }


# ── The counter PC: its setup file, its command, its key (28 Nov 2026) ──────
# The print key was on no screen: the docs said "ask Rasova", and a new
# restaurant could not get its bills printed without someone at Rasova.

INSTALLER = Path(settings.BASE_DIR) / "agent" / "rasova_agent_installer.bat"
BLANK_SERVER = 'set "RASOVA_SERVER="'
BLANK_KEY = 'set "RASOVA_KEY="'
_HOST = re.compile(r"^[A-Za-z0-9.-]+(:[0-9]{1,5})?$")


def restaurant_address(request):
    """This restaurant's own Rasova address, as the browser reached it
    (https://spice.rasova.net). The host was checked against ALLOWED_HOSTS
    already; the shape check keeps anything odd out of a script."""
    host = request.get_host()
    if not _HOST.match(host):
        raise Http404("No address for this restaurant")
    return f"{request.scheme}://{host}"


def setup_command(server, key):
    """The line that sets a PC up by hand (the same thing the file runs)."""
    return f"python rasova_agent.py --server {server} --key {key} --install"


def personal_installer(server, key):
    """The Windows setup file with this restaurant's address and key filled
    in, with Windows line endings. The two blank lines are found exactly, so
    a change to the template that loses them fails here (and in its test),
    never as a file that quietly sets nothing up."""
    text = INSTALLER.read_bytes().decode("utf-8").replace("\r\n", "\n")
    if text.count(BLANK_SERVER) != 1 or text.count(BLANK_KEY) != 1:
        raise RuntimeError(f"{INSTALLER} has lost its blank RASOVA_SERVER/RASOVA_KEY lines")
    text = text.replace(BLANK_SERVER, f'set "RASOVA_SERVER={server}"').replace(BLANK_KEY, f'set "RASOVA_KEY={key}"')
    return text.replace("\n", "\r\n").encode("utf-8")


@login_required
@tenant_required
@role_required("owner", "manager")
def printers(request):
    outlet = request.user.outlet
    if outlet is None:
        # A platform superuser passes both decorators with no outlet; printers
        # belong to an outlet, so there is nothing to show (a 500 before).
        messages.error(request, "Printers belong to an outlet: sign in as the restaurant's owner or manager.")
        return redirect("/dashboard/")
    if request.method == "POST":
        if is_demo_trailer(request):
            messages.info(request, BLOCKED_MESSAGE)
            return redirect("setup_printers")
        error = _save_every_printer(request, outlet)
        (messages.error if error else messages.success)(request, error or "Saved for every printer.")
        return redirect("setup_printers")

    stations = svc.outlet_stations(outlet)
    states = svc.printer_states(outlet, stations)
    profile = outlet.print_profile
    demo = is_demo_trailer(request)
    return render(request, "setup/printers.html", {
        "outlet": outlet,
        "rows": [{"station": s, "state": states[s.id]} for s in stations],
        "kot_large_font": profile.kot_large_font if profile else True,
        "kot_show_total": profile.kot_show_total if profile else True,
        "bill_inner_margin": profile.bill_inner_margin if profile else 4,
        "margins": svc.MARGINS,
        "is_box": is_box(),
        # The demo's key stays out of sight: a visitor's PC would collect the demo's prints.
        "pc_command": "" if is_box() or demo else setup_command(restaurant_address(request), outlet.print_agent_key),
        "demo": demo,
        "page_data": page_data(outlet),
    })


@login_required
@tenant_required
@role_required("owner", "manager")
def printer_installer(request):
    """The counter PC's setup file for this restaurant: open it on the PC and
    it installs Python if needed, the print agent, its sign-in start, and
    starts it collecting this restaurant's prints."""
    outlet = request.user.outlet
    if outlet is None or is_box():
        raise Http404("Printing setup belongs to a restaurant in the cloud")
    if is_demo_trailer(request):
        messages.info(request, BLOCKED_MESSAGE)
        return redirect("setup_printers")
    body = personal_installer(restaurant_address(request), outlet.print_agent_key)
    response = HttpResponse(body, content_type="application/octet-stream")
    response["Content-Disposition"] = 'attachment; filename="rasova_print_setup.bat"'
    response["Cache-Control"] = "no-store"
    # It carries the key: the service worker must never keep a copy.
    response[offline_copy.HEADER] = offline_copy.NEVER
    logger.info("Print setup file downloaded for outlet %s by %s", outlet.id, request.user.username)
    return response


@login_required
@tenant_required
@role_required("owner", "manager")
@require_POST
def printer_replace_key(request):
    """A new print key (a key shared by mistake, a PC that is gone): the old
    one stops working at once, and the counter PC prints again after the new
    setup runs on it. Asked first on the page (core/post_actions.js)."""
    outlet = request.user.outlet
    if outlet is None or is_box():
        return JsonResponse({"error": "Printing keys belong to a restaurant in the cloud."}, status=400)
    if is_demo_trailer(request):
        return JsonResponse({"error": BLOCKED_MESSAGE}, status=403)
    replace_agent_key(outlet)
    logger.info("Print key replaced for outlet %s by %s", outlet.id, request.user.username)
    messages.success(request, "New print key made. The counter PC stops collecting prints until the new "
                              "setup runs on it: download it below and open it on that PC.")
    return JsonResponse({"success": True})


def _save_every_printer(request, outlet):
    """KOT big letters, totals on the KOT and the bill's side margin, for
    every printer of this outlet; in the cloud also the PC agent's address
    and QZ Tray. Returns an error sentence, or None."""
    post = request.POST
    try:
        margin = int(post.get("bill_inner_margin", "4"))
    except ValueError:
        margin = -1
    if margin not in svc.MARGINS:
        return "Choose a bill margin from the list."
    profile = _own_profile(outlet)
    profile.kot_large_font = post.get("kot_large_font") == "on"
    profile.kot_show_total = post.get("kot_show_total") == "on"
    profile.bill_inner_margin = margin
    profile.save(update_fields=["kot_large_font", "kot_show_total", "bill_inner_margin"])
    if not is_box() and "agent_host" in post:
        host = post.get("agent_host", "").strip() or "localhost"
        if len(host) > 100 or any(c.isspace() for c in host):
            return "The PC agent's address is one word, like 192.168.1.20 or localhost."
        outlet.agent_host = host
        outlet.use_qz_tray = post.get("use_qz_tray") == "on"
        outlet.save(update_fields=["agent_host", "use_qz_tray"])
    return None


def _own_profile(outlet):
    """The outlet's print profile, made if it has none. A profile shared
    with another outlet (set up in the admin) is copied first, so changing
    one outlet's KOTs here never changes another outlet's."""
    from tenants.models import Outlet, PrintProfile

    profile = outlet.print_profile
    if profile and not Outlet.objects.filter(print_profile=profile).exclude(pk=outlet.pk).exists():
        return profile
    base = (outlet.name or "Outlet")[:90]
    name, n = base, 2
    while PrintProfile.objects.filter(tenant_id=outlet.tenant_id, name=name).exists():
        name, n = f"{base} {n}", n + 1
    fields = {"kot_large_font": True, "kot_show_total": True, "bill_inner_margin": 4}
    if profile:
        fields = {k: getattr(profile, k) for k in fields}
    profile = PrintProfile.objects.create(tenant_id=outlet.tenant_id, name=name, **fields)
    outlet.print_profile = profile
    outlet.save(update_fields=["print_profile"])
    return profile


@login_required
@tenant_required
@role_required("owner", "manager")
@require_POST
def printer_save(request, station_id):
    station = _station(request, station_id)
    if is_demo_trailer(request):
        return JsonResponse({"error": BLOCKED_MESSAGE}, status=403)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JsonResponse({"error": "Send the printer's settings."}, status=400)
    try:
        svc.save_printer(station, body)
    except svc.PrinterInputError as e:
        return JsonResponse({"error": str(e)}, status=400)
    state = svc.printer_states(request.user.outlet, [station])[station.id]
    return JsonResponse({"success": True, "message": f"Saved {station.name}'s printer.", "state": state["words"],
                         "level": state["level"], "printer_ip": station.printer_ip or ""})


@login_required
@tenant_required
@role_required("owner", "manager")
@require_POST
def printer_test(request, station_id):
    return _queue_test(_station(request, station_id))


@login_required
@tenant_required
@role_required("owner", "manager")
@require_POST
def printer_test_print(request):
    """The counter printer's test page (the address the old Setup > Printer
    page used; kept for anything still posting to it)."""
    from setup.services.station_service import get_default_station
    return _queue_test(get_default_station(request.user))


def _queue_test(station):
    if not station.printer_ip:
        return JsonResponse({"error": f"Set {station.name}'s printer address and Save first, then test."}, status=422)
    job = svc.queue_test_print(station)
    return JsonResponse({"success": True, "job_id": job.pk, "message": svc.test_print_message()})


@login_required
def printer_setup(request):
    """The old Setup > Printer page lives on Setup > Printers now."""
    return redirect("setup_printers", permanent=True)
