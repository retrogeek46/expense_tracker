"""Starter categories and well-known Indian merchants: (regex, display name, category slug)."""
import re

CATEGORIES = [
    ("food", "Food & Dining", "expense"), ("groceries", "Groceries", "expense"), ("shopping", "Shopping", "expense"),
    ("transport", "Transport", "expense"), ("fuel", "Fuel", "expense"), ("travel", "Travel", "expense"),
    ("housing", "Rent & Housing", "expense"), ("utilities", "Utilities", "expense"),
    ("mobile-internet", "Mobile & Internet", "expense"), ("entertainment", "Entertainment", "expense"),
    ("subscriptions", "Subscriptions", "expense"), ("health", "Health", "expense"), ("education", "Education", "expense"),
    ("insurance", "Insurance", "expense"), ("personal-care", "Personal Care", "expense"),
    ("gifts-people", "Gifts & People", "expense"), ("emi-loans", "EMI & Loans", "expense"),
    ("fees-interest", "Fees & Interest", "expense"), ("taxes", "Taxes", "expense"), ("other", "Other", "expense"),
    ("salary", "Salary", "income"), ("interest-dividends", "Interest & Dividends", "income"),
    ("other-income", "Other Income", "income"), ("investments", "Investments", "investment"),
]

_RAW = [
    # Charges first: "EMI interest, Croma" is a fee, not shopping.
    (r"\bGST\b|FINANCE CHARGE|LATE ?(PAYMENT )?FEE|ANNUAL FEE|\bINTEREST CHARGE|\bEMI\b.*\bINT|\bINT\b.*\bEMI\b|MARKUP|\bSMS CHA?RGE?S|"
     r"\bPROCESSING FEE|SURCHARGE|\bAMC\b|MIN BAL", "", "fees-interest"),
    # Specific before general: "Swiggy Instamart" must beat "Swiggy".
    (r"INSTAMART", "Swiggy Instamart", "groceries"),
    (r"SWIGGY|BUNDL TECH", "Swiggy", "food"), (r"ZOMATO|\bETERNAL\b", "Zomato", "food"),
    (r"\bDOMINOS?\b|JUBILANT FOOD", "Domino's", "food"), (r"MCDONALD|HARDCASTLE", "McDonald's", "food"),
    (r"STARBUCKS", "Starbucks", "food"), (r"\bKFC\b", "KFC", "food"), (r"EATCLUB|EATSURE|FAASOS", "EatSure", "food"),
    (r"CHAAYOS", "Chaayos", "food"), (r"THIRD WAVE", "Third Wave Coffee", "food"),
    (r"BLINKIT|GROFERS", "Blinkit", "groceries"), (r"ZEPTO", "Zepto", "groceries"),
    (r"BIG ?BASKET|SUPERMARKET GROCERY|BBNOW", "BigBasket", "groceries"), (r"\bDMART\b|AVENUE SUPERMART", "DMart", "groceries"),
    (r"LICIOUS", "Licious", "groceries"), (r"COUNTRY DELIGHT", "Country Delight", "groceries"),
    (r"RELIANCE (FRESH|SMART)|SMART BAZAAR", "Reliance Smart", "groceries"),
    (r"NATURES? BASKET", "Nature's Basket", "groceries"),
    (r"PRIME VIDEO|AMAZON PRIME|AMAZONPRIME", "Amazon Prime", "subscriptions"), (r"\bAWS\b|AMAZON WEB", "AWS", "subscriptions"),
    (r"AMAZON|\bAMZN\b", "Amazon", "shopping"), (r"FLIPKART", "Flipkart", "shopping"), (r"MYNTRA", "Myntra", "shopping"),
    (r"\bAJIO\b", "Ajio", "shopping"), (r"MEESHO", "Meesho", "shopping"), (r"DECATHLON", "Decathlon", "shopping"),
    (r"\bIKEA\b", "IKEA", "shopping"), (r"CROMA|INFINITI RETAIL", "Croma", "shopping"), (r"NYKAA", "Nykaa", "personal-care"),
    (r"URBAN ?(COMPANY|CLAP)", "Urban Company", "personal-care"),
    (r"\bUBER\b", "Uber", "transport"), (r"\bOLA ?(CABS|ELECTRIC)?\b|ANI TECH", "Ola", "transport"), (r"RAPIDO|ROPPEN", "Rapido", "transport"),
    (r"\bMETRO RAIL|\bBMRCL\b|\bDMRC\b|\bMMRC", "Metro", "transport"), (r"FAST ?TAG|\bNETC\b", "FASTag", "transport"),
    (r"INDIAN ?OIL|\bIOCL?\b", "Indian Oil", "fuel"), (r"\bHPCL\b|HINDUSTAN PETRO", "HPCL", "fuel"),
    (r"\bBPCL\b|BHARAT PETRO", "BPCL", "fuel"), (r"\bSHELL\b", "Shell", "fuel"), (r"\bPETROL|FUEL STATION|FILLING STATION", "", "fuel"),
    (r"\bIRCTC\b", "IRCTC", "travel"), (r"MAKE ?MY ?TRIP|\bMMT\b", "MakeMyTrip", "travel"), (r"GOIBIBO", "Goibibo", "travel"),
    (r"CLEARTRIP", "Cleartrip", "travel"), (r"INDIGO|INTERGLOBE", "IndiGo", "travel"), (r"AIR ?INDIA", "Air India", "travel"),
    (r"\bOYO\b", "OYO", "travel"), (r"AIRBNB", "Airbnb", "travel"), (r"REDBUS", "redBus", "travel"), (r"BOOKING\.?COM", "Booking.com", "travel"),
    (r"NETFLIX", "Netflix", "subscriptions"), (r"SPOTIFY", "Spotify", "subscriptions"),
    (r"HOTSTAR", "Hotstar", "subscriptions"), (r"YOUTUBE|GOOGLE ?PLAY|GOOGLE ?ONE", "Google", "subscriptions"),
    (r"APPLE\.COM|APPLE SERVICES|ITUNES", "Apple", "subscriptions"), (r"OPENAI|CHATGPT", "OpenAI", "subscriptions"),
    (r"ANTHROPIC|CLAUDE\.AI", "Anthropic", "subscriptions"), (r"GITHUB", "GitHub", "subscriptions"),
    (r"BOOKMYSHOW|BIGTREE", "BookMyShow", "entertainment"), (r"\bPVR\b|\bINOX\b", "PVR INOX", "entertainment"),
    (r"BESCOM", "BESCOM", "utilities"), (r"TATA POWER", "Tata Power", "utilities"), (r"ADANI (ELEC|GAS)", "Adani", "utilities"),
    (r"\bBWSSB\b|WATER BOARD|JAL BOARD", "Water board", "utilities"), (r"INDANE|HP GAS|BHARAT ?GAS|MAHANAGAR GAS|\bIGL\b", "Gas", "utilities"),
    (r"\bELECTRICITY\b", "", "utilities"),
    (r"\bAIRTEL\b", "Airtel", "mobile-internet"), (r"\bJIO\b|RELIANCE JIO", "Jio", "mobile-internet"),
    (r"VODAFONE|\bVI PREPAID|\bVI POSTPAID", "Vi", "mobile-internet"), (r"ACT FIBER|ATRIA CONV", "ACT Fibernet", "mobile-internet"),
    (r"APOLLO", "Apollo", "health"), (r"PHARMEASY", "PharmEasy", "health"), (r"\b1MG\b|TATA 1MG", "Tata 1mg", "health"),
    (r"NETMEDS", "Netmeds", "health"), (r"PRACTO", "Practo", "health"), (r"\bCULT\.?FIT\b|CUREFIT", "cult.fit", "health"),
    (r"\bHOSPITAL|\bPHARMACY|\bMEDICAL|\bCLINIC\b|DIAGNOSTIC", "", "health"),
    (r"NO ?BROKER", "NoBroker", "housing"), (r"\bRENT\b", "", "housing"), (r"MY ?GATE|\bMAINTENANCE\b", "", "housing"),
    (r"\bLIC\b|LIFE INSURANCE|\bINSURANCE\b|POLICY ?BAZAAR|\bACKO\b|\bDIGIT INS", "", "insurance"),
    (r"UDEMY", "Udemy", "education"), (r"COURSERA", "Coursera", "education"), (r"\bSCHOOL\b|\bCOLLEGE\b|\bUNIVERSITY\b|TUITION", "", "education"),
    (r"\bINCOME TAX|\bTIN\b.*TAX|\bCBDT\b|ADVANCE TAX|\bTDS\b", "", "taxes"),
    (r"\bEMI\b|\bLOAN\b", "", "emi-loans"),
]
_INCOME = [
    (r"\bSALARY\b|\bSAL\b|\bPAYROLL\b", "", "salary"),
    (r"\bINT\.? ?(PD|PAID|CR|EARNED)|\bINTEREST\b|\bDIVIDEND\b|\bDIV\b", "", "interest-dividends"),
]
EXPENSE = [(re.compile(p, re.I), n, c) for p, n, c in _RAW]
INCOME = [(re.compile(p, re.I), n, c) for p, n, c in _INCOME]


def match(text: str, kind: str):
    """-> (display name or '', category slug) or None."""
    if kind == "investment":
        return "", "investments"
    for rx, name, slug in INCOME if kind == "income" else EXPENSE:
        if rx.search(text):
            return name, slug
    return None
