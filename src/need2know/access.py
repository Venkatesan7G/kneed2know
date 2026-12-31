"""Which data sources a signed-in person gets. Code decides this; OpenFGA then enforces it."""

# Who a data source is meant for. The admin picks one when adding a source.
AUDIENCES = ("everyone", "sales", "privileged")


def can_see(roles: frozenset[str], audience: str) -> bool:
    """May someone with these roles ("admin", "sales", "privileged", or none) read a source for this audience?"""
    if audience not in AUDIENCES:
        return False
    if roles & {"admin", "privileged"}:  # leadership reads everything, like an admin
        return True
    return audience == "everyone" or (audience == "sales" and "sales" in roles)
