"""Price provider abstractions for market-reaction computation.

PriceProvider is the ABC; YFinanceProvider is the production implementation.
Tests inject a FakePriceProvider (defined in tests/) to avoid network calls.
"""
