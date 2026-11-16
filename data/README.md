# Bringing the old data across

The previous app kept everything in Postgres. This one reads a JSON export of
it once, and then that file is no longer needed.

`export.json` is **not committed** — it is real financial history, and
`.gitignore` keeps it out.

## Producing the export

With the old stack running (`docker compose up -d db` in the Next.js project):

```bash
docker compose exec -T db psql -U tracker -d tracker -At -c "
select json_build_object(
  'items', (select coalesce(json_agg(row_to_json(t)),'[]'::json) from (
     select i.id::text, i.name, coalesce(i.description,'') as description, i.type::text,
            c.slug as category_slug, c.name as category_name,
            coalesce(i.provider,'') as provider, i.status::text, i.currency, i.amount::text,
            coalesce(i.paid_by,'') as paid_by, i.splits,
            i.frequency::text, i.custom_interval_count, i.custom_interval_unit::text,
            i.auto_pay, i.start_date::text, i.next_date::text, i.expiry_date::text,
            coalesce(i.notes,'') as notes, i.created_at::text, i.settled_at::text
     from items i left join categories c on c.id=i.category_id order by i.created_at) t),
  'payments', (select coalesce(json_agg(row_to_json(p)),'[]'::json) from (
     select p.item_id::text, p.sequence_no, p.amount::text, p.currency,
            p.due_date::text, p.paid_date::text, p.status::text, p.auto_marked
     from payments p order by p.due_date) p),
  'categories', (select coalesce(json_agg(row_to_json(c)),'[]'::json) from (
     select slug, name, icon, color, sort_order from categories order by sort_order) c)
);" > data/export.json
```

## Importing

```bash
python manage.py import_legacy --file data/export.json
```

Re-running clears whatever a previous run imported and loads it again, so a
half-finished import is never something to untangle by hand.

The command verifies itself rather than leaving that to whoever ran it: it
compares item count, payment count, per-currency totals and the number of split
items against the export, prints each, and raises if any of them differ. A
migration that silently drops rows is worse than one that refuses to finish.

A successful run of the November 2026 export looked like this:

```
  categories: 23
  items     : 178
  payments  : 175
  MYR total: 1,285.45 (ok)
  SGD total: 6,827.56 (ok)
  split items: 24 (ok)
  verification passed
```

## What is deliberately not carried over

- **Reminder rules, reminder events and notifications.** The free tier can send
  no mail and run no scheduler, so these would be rows nothing ever reads.
- **Attachments.** Documents are linked now rather than uploaded; 512 MB of
  shared hosting is no place for scans.
- **The Google Sheet sync cursor.** The sheet is no longer a source; it stays
  as a historical record.
- **Per-user ownership.** Everything belongs to the household, because two
  people sharing one tracker should both see all of it.
