from core.errors import error_response
import json
import logging
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required

from core.decorators import tenant_required, role_required
from orders.models import Order, OrderItem
from orders.exceptions import OrderError
from orders.services import approvals
from orders.services.parcel import parcel_state

logger = logging.getLogger("pos.orders")


def _json_body(request):
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _reason(data, default):
    reason = str(data.get("reason") or "").strip()
    return reason[:255] or default


def _needs_approval(request, e):
    """A change that needs a manager's PIN (or a PIN that didn't approve
    it), as the 403 the browser turns into a PIN prompt."""
    return approvals.approval_response(e, request.user.tenant, request.user.outlet)


def _made(data):
    # true / false from the edit sheet, or absent to use the suggestion.
    made = data.get("made")
    if made is None or isinstance(made, bool):
        return made
    raise OrderError("'made' must be true or false.")


@login_required
@tenant_required
@role_required("owner", "manager", "cashier", "captain")
@require_POST
def cancel_order(request, order_id):
    """
    Cancels a whole order. Body: {"reason": "...", "include_made": true}.

    If dishes on it were already made, the first call answers 409 with
    needs_confirm and the list, so the screen can ask "cancel them as
    wastage, or keep them and bill?". Repeating with include_made=true and a
    reason cancels them; served dishes need a manager. See
    void_service.cancel_whole_order.
    """
    from orders.services.void_service import cancel_whole_order, MadeDishesNeedConfirmation

    data = _json_body(request)
    try:
        approver = approvals.read_approval(request, request.user.outlet)
        cancel_whole_order(
            request.user, order_id,
            reason=str(data.get("reason") or ""),
            include_made=data.get("include_made") is True,
            approver=approver,
        )
        logger.info("User %s cancelled Order #%s", request.user.username, order_id)
        return JsonResponse({"success": True})

    except Order.DoesNotExist:
        return JsonResponse({"error": "Order not found"}, status=404)
    except (approvals.ApprovalNeeded, approvals.ApprovalRefused) as e:
        return _needs_approval(request, e)
    except MadeDishesNeedConfirmation as e:
        return JsonResponse({
            "needs_confirm": True,
            "error": e.message,
            # Made dishes become wastage, which needs a manager's approval.
            "needs_manager": not approvals.approves_own(request.user),
            "made_items": [
                {"name": i.menu_item.name if i.menu_item else "Unknown", "quantity": i.quantity, "status": i.status}
                for i in e.items
            ],
        }, status=409)
    except OrderError as e:
        return error_response(e, 400)
    except Exception as e:
        logger.error("Error cancelling order #%s: %s", order_id, e, exc_info=True)
        return JsonResponse({"error": "Server error"}, status=500)


@login_required
@tenant_required
@role_required("owner", "manager", "cashier", "captain")
@require_POST
def cancel_item(request, item_id):
    """
    Voids a specific order item. Delegates to void_service.void_order_item
    for inventory restoration (unit-converted, includes modifier-linked
    inventory) and table-state recalculation: this used to duplicate that
    logic inline without either of those, so a cancelled item after KOT-send
    never returned its deducted stock and never updated the table.
    """
    from orders.services.void_service import void_order_item

    try:
        data = _json_body(request)
        approver = approvals.read_approval(request, request.user.outlet)
        item = void_order_item(
            request.user, item_id, _reason(data, "Manual Item Cancellation"), made=_made(data),
            approver=approver,
        )
        # void_order_item recalculates totals on its own freshly-locked Order
        # object, not item.order (held before the call): re-fetch, don't
        # trust the stale one.
        new_total = Order.objects.get(id=item.order_id).grand_total
        logger.info("User %s cancelled item #%s", request.user.username, item_id)
        return JsonResponse({"success": True, "new_total": float(new_total)})

    except OrderItem.DoesNotExist:
        return JsonResponse({"error": "Item not found"}, status=404)
    except (approvals.ApprovalNeeded, approvals.ApprovalRefused) as e:
        return _needs_approval(request, e)
    except OrderError as e:
        return error_response(e, 400)
    except Exception as e:
        logger.error("Error cancelling item #%s: %s", item_id, e, exc_info=True)
        return JsonResponse({"error": "Server error"}, status=500)


