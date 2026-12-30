from .template import Template

TEMPLATES = [
    Template("Kotak bank", "bank", [r"Kotak Mahindra Bank|KKBK0", r"Withdrawal|Debit|Narration|Description"]),
    Template("Kotak card", "card", [r"Kotak", r"Credit Card", r"Total Amount Due|TAD"]),
]
