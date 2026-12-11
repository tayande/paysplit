def get_provider():
    """The payment provider PaySplit uses. Only HePaid today; another provider would be picked here."""
    from .hepaid import HePaidProvider

    return HePaidProvider()
