from .template import Template

TEMPLATES = [
    Template("ICICI card", "card", [r"ICICI Bank", r"Credit Card", r"Total Amount due"], skip=r"Reward|SerNo"),
    Template("ICICI bank", "bank", [r"ICICI Bank", r"Particulars|Transaction Remarks"]),
]
