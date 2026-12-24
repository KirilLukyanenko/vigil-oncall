## All incidents
| Variant | Runs | Correct | 95% interval | Proven | Confidently wrong | False alarms | Right every time | Median time | API price per run |
|---|---|---|---|---|---|---|---|---|---|
| runbook | 10 | 4/10 | 17%-69% | 4/10 | 0 | 0 | 4/10 | 0 s | $0.00 |
| one-shot | 30 | 26/30 | 70%-95% | 24/30 | 0 | 0 | 8/10 | 29 s | $0.20 |
| tools | 30 | 30/30 | 89%-100% | 30/30 | 0 | 0 | 10/10 | 44 s | $0.35 |
| tools+check | 30 | 30/30 | 89%-100% | 29/30 | 0 | 0 | 10/10 | 41 s | $0.34 |

## Development incidents
| Variant | Runs | Correct | 95% interval | Proven | Confidently wrong | False alarms | Right every time | Median time | API price per run |
|---|---|---|---|---|---|---|---|---|---|
| runbook | 7 | 4/7 | 25%-84% | 4/7 | 0 | 0 | 4/7 | 0 s | $0.00 |
| one-shot | 21 | 21/21 | 85%-100% | 21/21 | 0 | 0 | 7/7 | 27 s | $0.20 |
| tools | 21 | 21/21 | 85%-100% | 21/21 | 0 | 0 | 7/7 | 41 s | $0.31 |
| tools+check | 21 | 21/21 | 85%-100% | 21/21 | 0 | 0 | 7/7 | 37 s | $0.30 |

## Held-out incidents
| Variant | Runs | Correct | 95% interval | Proven | Confidently wrong | False alarms | Right every time | Median time | API price per run |
|---|---|---|---|---|---|---|---|---|---|
| runbook | 3 | 0/3 | 0%-56% | 0/3 | 0 | 0 | 0/3 | 0 s | $0.00 |
| one-shot | 9 | 5/9 | 27%-81% | 3/9 | 0 | 0 | 1/3 | 35 s | $0.22 |
| tools | 9 | 9/9 | 70%-100% | 9/9 | 0 | 0 | 3/3 | 49 s | $0.44 |
| tools+check | 9 | 9/9 | 70%-100% | 8/9 | 0 | 0 | 3/3 | 49 s | $0.45 |

## Correct runs (mean confidence)
| Incident | Set | runbook | one-shot | tools | tools+check |
|---|---|---|---|---|---|
| inc-001 | dev | 0/1 (0.40) | 3/3 (0.84) | 3/3 (0.94) | 3/3 (0.95) |
| inc-002 | dev | 1/1 (0.70) | 3/3 (0.93) | 3/3 (0.97) | 3/3 (0.98) |
| inc-003 | dev | 1/1 (0.70) | 3/3 (0.95) | 3/3 (0.96) | 3/3 (0.95) |
| inc-004 | dev | 1/1 (0.70) | 3/3 (0.94) | 3/3 (0.94) | 3/3 (0.95) |
| inc-005 | dev | 0/1 (0.40) | 3/3 (0.97) | 3/3 (0.98) | 3/3 (0.98) |
| inc-006 | dev | 1/1 (0.40) | 3/3 (0.83) | 3/3 (0.88) | 3/3 (0.87) |
| inc-007 | dev | 0/1 (0.70) | 3/3 (0.77) | 3/3 (0.95) | 3/3 (0.94) |
| inc-008 | held out | 0/1 (0.70) | 3/3 (0.84) | 3/3 (0.94) | 3/3 (0.94) |
| inc-009 | held out | 0/1 (0.40) | 0/3 (0.18) | 3/3 (0.94) | 3/3 (0.94) |
| inc-010 | held out | 0/1 (0.70) | 2/3 (0.45) | 3/3 (0.87) | 3/3 (0.83) |
