"""Country rule pack. Luxembourg first; Belgium and France come later.

Categories are what the user picks in the review screen; each maps to a suggested
PCN account (Plan Comptable Normalisé, Luxembourg) that the accountant can override.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    pcn: str
    keywords: tuple[str, ...]


CATEGORIES: tuple[Category, ...] = (
    Category(
        "fuel",
        "Carburant",
        "60614 Carburants",
        (
            "diesel",
            "euro 95",
            "euro95",
            "super 98",
            "sp95",
            "sp98",
            "essence",
            "carburant",
            "tankstelle",
            "pompe",
            "q8",
            "esso",
            "aral",
            "totalenergies",
            "shell",
            "texaco",
            "gulf",
            "lukoil",
            "station",
            "hiq",
        ),
    ),
    Category(
        "restaurant",
        "Restaurant / repas",
        "6153 Frais de représentation (repas)",
        (
            "table",
            "couverts",
            "pers.",
            "guests",
            "restaurant",
            "brasserie",
            "pizza",
            "menu",
            "service",
            "espresso",
            "bistro",
            "tapas",
            "cuisine",
            "serveur",
            "on site",
            "sur place",
        ),
    ),
    Category(
        "parking", "Parking", "6153 Frais de déplacement", ("parking", "parkhaus", "durée stat")
    ),
    Category(
        "fines", "Amende", "Amendes (non déductible)", ("police", "infraction", "constat", "amende")
    ),
    Category(
        "rent_office",
        "Loyer / bureau",
        "611 Loyers et charges locatives",
        ("coworking", "loyer", "bureau", "location de"),
    ),
    Category(
        "accounting_fees",
        "Honoraires comptables",
        "6133 Honoraires",
        ("fiduciaire", "honoraires", "expert-comptable", "fiches de salaire"),
    ),
    Category(
        "vehicle_maintenance",
        "Entretien véhicule",
        "6123 Entretien et réparations",
        ("entretien", "pneu", "garage", "carrosserie", "filtre", "main d'oeuvre"),
    ),
    Category(
        "software_subscription",
        "Logiciels / abonnements",
        "6156 Logiciels et abonnements",
        ("subscription", "abonnement", "license", "licence", "saas", "claude", "cloud"),
    ),
    Category(
        "office_supplies",
        "Fournitures de bureau",
        "6064 Fournitures administratives",
        ("papeterie", "fournitures", "marqueur", "posca", "canson", "cartouche", "ramette"),
    ),
    Category(
        "telecom",
        "Téléphone / internet",
        "6155 Frais postaux et télécommunications",
        ("telecom", "mobile", "internet", "fibre", "orange", "tango", "proximus"),
    ),
    Category(
        "social_charges",
        "Charges sociales",
        "623 Charges sociales",
        ("ccss", "cotisations", "sécurité sociale"),
    ),
    Category(
        "salary",
        "Salaire employé",
        "4714 Dettes envers le personnel",
        (
            "fiche de salaire",
            "bulletin de salaire",
            "bulletin de paie",
            "salaire brut",
            "salaire net",
        ),
    ),
    Category("client_gifts", "Cadeaux clients", "6153 Cadeaux à la clientèle", ("cadeau",)),
    Category(
        "reception_events",
        "Réceptions / événements",
        "6153 Frais de réception",
        ("drinx", "traiteur", "boissons", "reception", "champagne", "vins", "spiritueux"),
    ),
    Category(
        "it_hardware",
        "Matériel informatique",
        "À définir avec le comptable (charge ou immobilisation)",
        (
            "ordinateur",
            "laptop",
            "clavier",
            "souris",
            "moniteur",
            "disque dur",
            "ssd",
            "processeur",
            "carte graphique",
            "imprimante",
            "serveur",
            "dock",
        ),
    ),
    Category(
        "travel",
        "Transport et hébergement",
        "À définir avec le comptable",
        (
            "train",
            "sncf",
            "cff",
            "sbb",
            "taxi",
            "uber",
            "billet",
            "aérien",
            "airline",
            "flight",
            "aéroport",
            "hôtel",
            "hotel",
            "nuitée",
            "booking",
            "airbnb",
        ),
    ),
    Category(
        "insurance",
        "Assurances",
        "À définir avec le comptable",
        ("assurance", "assureur", "prime d'assurance", "police d'assurance", "insurance"),
    ),
    Category(
        "bank_fees",
        "Frais bancaires",
        "À définir avec le comptable",
        (
            "frais bancaires",
            "frais de tenue de compte",
            "tenue de compte",
            "commission bancaire",
            "agios",
            "bank fee",
        ),
    ),
    Category(
        "advertising",
        "Publicité / marketing",
        "À définir avec le comptable",
        (
            "publicité",
            "publicite",
            "google ads",
            "facebook ads",
            "meta ads",
            "flyer",
            "affiche",
            "marketing",
            "sponsoring",
            "nom de domaine",
        ),
    ),
    Category(
        "postage",
        "Poste et envoi",
        "À définir avec le comptable",
        (
            "bpost",
            "post luxembourg",
            "affranchissement",
            "timbres",
            "colis",
            "dhl",
            "ups",
            "fedex",
            "dpd",
        ),
    ),
    Category(
        "taxes",
        "Impôts et taxes",
        "À définir avec le comptable",
        (
            "impôt",
            "impot",
            "taxe communale",
            "administration des contributions",
            "bureau d'imposition",
            "avertissement fiscal",
        ),
    ),
    Category("other", "Autre", "À définir avec le comptable", ()),
)

CATEGORY_BY_KEY = {c.key: c for c in CATEGORIES}

# VAT rates the extractor accepts. Domestic first; foreign rates appear on receipts
# from neighbouring countries (not recoverable in the LU return).
VAT_RATES = {
    "LU": (17.0, 14.0, 8.0, 3.0),
    "BE": (21.0, 12.0, 6.0),
    "FR": (20.0, 10.0, 5.5, 2.1),
    "DE": (19.0, 7.0),
}
ALL_RATES = tuple(sorted({r for rates in VAT_RATES.values() for r in rates}, reverse=True))

DOC_TYPES = {
    "receipt": "Ticket",
    "invoice": "Facture",
    "credit_note": "Note de crédit",
    "fine": "Amende",
    "statement": "Relevé / extrait",
    "card_slip": "Ticket CB",
    "payslip": "Fiche de salaire",
    "contract": "Contrat",
    "annual_accounts": "Bilan / comptes annuels",
    "tax_return": "Déclaration d'impôts",
    "other": "Autre",
}

# Kept for the company's records: they justify no payment, so they are never paired with a
# movement, exported as a purchase or counted in the totals.
ARCHIVE_TYPES = frozenset({"contract", "annual_accounts", "tax_return"})

PAYMENT_METHODS = {
    "card": "Carte",
    "cash": "Espèces",
    "bank_transfer": "Virement",
    "direct_debit": "Domiciliation",
    "payconiq": "Payconiq",
    "personal_account": "Payé en perso",
}


# Who paid: the company (its card or account) or the person, who is then owed the
# professional part (expense report, "note de frais").
PAID_BY = {
    "company": "La société",
    "personal": "Moi (note de frais)",
}


def valid_vat_number(vat: str) -> bool:
    """Checksum validation for LU, BE and FR VAT numbers (others: format only)."""
    country, digits = vat[:2], vat[2:]
    if country == "LU":
        return len(digits) == 8 and digits.isdigit() and int(digits[:6]) % 89 == int(digits[6:])
    if country == "BE":
        if len(digits) == 9:
            digits = "0" + digits
        return (
            len(digits) == 10 and digits.isdigit() and 97 - int(digits[:8]) % 97 == int(digits[8:])
        )
    if country == "FR":
        key, siren = digits[:2], digits[2:]
        return (
            len(siren) == 9
            and siren.isdigit()
            and key.isdigit()
            and int(key) == (12 + 3 * (int(siren) % 97)) % 97
        )
    return False


# Wording that says the buyer accounts for the VAT. Used by the extraction and the export.
REVERSE_CHARGE = re.compile(
    r"reverse charge|autoliquidation|cocontractant|art\.?\s*196|auto-liquidation|"
    r"tva due par le|steuerschuldnerschaft"
)
