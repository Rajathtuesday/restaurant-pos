# ============================v2==============================
# orders/models.py
import uuid


from decimal import Decimal, ROUND_HALF_UP
from django.db import models, transaction
from core.models import TenantScopedModel
from orders.exceptions import IssuedBillError  # noqa: F401 -- also imported from here
from orders.services.bill_numbers import BILLED, next_bill_number
from orders.services.tax_engine import (
    COMPOSITION, GST, REGULAR, VAT, Line, compute as compute_tax, rows_from_summary, sections_from_summary,
)
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone



# =====================================================
# TABLE
# =====================================================

class Table(TenantScopedModel):

    STATES = (
        ("free", "Free"),
        ("ordering", "Ordering"),
        ("preparing", "Preparing"),
        ("ready", "Ready"),
        ("billing", "Billing"),
        ("cleaning", "Cleaning"),
    )

    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.CASCADE)
    outlet = models.ForeignKey("tenants.Outlet", on_delete=models.CASCADE)

    name = models.CharField(max_length=100)

    section = models.CharField(max_length=100, default="Main Hall", blank=True)

    qr_token = models.UUIDField(default=uuid.uuid4, unique=True)

    state = models.CharField(
        max_length=20,
        choices=STATES,
        default="free"
    )

    is_active = models.BooleanField(default=True)

    class Meta:
        indexes = [
            models.Index(fields=["tenant", "outlet"]),
        ]
        constraints = [
            # Each name once in an outlet, ignoring case (orders/services/
            # table_names.py says it in words first; this is the floor under it).
            models.UniqueConstraint(Lower("name"), "outlet", condition=Q(is_active=True),
                                    name="table_name_once_per_outlet"),
        ]

    def save(self, *args, **kwargs):
        # One space between words, none at the ends: " t10" and "t10" are one name.
        from orders.services.table_names import clean_name
        self.name = clean_name(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    @property
    def label(self):
        """What a screen calls this table: the name as the restaurant typed
        it ("Table 2", "Window", "T-4"), with "Table " in front only when the
        name is a bare number ("7" reads "Table 7"). Setup names tables
        "Table 1", "Table 2", so a screen that put its own "Table " in front
        said "Table Table 2" (1 Dec 2026)."""
        name = (self.name or "").strip()
        return f"Table {name}" if name.isdigit() else name


# =====================================================
# ORDER
# =====================================================


def _is_issued_bill(status, grand_total, tax_summary):
    """A paid or closed bill that has been totalled: an issued tax invoice.
    (One created paid, like an aggregator order, isn't issued until its
    first totalling.)"""
    return status in ("paid", "closed") and (tax_summary is not None or bool(grand_total))


class Order(TenantScopedModel):
    STATUS = (
        ("open", "Open"),
        ("billing", "Billing"),
        ("paid", "Paid"),
        ("closed", "Closed"),
        ("cancelled", "Cancelled"),
    )

    SOURCE_CHOICES = (
        ("dine_in",   "Dine In"),
        ("takeaway",  "Takeaway"),
        ("counter",   "Counter / QSR"),   # franchise / cafe token orders
        ("zomato",    "Zomato"),
        ("swiggy",    "Swiggy"),
        ("uber_eats", "Uber Eats"),
        ("web",       "Website"),
    )
    # Orders taken through an e-commerce operator, which pays their GST
    # (CGST Act, section 9(5)): the restaurant's bill carries none.
    OPERATOR_SOURCES = ("zomato", "swiggy", "uber_eats")

    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.CASCADE)
    outlet = models.ForeignKey("tenants.Outlet", on_delete=models.CASCADE)

    table = models.ForeignKey(
        "orders.Table",
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    created_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS,
        default="open"
    )

    order_number = models.CharField(
        max_length=30,
        unique=True,
        null=True,
        blank=True
    )

    # The number printed on the bill: SG/2627/000123, the next in the outlet's
    # series for the financial year, given the first time the order is billed
    # (orders/services/bill_numbers.py). Bills issued before bill numbers came
    # in keep the order number they were printed with, copied in here.
    bill_number = models.CharField(
        max_length=30,
        null=True,
        blank=True,
        editable=False,
    )

    source = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default="dine_in"
    )

    aggregator_order_id = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    customer_name = models.CharField(max_length=100, null=True, blank=True)
    customer_phone = models.CharField(max_length=20, null=True, blank=True)

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    gst_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    # State VAT on liquor lines (the liquor_vat feature); outside GST.
    vat_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"),
                                    db_default=Decimal("0.00"))

    # Discount fields
    discount_type = models.CharField(
        max_length=20,
        choices=[("percentage", "Percentage"), ("amount", "Amount")],
        null=True,
        blank=True
    )
    discount_value = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    # The part of discount_total that offers took off (buy 2 get 1, happy
    # hour: offers/engine.py), so a bill can show offers apart from staff
    # discounts and reports can count them. Set every time the bill is totalled.
    offer_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"),
                                      db_default=Decimal("0.00"))
    # The promo behind the discount, if one was used. A promo's uses are the
    # bills that hold it (Promo.uses). promo_name, promo_code and
    # promo_min_order are copies taken when it was applied, like
    # discount_type and discount_value, so editing, renaming or archiving the
    # promo later never changes a bill. Only orders/services/bill_discount.py
    # sets these fields.
    promo = models.ForeignKey(
        "promos.Promo", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders",
    )
    promo_name = models.CharField(max_length=120, blank=True, default="")
    promo_code = models.CharField(max_length=30, blank=True, default="", db_default="")
    # Below this menu value the promo takes nothing off (tax_engine rule 1).
    promo_min_order = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"),
                                          db_default=Decimal("0.00"))
    # The part of discount_total the bill discount took (a promo, or one
    # typed on the bill screen), so a bill can name the promo on its own row
    # and reports can say what a promo gave. Set every time the bill is totalled.
    order_discount_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"),
                                               db_default=Decimal("0.00"))

    parcel_surcharge = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"),
        help_text="Extra charge for parcel/takeaway orders. Added to grand_total."
    )
    # The outlet's parcel GST rate, copied onto the bill when the parcel
    # charge is turned on (toggle_parcel), so changing the setting later never
    # changes a bill already made. Empty on bills from before 27 Sep 2026:
    # their parcel charge carried no GST, and re-totalling keeps it that way.
    parcel_gst_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    # The Parcel button: every dish on the order is packed, those added later
    # too. A dish can also be packed alone ("Pack as Takeaway",
    # OrderItem.is_takeaway). The charge is worked out from the packed dishes
    # every time the bill is totalled (orders/services/parcel.py).
    packed = models.BooleanField(default=False, db_default=False)
    # The outlet's once-per-order parcel charge, locked when the first packed
    # dish it covers arrives; empty when no packed dish needs it.
    parcel_flat = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    # The parcel charge was given as one amount and is kept as it is: bills
    # from before 30 Nov 2026 (the button charged once, when pressed), and
    # an amount a test or an import sets.
    parcel_fixed = models.BooleanField(default=False, db_default=False)

    grand_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    round_off = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))

    # The bill's tax record, from the tax engine (orders/services/tax_engine.py):
    # taxable value, tax, CGST and SGST per rate, and the tax on each charge.
    # Bills, reports and returns read it; none of them re-does the maths.
    # Empty on bills totalled before 27 Sep 2026 (see tax_rows()).
    tax_summary = models.JSONField(null=True, blank=True)

    # The GST breakdown in its original shape (rate, cgst_rate, sgst_rate,
    # cgst_amount, sgst_amount). Still written next to tax_summary so that a
    # rollback to the release before it shows every bill's breakdown; bills
    # from before tax_summary have only this. tax_summary is the record.
    gst_breakdown_cache = models.JSONField(default=list, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)



    class Meta:
        indexes = [
            models.Index(fields=["tenant", "outlet", "status"], name="order_tenant_outlet_status"),
            models.Index(fields=["tenant", "outlet", "created_at"], name="order_tenant_outlet_date"),
            models.Index(fields=["table"], name="order_table"),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "outlet", "table"],
                condition=Q(status="open"),
                name="unique_open_order_per_table"
            ),
            models.UniqueConstraint(
                fields=["outlet", "aggregator_order_id"],
                condition=~Q(aggregator_order_id="") & Q(aggregator_order_id__isnull=False),
                name="unique_aggregator_order_per_outlet"
            ),
            models.UniqueConstraint(
                fields=["outlet", "bill_number"],
                name="unique_bill_number_per_outlet",
            ),
            # A bill holding a promo carries its discount: never a promo
            # with nothing behind it (which is what P2 left, 18 Oct 2026).
            models.CheckConstraint(
                condition=Q(promo__isnull=True) | Q(discount_value__gt=0),
                name="order_promo_has_discount",
            ),
        ]

    def __str__(self):
        return f"Order {self.order_number or self.id}"

    @property
    def display_number(self):
        """The number to print for this order: its bill number once it has
        been billed, its order number before that."""
        return self.bill_number or self.order_number or str(self.id)

    # -------------------------------------------------
    # SAFE ORDER NUMBER GENERATION
    # For new orders: the entire INSERT + counter increment is wrapped in one
    # atomic block so no concurrent reader ever sees order_number=NULL.
    # For update saves (recalculate_totals, apply_discount …): no transaction
    # wrapper here: the caller's atomic block (if any) is not polluted with
    # extra savepoints on every call.
    # -------------------------------------------------
    def save(self, *args, **kwargs):
        creating = self._state.adding
        if not creating and not self.bill_number and kwargs.get("update_fields") is None:
            # A copy read before another screen billed the order must never
            # wipe the bill number that screen gave it. (Fields the copy was
            # read without stay out, as Django leaves them out of a full save.)
            deferred = self.get_deferred_fields()
            kwargs["update_fields"] = [field.name for field in self._meta.concrete_fields
                                       if not field.primary_key and field.name != "bill_number"
                                       and field.attname not in deferred]
        # The first save of the order as billed gives it its bill number.
        needs_bill_number = self.status in BILLED and not self.bill_number and self.outlet_id

        if (creating and not self.order_number) or needs_bill_number:
            with transaction.atomic():
                super().save(*args, **kwargs)
                if creating and not self.order_number:
                    self._generate_order_number()
                if needs_bill_number:
                    self._issue_bill_number()
        else:
            super().save(*args, **kwargs)

    def _issue_bill_number(self):
        """Give the order its bill number (orders/services/bill_numbers.py).
        Runs inside save()'s transaction with the order's row locked, so two
        screens billing it at once give it one number, never two."""
        current = (Order.objects.select_for_update().filter(pk=self.pk)
                   .values_list("bill_number", flat=True).first())
        if current:
            self.bill_number = current
            return
        self.bill_number = next_bill_number(self)
        Order.objects.filter(pk=self.pk).update(bill_number=self.bill_number)

    def _generate_order_number(self):
        from core.utils import get_business_date
        business_date = get_business_date(self.created_at, self.outlet)
        counter, _ = DailyOrderCounter.objects.select_for_update().get_or_create(
            tenant=self.tenant,
            outlet=self.outlet,
            date=business_date,
            defaults={"value": 0}
        )
        counter.value += 1
        counter.save(update_fields=["value"])
        order_number = f"INV-{self.outlet.id}-{business_date.strftime('%Y%m%d')}-{counter.value:04d}"
        Order.objects.filter(pk=self.pk).update(order_number=order_number)
        self.order_number = order_number

    # -------------------------------------------------
    # UTIL: normalize Decimal to 2 dp
    # -------------------------------------------------
    @staticmethod
    def _quantize(amount):
        if amount is None:
            return Decimal("0.00")
        return (Decimal(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def cgst_total(self):
        from orders.services.tax_service import split_cgst_sgst
        cgst, _ = split_cgst_sgst(self.gst_total)
        return cgst

    @property
    def sgst_total(self):
        from orders.services.tax_service import split_cgst_sgst
        _, sgst = split_cgst_sgst(self.gst_total)
        return sgst

    @property
    def gst_breakdown(self):
        """GST by rate for the bill: the rows with some tax, each as
        {rate, cgst_rate, sgst_rate, cgst_amount, sgst_amount, taxable} in
        Decimals. From the tax record; bills totalled before it existed have
        the breakdown they were saved with (without taxable values).
        """
        if self.tax_summary is not None:
            rows = []
            for row in rows_from_summary(self.tax_summary):
                if row.kind != GST or row.tax <= 0:
                    continue
                half = (row.rate / 2).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                rows.append({
                    "rate": row.rate, "cgst_rate": half, "sgst_rate": half,
                    "cgst_amount": row.cgst, "sgst_amount": row.sgst, "taxable": row.taxable,
                })
            return rows
        return [
            {k: Decimal(v) for k, v in row.items()}
            for row in (self.gst_breakdown_cache or [])
        ]

    def tax_rows(self):
        """The bill's tax by kind and rate (tax_engine.RateRow), 0% rows
        included, as returns and tax reports need it. From the tax record.
        Bills totalled before the record existed are worked out by the same
        engine from their lines, which gives exactly the totals they were
        billed with. Reads self.items.all(), so prefetch items for many bills.
        """
        if self.tax_summary is not None:
            return rows_from_summary(self.tax_summary)
        items = [i for i in self.items.all() if i.status != "voided" and not i.is_complimentary]
        return list(self._run_tax_engine(items, as_billed_before_record=True).rows)

    def tax_sections(self):
        """The bill's dishes by kind of tax (tax_engine.Section): food under
        GST, liquor under VAT, each with its menu value, discount share,
        taxable value and tax. From the tax record, or worked out by the
        engine for bills whose record predates sections."""
        sections = sections_from_summary(self.tax_summary)
        if sections is not None:
            return sections
        items = [i for i in self.items.all() if i.status != "voided" and not i.is_complimentary]
        return list(self._run_tax_engine(items, as_billed_before_record=True).sections)

    @property
    def gst_scheme(self):
        """The GST scheme this bill was totalled under (tax_engine rule 2):
        REGULAR (a tax invoice), COMPOSITION (a bill of supply) or
        UNREGISTERED (the outlet had no GSTIN, so no GST). From the tax
        record, so a later change to the outlet never rewords an issued bill.
        A record from before the scheme was kept belongs to a bill that
        followed the outlet's composition setting, GSTIN or not.
        """
        scheme = (self.tax_summary or {}).get("scheme")
        if scheme:
            return scheme
        return COMPOSITION if getattr(self.outlet, "is_composition_scheme", False) else REGULAR

    @property
    def is_tax_invoice(self):
        return self.gst_scheme == REGULAR

    @property
    def is_bill_of_supply(self):
        return self.gst_scheme == COMPOSITION

    @property
    def parcel_tax(self):
        """GST on the parcel charge (inside it when prices include GST), from
        the tax record; part of gst_total already."""
        for charge in (self.tax_summary or {}).get("charges", []):
            if charge["name"] == "parcel":
                return Decimal(charge["tax"])
        return Decimal("0.00")

    # -------------------------------------------------
    # APPLY / CLEAR DISCOUNT (helpers for views / API)
    # -------------------------------------------------
    def apply_discount(self, discount_type: str, discount_value: Decimal):
        """A bill discount typed by hand ("percentage" or "amount"), through
        orders/services/bill_discount.py like every other one."""
        from orders.services.bill_discount import set_manual
        set_manual(self, discount_type, discount_value)
        self.recalculate_totals()

    def clear_discount(self):
        from orders.services.bill_discount import remove
        remove(self)
        self.recalculate_totals()

    def live_items(self):
        """The lines the guest pays for: not voided, not free."""
        return [item for item in self.items.exclude(status="voided") if not item.is_complimentary]

    def menu_value(self):
        """The dishes' menu value before any discount, as the tax engine
        measures it for a promo's minimum (tax_engine rule 1)."""
        return self._run_tax_engine(self.live_items()).menu_value

    @property
    def promo_paused(self):
        """True while the bill holds a promo it is below the minimum of: the
        promo stays on and takes nothing off until the bill reaches it."""
        return bool(self.promo_name and self.promo_min_order > 0 and self.menu_value() < self.promo_min_order)

    # -------------------------------------------------
    # TOTAL RECALCULATION
    # -------------------------------------------------

    def amount_paid(self):
        """What the guest has paid on this bill, net: every payment, less
        what was given back (a refund is a payment with a negative amount,
        payments/refund_service.py). The one count of "paid" for deciding
        what is still due; reports that show refunds apart keep their own
        sums. (Before 21 Nov 2026 each screen skipped the refund rows, so a
        refunded rupee still counted as paid.)"""
        from django.db.models import Sum
        return self.payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    @property
    def pays_first(self):
        """True for an order paid before it is cooked: a token (counter)
        order. Its kitchen ticket goes at payment (pay_order). A dine-in
        order eats first and pays after, so its dishes go to the kitchen the
        moment they are accepted. The one place this rule lives."""
        return hasattr(self, "token")

    def amount_due(self):
        """What is still to pay: nothing once the bill is settled (a refund
        approved after that is its own matter, not a balance), otherwise the
        total less amount_paid(). Below zero means more was paid than the
        bill (orders/services/paid_guard.py keeps that from happening)."""
        if self.status in ("paid", "closed", "cancelled"):
            return Decimal("0.00")
        return self.grand_total - self.amount_paid()

    def recalculate_totals(self):
        """
        Total the bill with the tax engine and save the result: the money
        fields, and the tax record (tax_summary) that every bill, report and
        return reads. orders/services/tax_engine.py sets out every rule:
        prices exclude GST (added on top) or include it (worked out from
        inside), the composition scheme collects none, the parcel charge is
        taxed like the food and never discounted, totals are rounded once,
        and the per-rate rows always add up to them.

        A paid or closed bill that has been totalled is an issued tax invoice
        and is never re-totalled: this raises IssuedBillError. (An order that
        arrives already paid, from an aggregator, is totalled once.)
        """
        if self.pk:
            self._refuse_if_issued()

        # Offers first: they decide what each line costs (offers/services.py).
        from offers.services import apply_offers
        live = list(self.items.exclude(status="voided").select_related("menu_item"))
        if self.pk and not self.parcel_fixed:
            # The packed dishes decide the parcel charge, every time.
            from orders.services.parcel import price_packing
            self.parcel_surcharge = price_packing(self, live)
        self.offer_total = apply_offers(self, live)
        items = [item for item in live if not item.is_complimentary]
        bill = self._run_tax_engine(items)

        self.subtotal       = bill.subtotal
        self.discount_total = bill.discount
        self.order_discount_total = bill.order_discount
        self.gst_total      = bill.gst
        self.vat_total      = bill.vat
        self.grand_total    = bill.grand_total
        self.round_off      = bill.round_off
        self.tax_summary    = bill.summary()
        self.gst_breakdown_cache = [
            {"rate": str(row["rate"]), "cgst_rate": str(row["cgst_rate"]), "sgst_rate": str(row["sgst_rate"]),
             "cgst_amount": str(row["cgst_amount"]), "sgst_amount": str(row["sgst_amount"])}
            for row in self.gst_breakdown
        ]
        # Only what the engine worked out. The discount itself (its type,
        # value and promo) is saved by orders/services/bill_discount.py, all
        # together, so a copy totalled here can never split a promo from its
        # discount.
        self.save(update_fields=["subtotal", "gst_total", "vat_total", "discount_total",
                                 "order_discount_total", "offer_total", "grand_total", "round_off",
                                 "parcel_surcharge", "parcel_flat", "parcel_gst_rate",
                                 "tax_summary", "gst_breakdown_cache"])
        # Never less to pay than already paid: covers shrink, money is given
        # back or the change refused (orders/services/paid_guard.py). It may
        # raise; the caller's transaction then undoes the change.
        if self.pk:
            from orders.services.paid_guard import keep_bill_above_paid
            keep_bill_above_paid(self)

    def _refuse_if_issued(self):
        """Raise IssuedBillError if this bill is issued, by this copy or by
        the database: a screen can hold a copy read before another screen
        took the payment. Inside a transaction the row is locked while it is
        read, so a payment can't land between this check and the save; every
        screen that changes a bill already runs in one."""
        if _is_issued_bill(self.status, self.grand_total, self.tax_summary):
            raise IssuedBillError(self.pk, self.status)
        rows = Order.objects.filter(pk=self.pk)
        if transaction.get_connection().in_atomic_block:
            rows = rows.select_for_update()
        current = rows.values("status", "grand_total", "tax_summary").first()
        if current and _is_issued_bill(current["status"], current["grand_total"], current["tax_summary"]):
            raise IssuedBillError(self.pk, current["status"])

    def _run_tax_engine(self, items, *, as_billed_before_record=False):
        """The engine's result for these (live) lines, this bill's discount
        and parcel charge, and the outlet's tax settings. Each line is taxed
        as it was snapshotted when ordered (OrderItem.tax_kind); GST prices
        and VAT prices can each include their tax or not. An outlet without
        a valid GSTIN collects no GST (tax_engine rule 2).

        as_billed_before_record works out a bill totalled before the tax
        record existed, the way it was billed: back then every outlet charged
        GST, GSTIN or not, so its reports never change."""
        try:
            gst_inclusive = bool(self.outlet.gst_inclusive)
            vat_inclusive = bool(self.outlet.vat_inclusive)
            composition   = bool(self.outlet.is_composition_scheme)
        except Exception:
            gst_inclusive = vat_inclusive = composition = False
        try:
            gst_registered = as_billed_before_record or bool(self.outlet.is_gst_registered)
        except Exception:
            gst_registered = True   # no outlet to read: as billed before the rule

        lines = []
        for item in items:
            if item.tax_kind == VAT:
                lines.append(Line(amount=item.total_price, rate=item.vat_rate, kind=VAT,
                                  item_discount_pct=item.item_discount_pct or Decimal("0"),
                                  offer_discount=item.offer_discount or Decimal("0"),
                                  inclusive=vat_inclusive))
            else:
                lines.append(Line(amount=item.total_price, rate=item.gst_percentage, kind=GST,
                                  item_discount_pct=item.item_discount_pct or Decimal("0"),
                                  offer_discount=item.offer_discount or Decimal("0"),
                                  inclusive=gst_inclusive))
        parcel = self._quantize(self.parcel_surcharge or Decimal("0"))
        if parcel > 0:
            # A bill from before parcel GST has no rate: its charge stays untaxed.
            taxed = self.parcel_gst_rate is not None
            lines.append(Line(amount=parcel, rate=self.parcel_gst_rate if taxed else Decimal("0"),
                              kind=GST if taxed else None, charge="parcel", inclusive=gst_inclusive))

        return compute_tax(
            lines, prices_include_tax=gst_inclusive, composition=composition,
            gst_registered=gst_registered,
            # An order through Zomato or Swiggy: the app pays its GST (s. 9(5)).
            # Bills from before the record were all billed with GST.
            gst_paid_by_operator=not as_billed_before_record and self.source in self.OPERATOR_SOURCES,
            discount_type=self.discount_type, discount_value=self.discount_value,
            discount_min_order=self.promo_min_order or Decimal("0"),
        )


# KOTBatch moved to kitchen/models.py (Phase 3 of the orders app split,
# state-only migration -- see orders/migrations/0057_delete_kitchen_models_state_only.py).
# The underlying table is still orders_kotbatch; nothing here changed in the DB.


# =====================================================
# ORDER ITEM
# =====================================================

class OrderItem(models.Model):

    STATUS = (
        ("review", "Needs Approval"),
        ("pending", "Pending"),
        ("sent", "Sent"),
        ("preparing", "Preparing"),
        ("ready", "Ready"),
        ("served", "Served"),
        ("voided", "Voided"),
    )

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="items"
    )

    # RESTRICT, not CASCADE: deleting a dish used to delete every bill line
    # that sold it, paid bills included, so old bills, item reports and the
    # GSTR-1 export lost the sale while the bill's total stayed. A dish on any
    # bill can't be deleted now (switch it off instead). Deleting a whole
    # tenant still works: its orders go in the same delete.
    menu_item = models.ForeignKey(
        "menu.MenuItem",
        on_delete=models.RESTRICT
    )

    quantity = models.PositiveIntegerField(default=1)

    price = models.DecimalField(max_digits=10, decimal_places=2)

    item_discount_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Per-item discount percentage applied at billing"
    )

    gst_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2
    )

    # The line's tax, copied from the dish the moment it is ordered, so a
    # later change to the menu never changes a bill already made. GST lines
    # use gst_percentage; liquor (the liquor_vat feature) is taxed by the
    # state's VAT at vat_rate and carries 0% GST. vat_class_name is kept for
    # the VAT register, since a class can be renamed later.
    # db_default keeps the database's own default, so rows written by the
    # previous release's code while a deploy is running still save.
    TAX_KINDS = (("gst", "GST"), ("vat", "VAT"))
    tax_kind = models.CharField(max_length=3, choices=TAX_KINDS, default="gst", db_default="gst")
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"),
                                   db_default=Decimal("0.00"))
    vat_class_name = models.CharField(max_length=40, blank=True, default="", db_default="")

    # Every field above that makes up the line's tax. Anything that copies a
    # line (reduce_item_quantity splits one) copies all of them through
    # tax_snapshot(), so a new tax field can't be forgotten in one copy.
    TAX_SNAPSHOT_FIELDS = ("gst_percentage", "tax_kind", "vat_rate", "vat_class_name")

    total_price = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS,
        default="pending"
    )

    is_takeaway = models.BooleanField(default=False)
    # The packing charge for one of this dish, locked when it was packed (its
    # own parcel charge, or the outlet's per-item one; 0 when the outlet's
    # once-per-order charge covers it). Empty while it is not packed.
    parcel_each = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)


    is_complimentary = models.BooleanField(default=False)

    notes = models.TextField(blank=True)

    # When the line was added: an offer counts for it only if the offer was
    # live then, so the price is locked at ordering (offers/engine.py, rule
    # 2). Lines from before offers have none and use the order's own time.
    added_at = models.DateTimeField(null=True, blank=True, default=timezone.now)
    # The offer this line got, worked out every time the bill is totalled
    # (offers/services.py): the offer, its name as it was then (so renaming it
    # later never changes an old bill), and the rupees it took off the dish's
    # own price. RESTRICT: an offer on a bill is archived, not deleted.
    offer = models.ForeignKey("offers.Offer", on_delete=models.RESTRICT, null=True, blank=True,
                              related_name="+")
    offer_name = models.CharField(max_length=80, blank=True, default="", db_default="")
    offer_discount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"),
                                         db_default=Decimal("0.00"))

    def tax_snapshot(self):
        """This line's tax fields, to copy onto another line."""
        return {field: getattr(self, field) for field in self.TAX_SNAPSHOT_FIELDS}

    @property
    def typed_note(self):
        """The note someone typed for the kitchen, without the copy of the
        modifier names older tills pasted in front of it (the modifiers
        print and show on their own). orders/services/item_notes.py."""
        from orders.services.item_notes import note_without_modifiers
        return note_without_modifiers(self.notes, [m.name for m in self.modifiers.all()])

    @property
    def tax_rate(self):
        """The rate of the line's own tax: VAT for liquor, GST otherwise."""
        return self.vat_rate if self.tax_kind == "vat" else self.gst_percentage

    @property
    def discounted_price(self):
        if self.is_complimentary:
            return Decimal("0.00")
        price = self.total_price
        if self.item_discount_pct > 0:
            price = (price * (1 - self.item_discount_pct / Decimal("100"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return max(price - (self.offer_discount or Decimal("0.00")), Decimal("0.00"))

    void_reason = models.CharField(max_length=255, null=True, blank=True)

    voided_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL
    )

    voided_at = models.DateTimeField(null=True, blank=True)

    # A guest's QR dish that staff did not accept: it was cancelled while it
    # still waited for approval, so the kitchen never saw it. The guest's
    # phone lists it as "Not accepted" (menu/views/customer_views.py) instead
    # of letting it silently vanish. Set by void_order_item.
    not_accepted = models.BooleanField(default=False, db_default=False)

    kot = models.ForeignKey(
        "kitchen.KOTBatch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="items"
    )

    class Meta:
        # A bill's lines always come back in the order they were added, so
        # every bill, receipt, KOT and screen lists them the same way. Without
        # it they came back in whatever order the database stored them.
        ordering = ["id"]
        indexes = [
            models.Index(fields=["order"],           name="orderitem_order"),
            models.Index(fields=["order", "status"], name="orderitem_order_status"),
            models.Index(fields=["kot"],             name="orderitem_kot"),
        ]

    def __str__(self):
        item_name = self.menu_item.name if self.menu_item else "Unknown Item"
        return f"{item_name} x {self.quantity}"


# =====================================================
# MODIFIERS
# =====================================================

class OrderItemModifier(models.Model):

    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.CASCADE,
        related_name="modifiers"
    )
    
    modifier = models.ForeignKey(
        "menu.Modifier",
        on_delete=models.SET_NULL,
        null=True
    )

    name = models.CharField(max_length=200)

    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    def __str__(self):
        return self.name


# =====================================================
# PAYMENT
# =====================================================

class Payment(models.Model):

    METHOD_CHOICES = (
        ("cash",      "Cash"),
        ("upi",       "UPI"),
        ("card",      "Card"),
        # Aggregator methods: written by api_ingest_order for pre-paid webhook orders
        ("zomato",    "Zomato"),
        ("swiggy",    "Swiggy"),
        ("uber_eats", "Uber Eats"),
        ("web",       "Website"),
        ("refund",    "Refund"),   # negative-amount entry created on refund approval
        # Paid from a cover bought at the door (covers/services.py): the money
        # was taken when the cover was sold, so it isn't cash or digital here.
        ("cover",     "Cover credit"),
    )

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name="payments"
    )

    method = models.CharField(
        max_length=20,
        choices=METHOD_CHOICES
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    reference = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    paid_at = models.DateTimeField(auto_now_add=True)

    created_by = models.ForeignKey(
        "accounts.User",
        null=True,
        on_delete=models.SET_NULL
    )

    # The id the screen gave this payment (request_id). A cash payment taken
    # with no internet, or whose answer was lost, is sent again later; the
    # same id a second time is answered with this payment and records
    # nothing (orders.views.payment_views.pay_order). Null for payments
    # made before 15 Nov 2026 and those with no id.
    request_key = models.CharField(max_length=64, null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["order"]),
            models.Index(fields=["paid_at"],           name="payment_paid_at"),
            models.Index(fields=["order", "method"],   name="payment_order_method"),
        ]
        constraints = [
            # Enforces payment-gateway idempotency at the database level.
            # A gateway (Razorpay, etc.) may retry the same webhook; the view-level
            # `.exists()` check before creating a Payment closes that race in the
            # common case, but is a plain SELECT-then-INSERT with no atomicity
            # guarantee of its own: two near-simultaneous deliveries could both
            # pass the check before either commits. This constraint is the real
            # backstop: the second INSERT fails at the database instead of silently
            # recording a duplicate payment. Scoped to non-blank references only:
            # manual cash/card payments leave `reference` null, and blank ("")
            # values (e.g. an aggregator payment with no aggregator_id) are excluded
            # too, since those are legitimately non-unique.
            models.UniqueConstraint(
                fields=["reference"],
                condition=~models.Q(reference=None) & ~models.Q(reference=""),
                name="unique_nonblank_payment_reference",
            ),
            # Two copies of one payment arriving at the same moment: the
            # database, not the view, lets only one through.
            models.UniqueConstraint(
                fields=["order", "request_key"],
                condition=~models.Q(request_key=None),
                name="one_payment_per_request_key",
            ),
        ]

    def __str__(self):
        return f"{self.method} - {self.amount}"


