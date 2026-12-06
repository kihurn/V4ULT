postgres tuning - dev box

shared_buffers was too low
set it like this
```
shared_buffers = 2GB
work_mem = 32MB
effective_cache_size = 6GB
```
query was slow bc of a seq scan
```sql
CREATE INDEX idx_orders_user ON orders (user_id);
```
| query | before | after |
|-------|--------|-------|
| orders by user | 840ms | 12ms |
| monthly report | 6.1s | 5.9s |
monthly report still slow, maybe needs a materialized view?
- [ ] benchmark with pgbench
https://example.com/pgtuner
