"""
What a dish offers to pick (its modifier groups: Size, Spice, Extras...) and
whether a set of picks keeps the dish's rules. One place for the rule, read
by every screen that shows a dish's options and by the order service that
writes them:

  * the staff billing screens: screen_options() goes into the page, and
    the dish sheet, the cards' + and the token counter's one tap all read
    it;
  * the guest QR menu (menu/views/customer_views.py);
  * the order service (orders/services/order_service.py), through
    checked_picks(), for staff and guests alike.

A dish offers a group when the restaurant has the modifiers feature, the
group is linked to the dish and switched on, and it has at least one option
switched on. A group with nothing to pick is not offered: required, it could
never be satisfied.

Why (4 Dec 2026, an outside review of the phone order screen, then the
code): a group marked required showed a red * on the staff sheet, but Add to
Order went through with nothing picked, the token counter's one tap skipped
the sheet altogether, and the server never looked at is_required or
max_select. A dish whose size is "Pick 1, required" reached the kitchen with
no size. The server also took any option of the restaurant's, offered by
that dish or not. Only the QR page kept the required rule, in its own
JavaScript, and it showed groups that were switched off. The staff sheet
asked the server for a dish's options on every tap, so offline a dish never
opened before showed none, and went to the kitchen without its size.
"""
from menu.models import MenuItem


class PickRefused(Exception):
    """The picks break the dish's rules. The message is for the person
    ordering: it names the dish and the group."""


def _offered(menu_item):
    """[(group, [options on])] for a dish, the restaurant's feature aside.
    Reads the relations through .all(), so a caller that prefetched
    items__modifier_groups__modifier_group__modifiers asks nothing more."""
    offered = []
    for link in menu_item.modifier_groups.all():
        group = link.modifier_group
        if not group.is_active:
            continue
        options = [m for m in group.modifiers.all() if m.is_active]
        if options:
            offered.append((group, options))
    offered.sort(key=lambda pair: (pair[0].display_order, pair[0].name.lower(), pair[0].id))
    return offered


def _feature_on(tenant):
    from core.features import has_feature
    return has_feature(tenant, "modifiers")


def offered_groups(menu_item, feature_on=None):
    """The groups a dish offers, each with its options switched on, in the
    order a screen shows them. Empty without the modifiers feature.
    `feature_on` saves the feature lookup when a caller already knows it."""
    if feature_on is None:
        feature_on = _feature_on(menu_item.tenant)
    return _offered(menu_item) if feature_on else []


def group_data(group, options):
    """One group as a screen shows it (the sheet's radio buttons or ticks)."""
    return {
        "group_id": group.id,
        "group_name": group.name,
        "is_required": group.is_required,
        "max_select": group.max_select,
        "modifiers": [{"id": m.id, "name": m.name, "price": float(m.price)} for m in options],
    }


def screen_options(outlet):
    """Every option the outlet's dishes offer, for the staff order screens,
    which carry it in the page: a dish's sheet shows its options as it
    opens, with no request, offline too from the page's first load.

      {"groups": {group id: group_data()}, "dishes": {dish id: [group id, ...]}}

    Each group once, however many dishes offer it. A dish that offers
    nothing is not in "dishes": it can be added at once. Four queries
    however big the menu; the same rule as offered_groups()."""
    groups, dishes = {}, {}
    if not _feature_on(outlet.tenant):
        return {"groups": groups, "dishes": dishes}
    items = (
        MenuItem.objects
        .filter(tenant=outlet.tenant, outlet=outlet, modifier_groups__isnull=False)
        .distinct()
        .prefetch_related("modifier_groups__modifier_group__modifiers")
    )
    for item in items:
        offered = _offered(item)
        if not offered:
            continue
        dishes[item.id] = [group.id for group, _options in offered]
        for group, options in offered:
            groups.setdefault(group.id, group_data(group, options))
    return {"groups": groups, "dishes": dishes}


def checked_picks(menu_item, modifier_ids):
    """The options picked for one line of a dish, as Modifier rows in the
    order they were picked, once each rule is kept:

      * each pick is an option the dish offers (switched on, in a group the
        dish offers);
      * no option twice;
      * every required group has a pick;
      * no group has more picks than its max_select.

    Raises PickRefused, with words for the person ordering."""
    offered = offered_groups(menu_item)
    by_id = {m.id: (group, m) for group, options in offered for m in options}
    picked, seen = [], set()
    for raw in modifier_ids:
        mod_id = int(raw)
        if mod_id not in by_id:
            raise PickRefused(f"That option is not offered for {menu_item.name}.")
        if mod_id in seen:
            raise PickRefused(f"{by_id[mod_id][1].name} is picked twice for {menu_item.name}.")
        seen.add(mod_id)
        picked.append(by_id[mod_id])
    for group, _options in offered:
        count = sum(1 for g, _m in picked if g.id == group.id)
        if group.is_required and count == 0:
            raise PickRefused(f'{menu_item.name}: please choose an option for "{group.name}".')
        if count > group.max_select:
            most = "1 option" if group.max_select == 1 else f"{group.max_select} options"
            raise PickRefused(f'{menu_item.name}: "{group.name}" takes at most {most}.')
    return [m for _g, m in picked]
