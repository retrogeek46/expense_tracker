from .template import Template

TEMPLATES = [
    # SBI Card marks lines with a trailing C (credit), D (debit) or M (EMI instalment).
    Template("SBI card", "card", [r"SBI Card", r"Total Amount Due"], credit_marker=r"\bC(r)?\.?$"),
    Template("SBI bank", "bank", [r"State Bank of India|SBIN0", r"Txn Date|Description"]),
]