@login_required
@tenant_required
@role_required("owner", "manager", "cashier", "captain")
@require_POST
def reduce_item(request, item_id):
    """
    Take some units off one order line. Body: {"reduce_by": 1, "reason": "..."}.
    Same roles as cancel_item; the service enforces the served-item manager
    rule and the tenant/outlet scope (another outlet's item is a 404).
    """
    from orders.services.void_service import reduce_item_quantity

    data = _json_body(request)
    try:
        approver = approvals.read_approval(request, request.user.outlet)
        item = reduce_item_quantity(
            request.user, item_id, data.get("reduce_by", 1),
            _reason(data, "Quantity reduced"), made=_made(data), approver=approver,
        )
        order = Order.objects.get(id=item.order_id)
        remaining = 0 if item.status == "voided" else item.quantity
        logger.info("User %s reduced item #%s to %s", request.user.username, item_id, remaining)
        return JsonResponse({
            "success": True,
            "remaining": remaining,
            "new_total": float(order.grand_total),
        })
    except OrderItem.DoesNotExist:
        return JsonResponse({"error": "Item not found"}, status=404)
    except (approvals.ApprovalNeeded, approvals.ApprovalRefused) as e:
        return _needs_approval(request, e)
    except OrderError as e:
        return error_response(e, 400)
    except Exception as e:
        logger.error("Error reducing item #%s: %s", item_id, e, exc_info=True)
        return JsonResponse({"error": "Server error"}, status=500)


@login_required
@tenant_required
@role_required("owner", "manager", "cashier", "captain")
@require_POST
def toggle_parcel(request, order_id):
    """
    The Parcel button: pack the whole order, or unpack it (a dish ticked
    "Pack as Takeaway" stays packed). Answers the order's parcel state and
    grand total so the screen can update at once.

    Taking the charge off a printed bill lowers it, so that needs a
    manager's approval (orders/services/approvals.py).

    The order row is locked for the whole change, and its status read under
    the lock, so a payment on another screen can't land between reading the
    bill and re-totalling it.
    """
    from django.db import transaction
    try:
        approver = approvals.read_approval(request, request.user.outlet)
        with transaction.atomic():
            order = Order.objects.select_for_update().get(
                id=order_id,
                tenant=request.user.tenant,
                outlet=request.user.outlet,
                status__in=["open", "billing"],
            )
            bill_before = order.grand_total
            printed_by = None
            # The button packs the whole order, or unpacks it. A dish ticked
            # "Pack as Takeaway" stays packed either way. The charge itself is
            # worked out by recalculate_totals (orders/services/parcel.py).
            if order.packed:
                if approvals.printed_bill(order):
                    printed_by = approvals.require(
                        request.user, approver, approvals.PRINTED.format(what="take the parcel charge off"))
                order.packed = False
            else:
                order.packed = True
            # A charge given as one amount (a bill from before 30 Nov 2026)
            # is worked out from the dishes from now on.
            order.parcel_fixed = False
            order.save(update_fields=["packed", "parcel_fixed"])
            order.recalculate_totals()
            if printed_by:
                approvals.record_after_bill(order, request.user, printed_by, "Took the parcel charge off",
                                            bill_before)

        return JsonResponse({
            "success": True,
            **parcel_state(order),
            "parcel_gst": float(order.parcel_tax),
            "grand_total": float(order.grand_total),
        })
    except Order.DoesNotExist:
        return JsonResponse({"error": "Order not found or already closed"}, status=404)
    except (approvals.ApprovalNeeded, approvals.ApprovalRefused) as e:
        return _needs_approval(request, e)
    except OrderError as e:
        return error_response(e, 409)
    except Exception as e:
        logger.error("toggle_parcel error for order %s: %s", order_id, e, exc_info=True)
        return JsonResponse({"error": "Server error"}, status=500)
