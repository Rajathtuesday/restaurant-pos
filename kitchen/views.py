# kitchen/views.py
from kitchen.services.kot_service import NothingToSend
from core.errors import error_response
import logging
import json
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.db import transaction

from core.decorators import tenant_required, feature_required, role_required
from orders.models import Order, OrderItem, OrderEvent
from kitchen.models import KitchenMessage
from kitchen.services.kitchen_service import KitchenStateError
from setup.models import KitchenStation

logger = logging.getLogger("pos.orders")


@login_required
@require_POST
@tenant_required
@role_required("owner", "manager", "cashier", "captain", "waiter")
@feature_required("kot_system")
def send_to_kitchen(request, order_id):
    """
    Generates a Kitchen Order Ticket (KOT) for an active order.
    Locks the order, creates the KOTBatch, and dispatches it to the Kitchen Display System (KDS).
    Records an OrderEvent for auditing.
    """
    try:
        with transaction.atomic():
            order = (
                Order.objects
                .select_for_update()
                .get(
                    id=order_id,
                    tenant=request.user.tenant,
                    outlet=request.user.outlet
                )
            )

            if order.status not in ["open", "billing"]:
                return JsonResponse({"error": f"Order is {order.status} and cannot be sent to kitchen"}, status=400)

            from kitchen.services.kot_service import create_kot
            kots = create_kot(request.user, order)

            logger.info("User %s sent order #%s to kitchen", request.user.username, order.id)

            OrderEvent.objects.create(
                tenant=order.tenant,
                outlet=order.outlet,
                order=order,
                event_type="kot_sent",
                metadata={"kots": [k.kot_number for k in kots]},
                created_by=request.user
            )

            return JsonResponse({
                "success": True,
                "kots": [k.kot_number for k in kots]
            })

    except Order.DoesNotExist:
        return JsonResponse({"error": "Order not found"}, status=404)
    except NothingToSend:
        # Two taps at once: the order's lock made the second wait, and by
        # then the first had sent every dish. Not a failure (19 Nov 2026: it
        # said "Could not send to kitchen. Please try again.").
        return JsonResponse({"success": True, "kots": [], "message": "Nothing new to send to the kitchen."})
    except Exception:
        logger.exception("Error sending order to kitchen")
        return JsonResponse({"error": "Could not send to kitchen. Please try again."}, status=400)


def kitchen_page_data():
    """What static/js/kitchen/index.js needs from the server, rendered once
    by kitchen.html as {{ page_data|json_script:"page-data" }}: how often the
    tickets are asked for, and every address the script calls (0 stands in
    for an id the script fills in)."""
    return {
        "poll_ms": 5000,
        "urls": {
            "kitchen_data": reverse("kitchen-data"),
            "item_start": reverse("item-start", args=[0]),
            "mark_ready": reverse("mark-ready", args=[0]),
            "bump_kot": reverse("bump-kot", args=[0]),
            "clear_all": reverse("clear-all-kitchen"),
        },
    }


@login_required
@tenant_required
@role_required("owner", "manager", "chef", "kitchen")
@feature_required("kitchen_display")
def kitchen_view(request):
    """
    Renders the Kitchen Display System (KDS) UI.
    Provides station filtering for multi-station kitchens.
    """
    stations = KitchenStation.objects.filter(
        tenant=request.user.tenant,
        outlet=request.user.outlet,
        is_active=True
    )
    return render(request, "kitchen/kitchen.html", {"stations": stations, "page_data": kitchen_page_data()})


@login_required
@tenant_required
@role_required("owner", "manager", "chef", "kitchen")
@feature_required("kitchen_display")
def kitchen_data(request):
    """
    AJAX Polling endpoint for the Kitchen Display System (KDS).
    Returns real-time structured JSON of all active KOTs matching the requested station.
    """
    from kitchen.services.kitchen_service import get_kitchen_data
    try:
        station_name = request.GET.get("station")
        data = get_kitchen_data(request.user, station_name)
        # What BUMP readies here, asked for with every poll, so a change on
        # Setup > Outlet reaches a kitchen screen without a reload.
        bump = getattr(request.user.outlet, "bump_readies", "started")
        return JsonResponse({"kots": data, "bump": bump})
    except Exception:
        logger.exception("Error fetching kitchen data")
        return JsonResponse({"error": "Could not load the kitchen display. Please try again."}, status=400)


@login_required
@require_POST
@tenant_required
@role_required("owner", "manager", "chef", "kitchen")
@feature_required("kitchen_display")
def start_preparing(request, item_id):
    from kitchen.services.kitchen_service import set_item_preparing
    try:
        set_item_preparing(request.user, item_id)
        return JsonResponse({"success": True})
    except OrderItem.DoesNotExist:
        return JsonResponse({"error": "Item not found"}, status=404)
    except KitchenStateError as e:
        return error_response(e, 400)


@login_required
@require_POST
@tenant_required
@role_required("owner", "manager", "chef", "kitchen")
@feature_required("kitchen_display")
def mark_ready(request, item_id):
    from kitchen.services.kitchen_service import set_item_ready
    try:
        set_item_ready(request.user, item_id)
        return JsonResponse({"success": True})
    except OrderItem.DoesNotExist:
        return JsonResponse({"error": "Item not found"}, status=404)
    except KitchenStateError as e:
        return error_response(e, 400)