# RazorpayQRCode and Refund moved to payments/models.py (Phase 6 of the
# orders app split, state-only migration -- see
# orders/migrations/0060_delete_payments_models_state_only.py). The
# underlying tables are still orders_razorpayqrcode / orders_refund;
# nothing here changed in the DB.



# WaiterCall moved to waiter/models.py (Phase 4 of the orders app split,
# state-only migration -- see orders/migrations/0058_delete_waitercall_model_state_only.py).
# The underlying table is still orders_waitercall; nothing here changed in the DB.


# =====================================================
# ORDER EVENTS (PRODUCTION GRADE)
# =====================================================

class OrderEvent(TenantScopedModel):

    EVENT_TYPES = [

        # Order lifecycle
        ("order_created", "Order Created"),
        ("order_cancelled", "Order Cancelled"),

        # Items
        ("item_added", "Item Added"),
        ("item_updated", "Item Updated"),
        ("item_voided", "Item Voided"),
        ("item_discount_applied", "Item Discount Applied"),
        ("item_complimentary", "Item Marked Complimentary"),

        # Discounts
        ("discount_applied", "Discount Applied"),

        # Money taken off a printed bill, with whose PIN approved it
        # (orders/services/approvals.py)
        ("changed_after_bill", "Changed After Bill Printed"),

        # Kitchen
        ("kot_sent", "KOT Sent"),
        ("kitchen_preparing", "Kitchen Preparing"),
        ("kitchen_ready", "Kitchen Ready"),

        # Payments
        ("payment_added", "Payment Added"),
        ("payment_completed", "Payment Completed"),
        ("payment_refund_requested", "Refund Requested"),
        ("payment_refunded", "Payment Refunded"),
        ("payment_refund_rejected", "Refund Rejected"),
        ("razorpay_overpaid_reconciliation", "Razorpay Payment Needs Reconciliation"),
        ("razorpay_amount_mismatch", "Razorpay Webhook Amount Mismatch"),

        # Table actions
        ("table_transferred", "Table Transferred"),
        ("tables_merged", "Tables Merged"),
        ("tables_unmerged", "Tables Unmerged"),

        # System
        ("status_changed", "Status Changed"),
    ]

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE
    )

    outlet = models.ForeignKey(
        "tenants.Outlet",
        on_delete=models.CASCADE
    )

    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="events"
    )

    event_type = models.CharField(
        max_length=50,
        choices=EVENT_TYPES
    )

    # 🔥 WHAT CHANGED (STRUCTURED)
    metadata = models.JSONField(blank=True, null=True)

    # 🔥 FINANCIAL TRACKING (IMPORTANT)
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True
    )

    # 🔥 STATE SNAPSHOT (CRITICAL)
    before_state = models.JSONField(null=True, blank=True)
    after_state = models.JSONField(null=True, blank=True)

    created_by = models.ForeignKey(
        "accounts.User",
        null=True,
        on_delete=models.SET_NULL
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["order"]),
            models.Index(fields=["order", "event_type"], name="orderevent_order_type"),
            models.Index(fields=["event_type"]),
            models.Index(fields=["created_at"]),
            models.Index(fields=["tenant", "outlet", "event_type", "created_at"],
                         name="orderevent_tenant_type_idx"),
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.event_type} - Order {self.order.id}"

