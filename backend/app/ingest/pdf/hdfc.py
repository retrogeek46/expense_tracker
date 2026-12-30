from .template import AMT, GAP, Template

TEMPLATES = [
    Template("HDFC card", "card", [r"HDFC Bank", r"Credit Card", r"Total (Amount )?Dues?"],
             labels={"previous_balance": r"(?:Opening Balance|Previous (?:Statement )?(?:Balance|Dues))" + GAP + AMT},
             skip=r"^(Domestic|International) Transactions|Reward Points"),
    Template("HDFC bank", "bank", [r"HDFC BANK", r"Narration", r"Withdrawal Amt"]),
]
