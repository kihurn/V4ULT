---
project: v4ult
---
notes on the sync bug

symptom: the second device never pulls changes
checked the etag header, its always the same
here is the curl i used
```bash
curl -i -H "If-None-Match: abc123" http://localhost:8767/app/v1/notes
```
returns 304 even after edits
| field | before | after |
|-------|--------|-------|
| etag  | abc123 | abc123 |
| mtime | 100    | 250    |
so the etag is only built from the id
- [ ] include mtime in the etag
- [ ] add a regression test
see [[Sync design]]