# =====================================================
# ORDER LOCK
# =====================================================

class OrderLock(models.Model):

    order = models.OneToOneField(
        Order,
        on_delete=models.CASCADE,
        related_name="lock"
    )

    locked_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE
    )

    locked_at = models.DateTimeField(auto_now_add=True)

    expires_at = models.DateTimeField()

    class Meta:
        indexes = [
            models.Index(fields=["expires_at"]),
        ]

    def is_expired(self):
        return self.expires_at < timezone.now()

    def __str__(self):
        return f"Order {self.order.id} locked by {self.locked_by}"


# DailyKOTCounter moved to kitchen/models.py (Phase 3 of the orders app
# split, state-only migration). The underlying table is still
# orders_dailykotcounter; nothing here changed in the DB.


# =====================================================
# DAILY ORDER COUNTER
# =====================================================

class DailyOrderCounter(TenantScopedModel):
    """
    Per-tenant, per-outlet, per-day sequential counter for invoice numbers.

    Mirrors DailyKOTCounter. Using a dedicated counter row (vs. relying on the
    global Order PK) means:
      - Order numbers are sequential within each outlet's day, matching
        what accountants expect (INV-20250507-0001 ... INV-20250507-0042).
      - No cross-tenant PK gaps leak onto customer bills.
      - Zero-padding never overflows (4 digits -> 9999 orders/outlet/day).
    """

    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.CASCADE)
    outlet = models.ForeignKey("tenants.Outlet", on_delete=models.CASCADE)
    date = models.DateField()
    value = models.IntegerField(default=0)

    class Meta:
        unique_together = ("tenant", "outlet", "date")

    def __str__(self):
        return f"{self.tenant} | {self.outlet} | {self.date} -> {self.value}"


