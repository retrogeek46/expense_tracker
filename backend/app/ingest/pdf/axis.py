from .template import Template

TEMPLATES = [
    Template("Axis card", "card", [r"Axis Bank", r"Credit Card", r"Total Payment Due"]),
    Template("Axis bank", "bank", [r"Axis Bank|UTIB0", r"Tran Date|Particulars"]),
]
