python snippet notes

dedupe keeping order
```python
def dedupe(xs):
    seen = set()
    return [x for x in xs if not (x in seen or seen.add(x))]
```
works bc set.add returns None
slow for unhashables
other trick
```python
from collections import Counter
Counter("banana").most_common(1)
```
| method | order kept | speed |
|--------|-----------|-------|
| set()  | no        | fast  |
| dict.fromkeys | yes | fast  |
dict.fromkeys is simpler, use that
- [ ] replace dedupe in utils.py
[[Python tips]] https://example.com/py/dedupe