class BillSeries(TenantScopedModel):
    """One outlet's series of bill numbers for one financial year ("SG/2627")
    and the last number it gave out (orders/services/bill_numbers.py). A
    changed bill_code starts a new series; the old one stays, for the
    return's list of documents issued."""

    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.CASCADE)
    outlet = models.ForeignKey("tenants.Outlet", on_delete=models.CASCADE, related_name="bill_series")
    prefix = models.CharField(max_length=12)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name_plural = "bill series"
        constraints = [
            models.UniqueConstraint(fields=["outlet", "prefix"], name="unique_bill_series_per_outlet"),
        ]

    def __str__(self):
        return f"{self.prefix}: {self.last_number}"
    

# TableMerge moved to tablemerge/models.py (Phase 5 of the orders app split,
# state-only migration -- see orders/migrations/0059_delete_tablemerge_model_state_only.py).
# The underlying tables are still orders_tablemerge / orders_tablemerge_tables;
# nothing here changed in the DB.


# KitchenMessage moved to kitchen/models.py (Phase 3 of the orders app
# split, state-only migration). The underlying table is still
# orders_kitchenmessage; nothing here changed in the DB.


# Promo moved to promos/models.py (Phase 0 of the orders app split, state-only
# migration -- see orders/migrations/0053_delete_promo_state_only.py). The
# underlying table is still orders_promo; nothing here changed in the DB.

