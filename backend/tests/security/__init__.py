"""Security regression tests: what a signed-in person with some permissions must
not be able to read or write by going around the front door.

- `test_probing`: no list, view, sort or search answers questions about a value
  the person may not see.
- `test_restricted_writes`: every endpoint that writes a record respects
  `restricted_fields`.

Add a case here for every security report, next to the fix.
"""
