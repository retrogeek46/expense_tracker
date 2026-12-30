from sqlalchemy.orm import Session


def run(db: Session) -> None:
    """Rebuild links, EMI matches and settlements. Safe to call at any time, in any upload order."""
    from ..planning import emi
    from . import links, settlement
    db.flush()
    links.run(db)
    emi.run(db)
    settlement.rebuild(db)
    db.flush()