# DailyTokenCounter, TokenOrder, and DailyOnlineTokenCounter moved to
# tokens/models.py (Phase 2 of the orders app split, state-only migration --
# see orders/migrations/0055_delete_token_models_state_only.py). The
# underlying tables are unchanged; nothing here changed in the DB.

# PrintJob moved to printing/models.py (Phase 1 of the orders app split,
# state-only migration -- see orders/migrations/0054_delete_printjob_state_only.py).
# The underlying table is still orders_printjob; nothing here changed in the DB.




class OrderRequest(TenantScopedModel):
    """One create-order request the server has taken, by the id the screen
    gave it (request_id in the request).

    An order placed with no internet is kept on the device and sent again
    when the connection is back. If the server took it but the answer was
    lost on the way, the device cannot tell and sends it again; two tabs
    can also replay the same saved order at once. The same id a second
    time is answered with the first order and changes nothing
    (orders.views.billing_views.create_order).

    The row is written in the same transaction as the order's dishes, so
    a refused request leaves no row and its id can be sent again. One row
    per accepted request, never deleted: a tablet left in a drawer for a
    month still replays safely.
    """
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.CASCADE)
    outlet = models.ForeignKey("tenants.Outlet", on_delete=models.CASCADE)
    key = models.CharField(max_length=64)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="requests")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # The database, not the view, is what stops two requests with
            # the same id that arrive at the same moment.
            models.UniqueConstraint(fields=["outlet", "key"], name="one_order_request_per_key"),
        ]

    def __str__(self):
        return f"{self.key} -> order {self.order_id}"