@login_required
@require_POST
@tenant_required
@role_required("owner", "manager", "chef", "kitchen", "captain", "waiter", "cashier")
@feature_required("kitchen_display")
def serve_item(request, item_id):
    """
    Transitions an OrderItem status from 'ready' to 'served'.
    Triggered by waiters when they deliver the food to the customer's table.
    """
    from kitchen.services.kitchen_service import set_item_served
    try:
        set_item_served(request.user, item_id)
        return JsonResponse({"success": True})
    except OrderItem.DoesNotExist:
        return JsonResponse({"error": "Item not found"}, status=404)
    except KitchenStateError as e:
        return error_response(e, 400)

@login_required
@require_POST
@tenant_required
@role_required("owner", "manager", "chef", "kitchen")
@feature_required("kitchen_display")
def bump_kot(request, kot_id):
    """BUMP: what it marks ready is the outlet's choice (Outlet.bump_readies,
    Setup > Outlet). "started": the dishes being made; a dish nobody
    started stays at Start Prep, and a ticket with nothing started is
    refused with words, never answered "bumped": 0 (2 Dec 2026: the cook
    was told nothing and the dish never moved). "all": every dish the
    kitchen has, started or not (kitchen_service.bump_item_ready)."""
    from kitchen.models import KOTBatch
    from kitchen.services.kitchen_service import bump_item_ready, set_item_ready
    from tenants.models import Outlet
    try:
        # Scope by outlet as well as tenant: without order__outlet a multi-outlet
        # tenant's kitchen staff at outlet A could bump outlet B's KOT by id.
        kot = KOTBatch.objects.select_related("order__outlet").get(
            id=kot_id,
            order__tenant=request.user.tenant,
            order__outlet=request.user.outlet,
        )
        waiting = kot.items.filter(status__in=["sent", "preparing"])
        not_started = 0
        if kot.order.outlet.bump_readies == Outlet.BUMP_ALL:
            step = bump_item_ready
        else:
            step = set_item_ready
            not_started = waiting.filter(status="sent").count()
            waiting = waiting.filter(status="preparing")
            if not_started and not waiting.exists():
                return JsonResponse(
                    {"error": "Nothing on this ticket is started yet. Tap Start Prep on a dish first."},
                    status=409,
                )
        bumped = 0
        for item in waiting:
            try:
                # False when a Ready tap got there first (a dish already
                # ready is done, not a failure: kitchen_service._should_move).
                bumped += step(request.user, item.id)
            except Exception as e:
                # Partial success is by design (one bad item shouldn't block
                # the rest), but a failure here used to be completely
                # invisible: kitchen staff just saw a lower bumped count
                # with no way to tell why.
                logger.warning("bump_kot: could not mark item %s ready: %s", item.id, e)
        logger.info("KOT #%s bumped - %d items marked ready by %s", kot.kot_number, bumped, request.user.username)
        return JsonResponse({"success": True, "bumped": bumped, "not_started": not_started})
    except KOTBatch.DoesNotExist:
        return JsonResponse({"error": "KOT not found"}, status=404)


@login_required
@require_POST
@tenant_required
@role_required("owner", "manager")
@feature_required("kitchen_display")
def clear_all_kitchen_items(request):
    """
    Bulk-clear every unresolved ticket off this outlet's own Kitchen
    Display. Restricted to owner/manager (tighter than the per-item
    actions, which chef/kitchen can also do) since this is a blunt
    cleanup tool, not a normal service action -- meant for wiping out
    stale/orphaned tickets, not for marking real orders complete.
    """
    from kitchen.services.kitchen_service import clear_all_active_items
    count = clear_all_active_items(request.user)
    logger.info("User %s cleared %d item(s) off the kitchen display", request.user.username, count)
    return JsonResponse({"success": True, "count": count})


@login_required
@require_POST
@tenant_required
@role_required("owner", "manager", "chef", "kitchen", "captain", "waiter", "cashier")
@feature_required("kitchen_display")
def send_kitchen_message(request, order_id):
    """
    Allows waiters/staff to send urgent ad-hoc text messages to the kitchen KDS
    attached to a specific order (e.g., "Customer allergic to peanuts").
    """
    try:
        # The order first: another restaurant's id is a 404 whatever the body says.
        order = Order.objects.get(id=order_id, tenant=request.user.tenant, outlet=request.user.outlet)
        data = json.loads(request.body)
        message_text = data.get("message")
        if not message_text:
            return JsonResponse({"error": "Message text is required"}, status=400)
            
        
        KitchenMessage.objects.create(
            tenant=request.user.tenant,
            outlet=request.user.outlet,
            order=order,
            message=message_text
        )
        return JsonResponse({"success": True})
    except Order.DoesNotExist:
        return JsonResponse({"error": "Order not found"}, status=404)
    except Exception:
        logger.exception("Error sending kitchen message")
        return JsonResponse({"error": "Could not send the message. Please try again."}, status=400)


@login_required
@tenant_required
@feature_required("kitchen_display")
@require_POST
def resolve_kitchen_message(request, message_id):
    """
    Moved here from orders/views/waiter_views.py (Phase 4 of the orders app
    split) -- it only ever operated on KitchenMessage, it just happened to
    live in the same file as WaiterCall's views historically.
    """
    try:
        msg = KitchenMessage.objects.get(
            id=message_id,
            tenant=request.user.tenant,
            outlet=request.user.outlet
        )
        msg.is_resolved = True
        msg.save(update_fields=["is_resolved"])

        logger.info("User %s read kitchen message #%s", request.user.username, message_id)
        return JsonResponse({"success": True})
    except KitchenMessage.DoesNotExist:
        return JsonResponse({"error": "Message not found"}, status=404)
