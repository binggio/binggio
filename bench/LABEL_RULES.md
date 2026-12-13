# Labelling rules

These rules were worked out by Ashish while labelling the first twelve databases of
`spider_core30` (world_1 to customer_deliveries). Any label made by applying them is
saved with `who = "claude (ashish rules)"`, so scores can be reported on Ashish's own
labels alone or on both. Anything the rules do not settle goes back to a person.

## Column roles

| Role | Use it for | Examples |
|---|---|---|
| PRIMARY_KEY_CANDIDATE | the table's own key, even when the schema does not declare one | `transaction_id`, `wine.No` |
| FOREIGN_KEY_CANDIDATE | a column holding another table's ID, declared or not, including a link back to the same table | `Capital`, `staff.store_id`, `parent_product_id`, `MANAGER_ID` |
| IDENTIFIER | a unique code that is not another table's key | `Code2`, card number, tracking number, licence number, SSN, IATA code |
| CLASSIFICATION | a short list people group by: places, types, categories, colours, sizes, gender, job titles, nationalities, payment methods | `City`, `Country`, `product_type_code`, `Title` |
| STATUS | a stage something moves through, and yes/no flags | `order_status_code` (New › Pending › Completed), `IsOfficial`, `active`, `*_yn` |
| MEASURE | amounts, counts, prices and durations, even when stored as text | `Total`, `product_quantity`, `count_hired`, lap times |
| DATE | dates, times and years | `invoice_date`, `release_year`, `last_update` |
| TEXT | a row's own name, the name column of a lookup table, addresses, postal codes, phone numbers, emails, descriptions, passwords | `Track.Name`, `Genre.Name`, `PostalCode` |

A name that repeats across many rows and is used to group them (for example 15 products
sharing 5 names, or the same Grand Prix name every year) is CLASSIFICATION, not TEXT.

## Masters

- A table whose rows are people, places or things people look up is a master
  (customers, staff, products, stores, accounts, loans, policies).
- Events and their lines are not masters: orders, invoices, bookings, rentals, payments,
  transactions, deliveries, shipments, claims, settlements, readings.
- Tables that only connect two others, or only add a few columns to another table's rows
  (savings and checking balances, car performance data), are not masters.
- A standing arrangement that lasts (a regular order with a distributor, a loan) can be a master.

## Hierarchies

- Yes: a real drill path, such as country › state › city, or manager › team.
- No: a pair that only holds by chance in the sample, or where the second level is unique
  to each row (an address, a postal code, a name).
