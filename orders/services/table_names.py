"""
One rule for a table's name in an outlet: each name once, ignoring case.

Why (2 Dec 2026): the public demo held two tables both called "t10", and
"13" beside "Table 13" read as a table linked to itself. Nothing checked:
not the floor's Tables sheet (add and rename), not Setup's rename or its
"add N tables", not onboarding. A waiter picking "t10" from a list cannot
tell which party is which.

Every path that names a table calls these, and the database holds the same
rule (orders.Table's constraint "table_name_once_per_outlet", migration
0076), so a future path cannot skip it.
"""
import re

from django.db.models.functions import Lower

from core.errors import UserError


class TableNameTaken(UserError):
    """Another table in the outlet already has the name. Words for the screen."""


def clean_name(name):
    """A name as it is kept: no spaces at the ends, one space between words."""
    return re.sub(r"\s+", " ", name or "").strip()


def name_taken(outlet, name, exclude_id=None):
    """True when another active table in the outlet has this name, in any case."""
    from orders.models import Table
    tables = (Table.objects.filter(outlet=outlet, is_active=True)
              .annotate(lower_name=Lower("name")).filter(lower_name=clean_name(name).lower()))
    if exclude_id is not None:
        tables = tables.exclude(pk=exclude_id)
    return tables.exists()


def check_name(outlet, name, exclude_id=None):
    """The cleaned name, or TableNameTaken in words for the screen."""
    cleaned = clean_name(name)
    if name_taken(outlet, cleaned, exclude_id):
        raise TableNameTaken(f"There is already a table called {cleaned}.")
    return cleaned


def next_numbered_names(outlet, count, word="Table"):
    """`count` new names "Table N" that no table has, numbered on from the
    highest "Table N" already there. Setup's "add N tables" used to number
    from the count of tables, so after a rename it made "Table 3" twice."""
    from orders.models import Table
    pattern = re.compile(rf"^{re.escape(word.lower())} (\d+)$")
    taken = {n.lower() for n in Table.objects.filter(outlet=outlet, is_active=True).values_list("name", flat=True)}
    highest = max((int(m.group(1)) for m in map(pattern.match, taken) if m), default=0)
    names, number = [], highest
    while len(names) < count:
        number += 1
        candidate = f"{word} {number}"
        if candidate.lower() not in taken:
            names.append(candidate)
    return names
