# Settling up between Choon and Yasmin

A page that answers "what do we owe each other, and has it been paid back?"

## The blocker, first

The app cannot answer this today, and not because the page is missing. It is
the data.

The field exists and is already wired up: the item form has a `paid_by` choice
plus `paid_by_other` for guests, and `Item.paid_by` is a real column. But it
only survives when the split mode is "One person paid". Pick a split and the
form throws it away, twice — `tracker/forms.py:254`:

```python
cleaned["_splits"] = shares_to_json(shares)
# A split item is not "paid by" anybody in particular.
cleaned["paid_by"] = ""
```

and again in `save()`, `tracker/forms.py:261`:

```python
if item.splits:
    item.paid_by = ""
```

`tracker/models.py:222` documents it as the intended invariant: *"When set,
`paid_by` is empty and the shares sum exactly to the total."*

That comment is the whole bug. For splitting a bill it reads as true — the cost
belongs to both. For settling up it is exactly backwards: a split item is
**precisely** "paid by" somebody, and who that was is the entire question.
Without it "Yasmin owes Choon 50" is unanswerable, because the shares are
symmetrical and the debt is only about who was out of pocket.

This came from the Next.js app, which did the same: all 24 legacy split items
have a blank `paid_by` in `data/export.json` too, so it was lost before the
rewrite rather than by it.

**The good news:** the spreadsheet's "Paid By" column has it for every row.
Checked across the whole sheet — 32 split items, **all 32 have a usable
payer** — so nothing has to be reconstructed by memory.

### What the balances actually are

Computed from the sheet, as a dry run of the maths below:

| | Yasmin owes Choon | Choon owes Yasmin | Net |
|---|---|---|---|
| SGD | 527.23 | 563.90 | **Choon owes Yasmin 36.67** |
| MYR | 0.00 | 721.98 | **Choon owes Yasmin 721.98** |

Two things worth noticing. The SGD column nets from two numbers over 500 down
to 36.67, which is why the page needs both the per-item list *and* the net.
And the currencies cannot be added together — they are separate debts, settled
separately, exactly as the rest of the app already treats money.

## The rule

For every **split** item:

- the person in `paid_by` fronted the whole `amount`;
- the other person owes **their own share**;
- a non-split item creates no debt at all — it is simply that person's spending.

That falls out of the data with no special cases. "Watson 42.00, paid by Choon,
Choon 0.00 / Yasmin 42.00" means Yasmin owes 42.00, which is right: Choon paid
for something entirely hers.

## The model

`Payment` cannot be reused — it has a non-null FK to `Item` and means "one
occurrence of an item". A settlement is a transfer between two people. New
model:

```python
class Settlement(models.Model):
    household   = FK(Household)
    item        = FK(Item, null=True)   # null = a lump-sum transfer
    debtor      = CharField(40)         # who owed
    creditor    = CharField(40)         # who fronted
    amount      = Decimal(14, 2)
    currency    = CharField(3)
    settled_on  = DateField
    settled_by  = FK(User, null=True)   # who pressed the button
    note        = TextField(blank)
    created_at  = DateTimeField
```

A debt is **pending** when a split item has no matching `Settlement`, and
**paid** when it has one. Nothing is stored on the item itself, so the balance
stays derived — the same principle that lets overdue be computed at read time
and keeps this app running with no background worker.

`settled_by` is worth having: when two people share a ledger, "who said this
was paid" is the question that comes up when they disagree.

## The page

`/settle/`, a sixth nav entry.

**Top: the balance.** One line per currency, netted, in plain words — "Choon
owes Yasmin 36.67" — with the two gross figures underneath.

**Then: a filter**, the same chip control the Items page uses. *Both* (default)
/ *Yasmin owes Choon* / *Choon owes Yasmin*, plus *Pending* / *Settled* / *All*.
This is the "filter by choon or yas" you described: picking Yasmin shows every
debt of hers, paid and pending.

**Then: the list**, newest first, paginated at 20 like Items and Finance. Each
row: date, item name, the amount owed, and either a **Settle** button or a
"Settled 3 Dec" stamp with an undo.

**And: Settle all.** Per direction and currency — "Yasmin paid Choon 527.23" in
one action, which is how this actually happens in life. It writes one
`Settlement` per outstanding item so the audit trail survives.

Undo matters as much as the button: a mis-tap must be reversible by either
person, or they will stop trusting the page.

## Scope: new splits only

Decided before building: **the existing split items are not backfilled.** They
have no recorded payer, so they produce no debt and never appear. The page
starts empty and fills up as shared costs are entered from now on.

That is what removed the two awkward parts of the original plan — recovering
32 payers from the spreadsheet, and choosing a date before which everything
counts as already settled. Neither is needed if history simply does not
participate. A quiet line at the foot of the page says so, because somebody
will eventually wonder where an old shared cost went.

## What was built

1. **Stopped erasing who paid.** `tracker/forms.py` blanked `paid_by` in three
   places the moment a cost was split — twice in `ItemForm`, once in
   `QuickExpenseForm`. The field, the widget and the guest handling already
   existed and both templates already rendered it; only `clean()` threw the
   answer away. It is now required on a split, and must be Choon or Yasmin: a
   split recorded without a payer could never be settled, so refusing it at
   the door beats discovering it later.

2. **`Settlement`** — one row per repaid debt, with `debtor`, `creditor`,
   `amount`, `currency`, `settled_on` and `settled_by`. A unique constraint on
   `item` means a double-tap, or both of them pressing at once, cannot record
   the same repayment twice. Pending is simply the absence of a row, so the
   balance stays derived rather than stored, like overdue.

3. **`tracker/domain/settlements.py`** — the arithmetic, with no Django in it.
   `debt_from()` turns one item into a debt or nothing; `summarise()` gives one
   line per currency with both directions and the net.

4. **`/settle/`** — balance per currency, filters for direction and
   paid/pending, and the list paginated at 20. One line per debt, reading as
   a sentence: "Yasmin · rice · SGD -5.00 · Paid", with the bill it came from
   in the smaller line underneath. Undo on anything already paid.

5. **35 tests**: 15 on the arithmetic with no database, 20 on the page.

## Decisions worth remembering

- **Currencies never meet.** SGD and MYR are separate debts, settled
  separately. Netting them needs an exchange rate nobody recorded.
- **The figure on the row is the share owed, shown negative**, not the bill.
  A 10.00 lunch split evenly reads "SGD -5.00"; the 10.00 is context and sits
  in the smaller line.
- **The headline ignores the filter.** It always shows what is outstanding.
  A balance that moved when you clicked "Settled" would be describing the
  filter rather than the money.
- **Debts are settled one at a time, and there is no bulk action.** A
  "settle all per direction and currency" button was built and then removed:
  repaying happens bill by bill here, and a single button that clears a dozen
  rows at once is far easier to press by accident than to unpick afterwards.
- **Undo matters as much as Settle.** A mis-tap nobody can reverse is how two
  people stop trusting a shared ledger.
- **Settlements stay out of Finance.** Finance shows what each person *spent*;
  this shows what they *owe*. Adding repayments to spending would count the
  same money twice.

## Still open

- A lump-sum transfer that belongs to no single item. `Settlement.item` is
  already nullable for it; nothing in the UI offers it yet.
- Guest payers on a split are refused rather than modelled. "Mum paid, we two
  split it" is a real situation and a different shape of problem.
