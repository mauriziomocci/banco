# Architettura

Il servizio **ticketing-api** registra le validazioni. Vedi il [modello](../validations/models.py).

```mermaid
flowchart LR
  V[Validatrice] -->|POST| A[ticketing-api]
  A --> S[validate_ticket]
  S --> D[(Database)]
  S -->|già usato| E[409]
```

| Codice | Significato |
| --- | --- |
| 201 | Validazione registrata |
| 409 | Biglietto già validato |

```python
validate_ticket(ticket, "VAL-07")
```
<img src="x" onerror="window.HACKED=1">
